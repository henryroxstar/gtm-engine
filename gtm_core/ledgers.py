"""Per-profile run ledgers: history, cost, and run manifests (spec §10, §14).

All runtime state is namespaced per profile under ``content/<profile>/`` (a
gitignored volume — never committed). Three artifacts:

  - ``history.jsonl`` — append-only audit of what the brain did (one JSON/line).
  - ``costs.jsonl``    — append-only cost telemetry for the monthly-cap guard.
  - ``runs/<run_id>.json`` — per-run manifest (resume-from-failure + status).

Pure stdlib (``json``, ``pathlib``, ``datetime``). IMPORTANT: this module never
calls ``datetime.now()`` at import time — timestamps are stamped only inside
functions, when a record is actually written, so importing the module has no
side effects and is deterministic.

Accepted config duck-type: any object with a ``content_root: Path`` attribute.
Both ``gtm_core.paths.PathConfig`` and ``agent.config.Config`` satisfy this.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .append_only import (  # noqa: F401
    GENESIS_HASH,
    _cut_torn_tail,
    _is_whole_row,
    _last_line,
    _line_sha256,
    _recent_rows,
    _utc_now_iso,
    append_chained,
    claim_chained,
    jsonl_lines,
)
from .denial_summary import reason_code, summarize
from .fsio import atomic_write_json

# The append lock (and the POSIX advisory lock under it) lives in ledger_lock since D8 (2026-11-15);
# keep re-exporting locked_ledger here because gtm_core.erasure and callers reference it on ledgers.
from .ledger_lock import locked_ledger  # noqa: F401

if TYPE_CHECKING:
    # Accept any config-like object with a content_root attribute.
    # Both PathConfig and agent.config.Config satisfy this at runtime.
    _ConfigLike = Any


# Re-exported: the strict/windowed reads live in ledger_reads (split out under the §R10 ceiling);
# every name below was importable from here before and still is.
from gtm_core.ledger_reads import (  # noqa: E402, F401
    LedgerUnreadableError,
    _cost_of,
    _cost_records,
    _current_year_month,
    _read_rows_strict,
    content_root_unit_total,
    sum_month_costs,
    sum_run_costs,
    unit_total_in,
)


def _stamp_run_id(record: dict) -> dict:
    """Name the run a spend belongs to, from ``GTM_RUN_ID`` (MM2).

    The MCP workers are stdio subprocesses with no run context and no database credentials; the
    backend sets ``GTM_RUN_ID`` in each one's env for a pack run, and the one funnel every worker
    meters through stamps it here, so a worker added later is covered without being edited. A row
    that already names a run keeps it. Absent/blank env ⇒ the row is returned unchanged (the VPS and
    every non-pack path write exactly what they always did).
    """
    run_id = (os.environ.get("GTM_RUN_ID") or "").strip()
    if not run_id or record.get("run_id"):
        return record
    return {**record, "run_id": run_id}


class Ledgers:
    """Reads/writes the per-profile JSONL/JSON ledgers under ``content/<profile>/``.

    Construct one per ``(config, profile)``. Directories are created lazily on
    first write, so instantiation is cheap and side-effect-free.

    ``cfg`` must have a ``content_root: Path`` attribute (both PathConfig and
    agent.config.Config qualify).
    """

    def __init__(self, cfg: _ConfigLike, profile: str) -> None:
        from gtm_core.paths import _safe_segment

        _safe_segment(profile, "profile")  # B1 defense-in-depth: profile selects the write root
        self._cfg = cfg
        self._profile = profile
        self._base: Path = cfg.content_root / profile
        self._history_path: Path = self._base / "history.jsonl"
        self._costs_path: Path = self._base / "costs.jsonl"
        self._denials_path: Path = self._base / "denials.jsonl"
        self._runs_dir: Path = self._base / "runs"
        self._dispatch_path: Path = self._base / "dispatch-intents.jsonl"

    @property
    def profile(self) -> str:
        """The tenant profile this ledger is bound to.

        Public because the enrollment dispatcher needs it to resolve the lane state for a
        PII egress, and reaching into ``_profile`` from another module would make that
        control depend on a private attribute.
        """
        return self._profile

    def _ensure_base(self) -> None:
        self._base.mkdir(parents=True, exist_ok=True)

    def _single_store(self):
        """The hosted single-store port, or ``None`` when this process writes local ledgers.

        One decision point for the audit and denial methods below (PRD-107 SS-R3): with the single
        store on, a hosted run's audit chain, denials and published-hash set live in
        ``workspace_audit_events`` and ``workspace_denial_events`` and no ``*.jsonl`` is touched.
        Off — a laptop, or the dual-store transition — this is ``None`` and every method takes the
        file path it always took, with zero sockets.

        Cost rows are NOT routed yet: that is SS-R5's O(1) spend cutover, which moves the budget
        guards and the fallback reconciler together. Routing only the audit funnel here means a
        half-migrated spend store cannot appear.
        """
        from gtm_core.runtime_state import hosted_single_store, resolve_runtime_state

        if not hosted_single_store():
            return None
        return resolve_runtime_state(profile=self._profile, content_root=self._cfg.content_root)

    @property
    def history_in_store(self) -> bool:
        """True when the audit history is in the hosted single store, not in ``history.jsonl``."""
        from gtm_core.runtime_state import hosted_single_store

        return hosted_single_store()

    def _append_jsonl(self, path: Path, record: dict, *, once: Any = None) -> dict:
        """Append one record, chaining it to the previous raw line (NIST AU-9).

        Each record carries ``prev_sha256`` = SHA-256 of the previous line's raw bytes (newline
        stripped), or :data:`GENESIS_HASH` for the first line. Editing any earlier line changes its
        hash and breaks the following link, so ``gtm_core.ledger_verify`` can detect tampering. The
        read-tail + write happen under an exclusive advisory lock so a second process (the
        RocketReach MCP worker also appends here) chains to whatever was truly last, not a stale
        tail. Legacy unchained lines need no migration — the appender hashes whatever line is last.

        ``once`` (a predicate over a recent row) makes the append idempotent: if a row in the
        ledger's tail satisfies it, that row is returned and nothing is written. The check runs
        inside the lock, so two writers that race to record the same event write one row.
        """
        self._ensure_base()
        return append_chained(path, record, once=once)

    # -- dispatch intents (F4) — the store logic lives in gtm_core.dispatch_intents --------------------

    def read_dispatch_rows(self) -> list[dict]:
        """Every row of ``dispatch-intents.jsonl`` (or ``dispatch_intents`` under single-store),
        STRICTLY: a line that is not a JSON object raises ``ValueError`` (a send must be refused
        against a ledger it cannot read, never authorised by skipping the unreadable part). A
        missing file is simply empty."""
        store = self._single_store()
        if store is not None:
            return store.dispatch_rows()
        return _read_rows_strict(self._dispatch_path)

    def append_dispatch(self, record: dict) -> dict:
        """Append one intent/outcome/resolve row (chained like every other ledger, or routed to
        ``dispatch_intents`` through :class:`RuntimeStatePort` when single-store is enabled)."""
        store = self._single_store()
        if store is not None:
            kind = str(record.get("kind") or "")
            batch_id = str(record.get("batch_id") or "")
            outcome_state = str(record.get("state") or "") if kind == "outcome" else kind
            if outcome_state == "sent":
                outcome_state = "dispatched"
            if batch_id and outcome_state in {"dispatched", "failed", "unknown"}:
                store.record_dispatch_outcome(
                    batch_id,
                    outcome_state,
                    detail=str(record["detail"]) if record.get("detail") else None,
                )
            elif kind == "claim":
                store.claim_dispatch(
                    str(record.get("scope") or ""),
                    list(record.get("recipients") or ()),
                    tool=str(record.get("tool") or "dispatch"),
                    label=str(record["label"]) if record.get("label") else None,
                    provider=str(record.get("provider") or "saleshandy"),
                )
            return {**record, "ts": record.get("ts") or _utc_now_iso()}
        return self._append_jsonl(self._dispatch_path, record)

    def claim_dispatch(self, guard: Any, record: dict) -> tuple[Any, dict | None]:
        """Check-and-append under ONE exclusive lock: the claim-before-call primitive.

        ``guard(rows)`` sees every existing row and returns ``None`` to allow the claim or any other
        value to refuse it. Because the check and the append share the lock, two processes racing to
        claim overlapping recipients cannot both pass (the ``once=`` predicate used elsewhere reads only
        the last 64 KB and cannot express "any prior intent"). Returns ``(refusal, None)`` or
        ``(None, written_row)``. Under ``GTM_HOSTED_SINGLE_STORE=1`` the check-and-insert runs under
        Postgres's per-scope advisory transaction lock instead of a host-local file lock.
        """
        store = self._single_store()
        if store is not None:
            outcome = store.claim_dispatch(
                str(record.get("scope") or ""),
                list(record.get("recipients") or ()),
                tool=str(record.get("tool") or "dispatch"),
                label=str(record["label"]) if record.get("label") else None,
                provider=str(record.get("provider") or "saleshandy"),
            )
            if not outcome.ok:
                return outcome, None
            return None, {**record, "batch_id": outcome.batch_id, "ts": _utc_now_iso()}
        self._ensure_base()
        return claim_chained(self._dispatch_path, guard, record)

    def append_history(self, record: dict) -> None:
        """Append an audit record to ``history.jsonl`` (timestamped if needed).

        Under the hosted single store the row goes to ``workspace_audit_events`` instead, chained by
        the database under an advisory lock rather than by the file's append lock.
        """
        store = self._single_store()
        if store is not None:
            payload = {k: v for k, v in record.items() if k != "event"}
            store.append_audit(str(record.get("event") or "history"), payload)
            return
        self._append_jsonl(self._history_path, record)

    def append_cost(self, record: dict, *, once: Any = None) -> dict:
        """Append a cost record to ``costs.jsonl`` (timestamped if needed).

        ``once`` makes it idempotent (see :meth:`_append_jsonl`).

        Returns the record as written, including the stamped ``ts``. The ``ts`` is the ledger
        row's natural key (rows carry no id of their own) and is what a render manifest records
        as ``cost_ledger_ts`` so a spend can be tied back to the row that metered it — see
        :func:`gtm_core.render_manifest.write_render_manifest`.

        Under the hosted single store (PRD-107 SS-R5) the row goes to ``cost_records`` instead and
        comes back with its ``record_id`` — the V119 partial unique index, not ``once``, is what
        makes a retried write an upsert of its own row. ``once`` is therefore ignored there: a
        predicate over a JSONL tail cannot express "this record_id already landed", and the
        database can.
        """
        record = _stamp_run_id(record)
        store = self._single_store()
        if store is not None:
            record_id = store.record_cost(record)
            return {
                **record,
                "record_id": record_id,
                "ts": record.get("ts") or _utc_now_iso(),
            }
        return self._append_jsonl(self._costs_path, record, once=once)

    def append_denial(self, record: dict[str, Any]) -> None:
        """Append a permission-policy event to ``denials.jsonl`` (timestamped if needed).

        One record per denied/escalated tool call (and per operator approve/deny on the
        cockpit ask path). This is the observability half of the least-privilege policy:
        interactive Claude Code shows every borderline call to a human, so nothing is ever
        silently lost — headless runs get this ledger instead, so "what was blocked this
        week, by which tool, how often" is a query, not archaeology.

        Under the hosted single store the row goes to ``workspace_denial_events``, which is
        append-only to ``gtm_api`` at the SQL level — a stronger guarantee than the file's.
        """
        store = self._single_store()
        if store is not None:
            store.append_denial(record)
            return
        self._append_jsonl(self._denials_path, record)

    def denials_summary(self, days: int = 7, recent: int = 10) -> dict:
        """Aggregate ``denials.jsonl`` (or ``workspace_denial_events`` under single-store) over the
        trailing ``days`` window.

        Returns ``{"profile", "days", "total", "by_tool", "by_decision", "by_outcome",
        "by_source", "by_reason", "recent", "would_deny_total", "would_deny_by_tool",
        "would_deny_by_reason"}`` where ``recent`` holds the newest ``recent`` records (ts/tool/
        decision/outcome/source/reason/detail only). Malformed lines and records without a parseable
        ``ts`` are skipped — a summary must never crash on a hand-edited ledger.
        """
        store = self._single_store()
        if store is not None:
            return store.denials_summary(days=days, recent=recent)
        if not self._denials_path.is_file():
            return summarize(self._profile, days, recent, [])
        cutoff = datetime.now(UTC).timestamp() - days * 86400
        rows: list[dict] = []
        with self._denials_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                try:
                    when = datetime.fromisoformat(
                        str(rec.get("ts", "")).replace("Z", "+00:00")
                    ).timestamp()
                except ValueError:
                    continue
                if when < cutoff:
                    continue
                rows.append({**rec, "reason": reason_code(rec.get("reason"), rec.get("outcome"))})
        return summarize(self._profile, days, recent, rows)

    def write_run_manifest(self, manifest: dict) -> Path:
        """Write/overwrite the run manifest at ``runs/<run_id>.json``.

        Returns the path written. Raises ``ValueError`` if ``run_id`` is missing.
        """
        run_id = manifest.get("run_id")
        if not run_id:
            raise ValueError("write_run_manifest requires a 'run_id' in the manifest.")
        self._runs_dir.mkdir(parents=True, exist_ok=True)
        payload = dict(manifest)
        payload.setdefault("profile", self._profile)
        path = self._runs_dir / f"{run_id}.json"
        # Temp file + rename: a kill mid-write leaves the previous manifest whole, never a torn
        # one, so resume reads a real stage status (PRD-080 BL-R22).
        atomic_write_json(path, payload)
        return path

    def month_cost_total(self, year_month: str | None = None) -> float:
        """Sum ``cost_usd`` across all cost records in the given ``YYYY-MM`` window."""
        store = self._single_store()
        if store is not None:
            return store.month_cost_total(year_month)
        return sum_month_costs(self._costs_path, year_month)

    def over_monthly_cap(self, cap_usd: float) -> bool:
        """True when the current month's cost total has reached/exceeded ``cap_usd``."""
        return self.month_cost_total() >= cap_usd

    def month_unit_total(
        self, tool: str, unit_key: str, year_month: str | None = None, *, strict: bool = False
    ) -> float:
        """Sum a finite non-dollar unit (e.g. RocketReach ``lookups``) for one tool this month.

        Flat-subscription connectors record ``cost_usd: 0`` — the real constraint is a unit COUNT,
        which the dollar-based cap can never see. This sums that count for ``tool`` across the
        ``YYYY-MM`` window, tolerating both record shapes: the dict form
        (``{"units": {"lookups": N}}``, written by the RocketReach worker) and the ``CostRecord``
        scalar form (``{"units": N, "unit_kind": "<key>"}``). Corrupt/blank lines are skipped (same
        contract as :meth:`month_cost_total`); a missing file returns ``0.0``. ``strict`` is the
        tenant opt-in that refuses instead (see :func:`unit_total_in`).

        Under the hosted single store (PRD-107 SS-R5) this is one indexed SQL read over
        ``cost_records`` — a half-open month range the planner can serve — not an ``O(lines)`` scan
        of a file that is no longer written. There is no such thing as a corrupt row there, so
        ``strict`` has nothing to refuse on.
        """
        store = self._single_store()
        if store is not None:
            return store.unit_total(tool, unit_key, year_month)
        return unit_total_in(self._costs_path, tool, unit_key, year_month, strict=strict)

    def iter_history(self):
        """Yield every history record in file order. Skips blank/corrupt lines
        (same robustness contract as ``published_content_hashes``). Missing file
        -> nothing.

        Under the hosted single store the rows come from ``workspace_audit_events`` in ``seq``
        order, reshaped back to the JSONL record a reader expects — so ``radar_check``,
        ``_scan_history``, ``workspace_stop``'s held-reply count and ``GET /v1/ledger/history`` all
        keep working without knowing which store they read (PRD-107 SS-R3).
        """
        store = self._single_store()
        if store is not None:
            for row in store.audit_rows():
                record = {"event": row.event_type, **row.payload}
                if row.run_id:
                    record["run_id"] = row.run_id
                if row.recorded_at:
                    record["ts"] = row.recorded_at
                yield record
            return
        if not self._history_path.exists():
            return
        with self._history_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue

    def published_content_hashes(self) -> set[str]:
        """Return the ``content_sha256`` values already COMMITTED for this profile.

        Committed means ``published`` **or** ``scheduled``. A scheduled post has not
        gone out yet, but it is booked and will — so for the question this set exists
        to answer ("would sending these bytes now be a double-post?") it counts. Left
        out, a restart between scheduling and send-time would let the same content be
        scheduled a second time and both would fire.

        A ``schedule_voided`` event (written by ``gtm_core.ledger_cli
        record-schedule-void`` when an operator cancels a scheduled post in the
        scheduler's own UI) frees a hash — but ONLY when that hash's most recent
        committed event was ``scheduled``. It can never retroactively clear a
        ``published`` hash: those bytes went out live, and "voiding" a schedule that
        already fired must not re-enable sending them again. Processed in file
        order with last-event-wins per hash, so a later ``scheduled`` after a void
        (re-approving the same content for a new slot) re-blocks it, as it should.

        The method name predates scheduling and is kept: it is wired in as the
        publisher's ``is_published`` predicate in several places, and the meaning it
        carries there — "already committed, do not send again" — is unchanged.

        Under the hosted single store the same rule is applied to ``workspace_audit_events`` in
        ``seq`` order, so the duplicate-publish guard reads one store whichever way the run wrote.
        """
        store = self._single_store()
        if store is not None:
            return store.published_content_hashes()
        committed = {"published", "scheduled"}
        last_event: dict[str, str] = {}
        if not self._history_path.is_file():
            return set()
        with self._history_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                event = record.get("event")
                if event not in committed and event != "schedule_voided":
                    continue
                digest = record.get("content_sha256")
                if not (isinstance(digest, str) and digest):
                    continue
                if event == "schedule_voided":
                    if last_event.get(digest) == "scheduled":
                        last_event.pop(digest, None)
                    continue
                last_event[digest] = event
        return set(last_event)
