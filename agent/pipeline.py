"""Deterministic graph runner for the content workflow (the workflow, not an engine).

This module schedules a **DAG** of nodes (:mod:`agent.graph`), not a fixed linear pipeline. The
five-stage chain ``radar → plan → research → studio → publish`` is :data:`DEFAULT_GRAPH` — *one
instance* of that shape, the live cron/Telegram path — not the shape itself. The module name and
:class:`PipelineRunner` are legacy: E-1 generalized the linear runner in place and kept the
symbols, so read both as *graph runner*.

Per Anthropic's guidance, a well-defined graph of steps should be a **workflow** with deterministic
code paths and the model as a *step within* each node — not a model-driven loop that keeps the
in-flight state in conversation context. This module is that thin code spine:

  - It owns the **dependency graph** and advances the run through it via
    :func:`runnable_frontier` — the nodes whose dependencies are all complete. A frontier with
    more than one runnable node (a fan-out) is dispatched concurrently.
  - It reads/writes the EXISTING ``RunManifest`` (``schemas/run-manifest.schema.json``) via
    :class:`agent.ledgers.Ledgers`, finally *consuming* the per-stage status the schema was built
    to carry, so a run that died mid-pipeline **resumes from the first non-complete stage**
    instead of restarting from scratch.
  - It serialises a profile's run under the cross-process :func:`agent.locks.profile_lock`, so the
    cron ``hermes-brain`` and the Telegram ``hermes-cockpit`` cannot race manifest/plan writes on
    the shared ``content/`` volume.

The *work* of each stage is delegated to an injectable ``executor`` coroutine. That keeps the
orchestration logic (sequence, resume, manifest transitions, locking) pure and unit-testable with
a fake executor, while the real executor drives the LLM/skill for that stage. Human gates (plan,
publish) are modelled by the executor returning :data:`AWAITING_APPROVAL`: the runner persists that
state and **stops**, to be resumed by a later call once the cockpit records the operator's approval.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import cast

from gtm_core.paths import PathConfig

from .graph import Graph, linear_graph
from .ledgers import Ledgers
from .locks import profile_lock
from .node_time_limit import resolve_node_time_limit_s

# Canonical stage order (Phase-1 vertical slice). The runner is authoritative on order;
# the manifest is the status record.
STAGES: tuple[str, ...] = ("radar", "plan", "research", "studio", "publish")

#: The linear pipeline expressed as a graph — same order, same semantics as STAGES.
DEFAULT_GRAPH: Graph = linear_graph(STAGES)

# Stage outcome statuses (a subset of the run-manifest stage-status enum).
OK = "ok"
FAILED = "failed"
SKIPPED = "skipped"
RUNNING = "running"
PENDING = "pending"
AWAITING_APPROVAL = "awaiting_approval"  # runner-internal; persisted as the stage's status

#: Statuses that count as "this stage is finished, move on" when computing the resume point.
_COMPLETE = frozenset({OK, SKIPPED})

#: How long an ended node (time limit or cancel, C23) gets to honour its cancellation before the
#: runner stops waiting and frees the slot anyway. A transport that swallows ``CancelledError``
#: must not be able to defeat the limit by ignoring it; the orphaned task is detached, not awaited.
_CANCEL_GRACE_S = 5.0


def _utc_now_iso() -> str:
    """UTC ISO-8601 with trailing ``Z`` (matches the run-manifest ``date-time`` format)."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class StageOutcome:
    """What an executor returns for one stage."""

    status: str  # OK | FAILED | AWAITING_APPROVAL | SKIPPED
    error: str | None = None
    outputs: tuple[str, ...] = ()
    # Accumulated brain text for the stage (additive — A2). The backend's on_node
    # observer maps it to one markdown content block per completed node; the VPS
    # paths ignore it. Empty for skipped/SDK-free stages.
    text: str = ""
    # The stage stopped because it needed an answer nobody can give in an unattended run (an
    # ``AskUserQuestion`` call, or the skill's own ``web-floor-offered`` stop). Always paired with
    # ``FAILED``; it lets the backend report ``input_required`` instead of a generic ``node_failed``.
    needs_input: bool = False
    # A typed reason the backend reports as the run's ``error_code`` in place of ``node_failed``
    # (``contacts_unavailable``, ``outputs_missing``). ``None`` leaves the backend's own mapping in charge.
    error_code: str | None = None
    # PRD-102 ER-R1.2/ER-R5.2: per-node execution telemetry persisted to run_nodes.
    telemetry: dict[str, object] | None = None


# executor(stage_name, manifest) -> StageOutcome
StageExecutor = Callable[[str, dict], Awaitable[StageOutcome]]


def new_manifest(run_id: str, trigger: str, profile: str, graph: Graph = DEFAULT_GRAPH) -> dict:
    """Build a fresh manifest with every stage ``pending`` (conforms to the run-manifest schema).

    Stamps each stage entry's ``depends_on`` from the graph — additive to the schema, so a
    manifest is self-describing about its shape; readers that predate this field ignore it.
    """
    stages = []
    for node in graph.nodes:
        entry: dict = {"name": node.id, "status": PENDING}
        if node.depends_on:
            entry["depends_on"] = list(node.depends_on)
        stages.append(entry)
    return {
        "run_id": run_id,
        "trigger": trigger,
        "profile": profile,
        "stages": stages,
    }


def resume_index(manifest: dict, stages: Sequence[str] = STAGES) -> int:
    """Index of the first stage that is NOT complete (``ok``/``skipped``) → where to resume.

    Pure. Returns ``len(stages)`` when every stage is complete (nothing left to do). A stage
    that is missing from the manifest, or is ``pending``/``running``/``failed``/awaiting, is the
    resume point — so a crash during ``running`` re-runs that stage, and a ``failed`` stage is
    retried from itself rather than from the top.
    """
    status_by_name = {
        s.get("name"): s.get("status") for s in manifest.get("stages", []) if isinstance(s, dict)
    }
    for i, name in enumerate(stages):
        if status_by_name.get(name) not in _COMPLETE:
            return i
    return len(stages)


def runnable_frontier(graph: Graph, manifest: dict) -> list[str]:
    """Node ids in ``graph`` whose dependencies are all complete and are themselves not.

    Pure, graph-native generalization of :func:`resume_index`. For any :func:`linear_graph`
    (a straight chain), this returns exactly the single next-to-run stage — the same stage
    ``resume_index`` would point to — or ``[]`` when every stage is complete; a branching
    graph (e.g. a diamond) can return more than one runnable id in the same frontier, all in
    declaration order.
    """
    status_by_name = {
        s.get("name"): s.get("status") for s in manifest.get("stages", []) if isinstance(s, dict)
    }
    frontier = []
    for node in graph.nodes:
        if status_by_name.get(node.id) in _COMPLETE:
            continue
        if all(status_by_name.get(dep) in _COMPLETE for dep in node.depends_on):
            frontier.append(node.id)
    return frontier


def reset_from_node(graph: Graph, manifest: dict, node_id: str) -> list[str]:
    """Mark ``node_id`` and everything downstream of it re-runnable, in place.

    Returns the ids that were reset, in graph declaration order.

    Why the transitive closure and not just ``node_id``: :func:`runnable_frontier` decides
    a node is runnable from its OWN status plus its DIRECT dependencies — it never
    re-derives staleness transitively. So flipping only ``node_id`` to ``pending`` runs
    that one node and then returns an empty frontier, because every descendant is still
    ``ok``. Re-running a node without re-running what consumed its output is the silent
    half-update this function exists to prevent.

    Descendants are found over REVERSE ``depends_on`` edges. Statuses are set to
    :data:`PENDING` — the only non-complete value in the run-manifest enum that does not
    lie (``running`` would claim in-flight, ``failed`` would make :func:`terminal_status`
    report a failure that never happened). Per-run detail (``started``/``ended``/``error``/
    ``outputs``) is cleared, because a stale timestamp on a node about to re-run reads as
    provenance for the new attempt.

    Raises ``KeyError`` if ``node_id`` is not in ``graph``. That check matters: the runner's
    ``_stage_entry`` silently APPENDS an unknown stage name rather than erroring, so a typo
    would otherwise create a phantom node and quietly reset nothing.
    """
    from .pipeline_stage_io import reset_from_node as _reset

    return _reset(graph, manifest, node_id)


def terminal_status(manifest: dict) -> str:
    """Reduce a returned run manifest to one terminal status string.

    ``PipelineRunner.run`` returns the *manifest*, not a status, and it stops early on the first
    ``FAILED`` or ``AWAITING_APPROVAL`` stage. So the run's outcome is: ``failed`` if any stage
    failed (surface it — a cron run must exit non-zero), else ``awaiting_approval`` if any stage
    is gated (push Gate 1), else ``ok``. Callers must not compare the manifest dict to a status
    string directly — that silently never matches.
    """
    statuses = {s.get("status") for s in manifest.get("stages", []) if isinstance(s, dict)}
    if FAILED in statuses:
        return FAILED
    if AWAITING_APPROVAL in statuses:
        return AWAITING_APPROVAL
    return OK


def _swallow(task: asyncio.Future) -> None:
    """Retrieve a detached task's result so asyncio never logs it as "never retrieved"."""
    if not task.cancelled():
        task.exception()


async def _end_task(task: asyncio.Future) -> None:
    """Cancel an in-flight node task and wait at most :data:`_CANCEL_GRACE_S` for it to end.

    A task that honours cancellation ends inside the grace and its ``CancelledError`` is absorbed
    here. One that ignores it (a transport that catches ``CancelledError``) is detached with its
    outcome swallowed: the slot is freed regardless, which is the whole point of the limit.
    """
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=_CANCEL_GRACE_S)
    if task in done:
        _swallow(task)
    else:
        task.add_done_callback(_swallow)


@dataclass
class PipelineRunner:
    """Runs a profile's content pipeline deterministically, with durable resume + locking.

    Two optional observer/policy seams (both default ``None`` — the VPS cron/Telegram
    path is byte-identical without them):

    - ``budget_ok``: async predicate replacing the §R2 :func:`agent.budget.vps_budget_ok`
      JSONL check. The backend injects a Postgres ``cost_records`` check here — backend
      runs meter to Postgres, so the JSONL guard would read $0 and silently always pass.
      Same contract: checked before EVERY dispatch batch; ``False`` fails the batch's
      first node before any paid call.
    - ``on_node``: async observer ``(node_id, state, entry)`` awaited AFTER each node
      state is persisted — once per node at ``running`` (mark-before-dispatch) and once
      at its terminal state. The backend maps these to SSE ``node`` events, ``run_nodes``
      rows, and artifact rescans. Observer failures are contained (logged state is
      already durable; a broken observer must never fail a run).
    """

    cfg: object  # agent.config.Config (typed loosely to keep this import-light)
    profile: str
    graph: Graph = DEFAULT_GRAPH
    ledgers: Ledgers = field(default=None)  # type: ignore[assignment]
    budget_ok: Callable[[], Awaitable[bool]] | None = None
    on_node: Callable[[str, str, dict], Awaitable[None]] | None = None
    #: Wall-clock seconds one node may run (C23). ``None`` reads the profile's ``node_time_limit_s``
    #: through :func:`agent.node_time_limit.resolve_node_time_limit_s` (default 1800, never unlimited).
    node_time_limit_s: float | None = None
    #: Set by whoever owns the run's cancel (the backend's cancel tick for a pack run, C23): every
    #: node in flight is ended at once with ``error = "canceled"``, not only the next batch refused.
    cancel_event: asyncio.Event | None = None
    #: Optional async phase observer ``(node_id, phase)`` fired e.g. on ``waiting_lock`` contention.
    on_phase: Callable[[str, str], Awaitable[None]] | None = None

    def __post_init__(self) -> None:
        if self.ledgers is None:
            self.ledgers = Ledgers(self.cfg, self.profile)
        if self.node_time_limit_s is None:
            self.node_time_limit_s = resolve_node_time_limit_s(self.cfg, self.profile)

    async def _notify_node(self, name: str, entry: dict) -> None:
        """Invoke the observer, containing any failure (observer bugs never fail runs) except lost claims."""
        if self.on_node is None:
            return
        from gtm_core.runtime_state import RunClaimLostError

        try:
            await self.on_node(name, entry.get("status", ""), entry)
        except RunClaimLostError:
            raise
        except Exception:  # noqa: BLE001 — observer failures are deliberately contained
            pass  # nosec B110 — intentional best-effort swallow

    # -- manifest helpers ---------------------------------------------------- #

    def _stage_entry(self, manifest: dict, name: str) -> dict:
        for s in manifest["stages"]:
            if s.get("name") == name:
                return s
        entry = {"name": name, "status": PENDING}
        manifest["stages"].append(entry)
        return entry

    def _persist(self, manifest: dict) -> None:
        """Write the manifest to ``runs/<run_id>.json`` (caller holds the profile lock)."""
        self.ledgers.write_run_manifest(manifest)

    # -- the run loop -------------------------------------------------------- #

    async def run(
        self,
        run_id: str,
        trigger: str,
        executor: StageExecutor,
        *,
        manifest: dict | None = None,
    ) -> dict:
        """Run (or resume) the pipeline for ``run_id``, returning the final manifest.

        Resumes via :func:`runnable_frontier`, recomputed after every batch so a node that
        unblocks new dependents (e.g. a diamond join) is picked up without a second call.
        A frontier with more than one runnable node (a fan-out) is dispatched **concurrently**
        via ``asyncio.gather`` — every node in the batch is marked ``RUNNING`` and persisted
        *before* any of them is dispatched, and the whole batch always runs to completion
        (never cancelled mid-flight by a sibling's gate or failure — an in-flight paid call
        finishes rather than being abandoned; the two things that DO end a node in flight are
        its own ``node_time_limit_s`` and a set ``cancel_event``, both C23 — see
        :meth:`_run_node`). The run stops — persisting state — once the batch completes, if ANY node
        in it ``FAILED`` (surface, don't barrel on) or returned ``AWAITING_APPROVAL`` (a human
        gate); a frontier of exactly one node behaves identically to the pre-E-4 sequential
        runner (this is what the differential/equivalence tests pin). The whole run is
        serialised per profile via :func:`agent.locks.profile_lock`, held for its entire
        duration — concurrent nodes in a batch run under that same single lock, never a
        second one.
        """
        content_root = cast("PathConfig", self.cfg).content_root
        from .pipeline_stage_io import acquire_profile_lock_cancellable, mark_lock_wait_cancelled

        first_node = (
            runnable_frontier(self.graph, manifest)[0]
            if manifest and runnable_frontier(self.graph, manifest)
            else None
        ) or (self.graph.nodes[0].id if self.graph.nodes else "")
        phase_cb = self.on_phase
        on_waiting = (
            (lambda: phase_cb(first_node, "waiting_lock")) if (phase_cb and first_node) else None
        )
        lock, lock_cancelled = await acquire_profile_lock_cancellable(
            profile_lock,
            content_root,
            self.profile,
            cancel_event=self.cancel_event,
            on_waiting=on_waiting,
        )
        if lock_cancelled:
            return mark_lock_wait_cancelled(manifest, run_id, trigger, self.profile, self.graph)
        try:
            if manifest is None:
                manifest = self._load_or_create(run_id, trigger)

            from .budget import vps_budget_ok

            while True:
                frontier = runnable_frontier(self.graph, manifest)
                if not frontier:
                    return manifest

                # §R2 budget guard, checked before EVERY dispatch batch (not just once at
                # run start) — a per-node/per-batch guard, since a concurrent fan-out or a
                # long resumed run can cross the cap mid-flight. Fail-open on a ledger read
                # error (the SDK per-run cap backstops). Marks the first pending node in this
                # batch FAILED so terminal_status() == FAILED. The injected budget_ok (if
                # any) replaces the JSONL read with the caller's ledger of record.
                if self.budget_ok is not None:
                    batch_allowed = await self.budget_ok()
                else:
                    batch_allowed = vps_budget_ok(self.cfg, self.profile)
                if not batch_allowed:
                    from gtm_core import budget_status

                    # A guard that stopped the run for another reason (the company was deleted) says so.
                    refusal = getattr(self.budget_ok, "refusal", None)
                    stopped_for = refusal() if callable(refusal) else None
                    sentence = budget_status.render(
                        budget_status.status(
                            self.profile,
                            content_root=cast("PathConfig", self.cfg).content_root,
                            profiles_root=cast("PathConfig", self.cfg).profiles_root,
                        )
                    )
                    entry = self._stage_entry(manifest, frontier[0])
                    entry["status"] = FAILED
                    entry["ended"] = _utc_now_iso()
                    entry["error"] = stopped_for or (
                        f"monthly cost cap reached ({sentence}) — run aborted before any paid call"
                    )
                    self._persist(manifest)
                    await self._notify_node(frontier[0], entry)
                    return manifest

                batch: list[tuple[str, dict]] = []
                for name in frontier:
                    entry = self._stage_entry(manifest, name)
                    entry["status"] = RUNNING
                    entry["started"] = _utc_now_iso()
                    entry.pop("error", None)
                    batch.append((name, entry))
                self._persist(manifest)
                for name, entry in batch:
                    await self._notify_node(name, entry)

                await asyncio.gather(
                    *(self._run_node(name, entry, manifest, executor) for name, entry in batch)
                )

                if any(entry["status"] in (FAILED, AWAITING_APPROVAL) for _, entry in batch):
                    return manifest
        finally:
            if lock is not None:
                lock.__exit__(None, None, None)

    async def _run_node(
        self, name: str, entry: dict, manifest: dict, executor: StageExecutor
    ) -> None:
        """Run one node's executor and persist its outcome into ``entry`` (mutated in place).

        Never raises — a stage crash becomes a ``FAILED`` entry, not a runner crash, exactly
        as the pre-E-4 single-node path behaved.

        Two things end a node from outside (C23, PRD-080 BL-R16, finding N-08). A **wall-clock**
        limit, ``node_time_limit_s``: a node is one SDK turn and a tool call inside it can hang
        (an MCP server that never answers), spending nothing — so no cost cap sees it — while it
        holds its concurrency slot under the profile lock for as long as the worker lives; wall
        time is the one bound that holds whatever the node is waiting on, and overrunning it is
        ``FAILED`` with ``error = "node_time_limit: <N>s"``. And ``cancel_event``: a cancel
        request on the run ends the node in flight now, ``FAILED`` with ``error = "canceled"``,
        instead of waiting for it to finish on its own. Either way the slot is freed the way a
        crash frees it, and the task that was ended gets :data:`_CANCEL_GRACE_S` to honour its
        cancellation before it is detached. An outer cancellation of the runner itself
        (``cancel_workspace_tasks``) still ends the node and propagates, as before.
        """

        async def _fail(error: str) -> None:
            entry["status"] = FAILED
            entry["ended"] = _utc_now_iso()
            entry["error"] = error
            self._persist(manifest)
            await self._notify_node(name, entry)

        try:
            task = asyncio.ensure_future(executor(name, manifest))
        except Exception as exc:  # noqa: BLE001 — a stage crash is a failed stage, not a runner crash
            await _fail(f"{type(exc).__name__}: {exc}")
            return
        waiters: set[asyncio.Future] = {task}
        cancel_waiter: asyncio.Future | None = None
        if self.cancel_event is not None:
            cancel_waiter = asyncio.ensure_future(self.cancel_event.wait())
            waiters.add(cancel_waiter)
        try:
            done, _ = await asyncio.wait(
                waiters, timeout=self.node_time_limit_s, return_when=asyncio.FIRST_COMPLETED
            )
        except asyncio.CancelledError:
            await _end_task(task)
            raise
        finally:
            if cancel_waiter is not None:
                cancel_waiter.cancel()

        if task not in done:
            await _end_task(task)
            if cancel_waiter is not None and cancel_waiter in done:
                await _fail("canceled")
            else:
                await _fail(f"node_time_limit: {self.node_time_limit_s:g}s")
            return

        try:
            outcome = task.result()
        except Exception as exc:  # noqa: BLE001 — a stage crash is a failed stage, not a runner crash
            await _fail(f"{type(exc).__name__}: {exc}")
            return

        entry["status"] = outcome.status
        entry["ended"] = _utc_now_iso()
        if outcome.error:
            entry["error"] = outcome.error
        if outcome.needs_input:
            entry["needs_input"] = True
        if outcome.error_code:
            entry["error_code"] = outcome.error_code
        if outcome.outputs:
            entry["outputs"] = list(outcome.outputs)
        self._persist(manifest)
        # The stage's accumulated text rides to the observer IN MEMORY only — set
        # after persist, popped after notify — so the on-disk manifest stays lean
        # and schema-shaped while the backend can still build content blocks.
        notify_entry = {**entry, **(outcome.telemetry or {})}
        if outcome.text:
            notify_entry["text"] = outcome.text
        await self._notify_node(name, notify_entry)

    def _load_or_create(self, run_id: str, trigger: str) -> dict:
        """Load an existing manifest for ``run_id``, or create a fresh one."""
        path = cast("PathConfig", self.cfg).content_root / self.profile / "runs" / f"{run_id}.json"
        if path.is_file():
            import json

            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("stages"):
                    return data
            except (json.JSONDecodeError, OSError):
                pass  # unreadable/corrupt → start fresh
        return new_manifest(run_id, trigger, self.profile, self.graph)
