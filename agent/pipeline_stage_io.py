"""Stage-level I/O helpers extracted from ``agent/pipeline_executor.py`` (PRD-102 §R10)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Protocol, cast

from gtm_core.locks import LockBusy, ProfileGone

from .config import Config
from .graph import Graph
from .pipeline import FAILED, PENDING, StageOutcome


class _LockCM(Protocol):
    def __enter__(self) -> object: ...
    def __exit__(self, *args: object) -> object: ...


#: Poll interval for non-blocking ``profile_lock`` contention checks (PRD-102 ER-R5.4).
_LOCK_POLL_S = 0.15


def open_brain_stream[T](
    stream_fn: Callable[..., T],
    options: object,
    stage_prompt: str,
    *,
    require_mcp: tuple[str, ...],
    on_mcp_ready: Callable[[int], None] | None,
) -> T:
    """Invoke ``stream_brain_messages`` omitting unused kwargs for 2-arg test stubs."""
    if require_mcp and on_mcp_ready is not None:
        return stream_fn(options, stage_prompt, require_mcp=require_mcp, on_mcp_ready=on_mcp_ready)
    if require_mcp:
        return stream_fn(options, stage_prompt, require_mcp=require_mcp)
    if on_mcp_ready is not None:
        return stream_fn(options, stage_prompt, on_mcp_ready=on_mcp_ready)
    return stream_fn(options, stage_prompt)


def make_mcp_ready_cb(
    meter: object | None,
    stage_name: str,
    on_progress: Callable[[str, str, int], None] | None,
) -> Callable[[int], None] | None:
    """Build the ``on_mcp_ready`` callback combining telemetry startup timing and progress."""
    if on_progress is not None:
        on_progress(stage_name, "mcp_connecting", 0)
    if meter is None and on_progress is None:
        return None
    start_fn = getattr(meter, "start_query", None)

    def _cb(ms: int) -> None:
        if callable(start_fn):
            start_fn(mcp_startup_ms=ms)
        if on_progress is not None:
            on_progress(stage_name, "thinking", 0)

    return _cb


def report_tool_use_progress(
    content: Sequence[object],
    seen_tool_ids: set[str],
    stage_name: str,
    on_progress: Callable[[str, str, int], None] | None,
) -> None:
    """Track unique ``ToolUseBlock`` ids in one assistant message and emit ``tool_running``."""
    if on_progress is None:
        return
    for block in content:
        if getattr(block, "type", None) == "tool_use" or type(block).__name__ == "ToolUseBlock":
            bid = str(getattr(block, "id", "") or len(seen_tool_ids))
            if bid not in seen_tool_ids:
                seen_tool_ids.add(bid)
                on_progress(stage_name, "tool_running", len(seen_tool_ids))


def init_stage_telemetry(role: str, effort: str | None) -> dict[str, object]:
    """Initialize baseline telemetry dict for a stage before attempt execution."""
    return {"model_role": role, "effort": effort} if effort is not None else {"model_role": role}


def build_stage_telemetry(
    role: str,
    effort: str | None,
    meter: object | None,
) -> dict[str, object]:
    """Assemble ``run_nodes`` telemetry dict and attach scrubbed Sentry span attributes."""
    out: dict[str, object] = {"model_role": role}
    if effort is not None:
        out["effort"] = effort
    tel = getattr(meter, "last_telemetry", None) if meter is not None else None
    if tel is not None:
        from gtm_core.observability import attach_telemetry_attributes

        attach_telemetry_attributes(tel, model_role=role, effort=effort)
        for field_name in ("mcp_startup_ms", "ttft_ms", "turn_count", "tool_call_count"):
            val = getattr(tel, field_name, None)
            if val is not None:
                out[field_name] = val
    return out


def mark_lock_wait_cancelled(
    manifest: dict[str, object] | None,
    run_id: str,
    trigger: str,
    profile: str,
    graph: Graph,
) -> dict[str, object]:
    """Build or update a manifest when ``profile_lock`` wait is aborted by ``cancel_event``."""
    from .pipeline import new_manifest, runnable_frontier

    cancelled_m: dict[str, object] = (
        manifest if manifest is not None else new_manifest(run_id, trigger, profile, graph)
    )
    stages = cancelled_m.get("stages")
    frontier = runnable_frontier(graph, cancelled_m)
    target_node = frontier[0] if frontier else (graph.nodes[0].id if graph.nodes else "")
    if isinstance(stages, list) and target_node:
        for entry in stages:
            if isinstance(entry, dict) and entry.get("name") == target_node:
                entry["status"] = FAILED
                entry["error"] = "canceled"
                break
    return cancelled_m


def reset_from_node(graph: Graph, manifest: dict, node_id: str) -> list[str]:
    """Mark ``node_id`` and everything downstream of it re-runnable, in place.

    Returns the ids that were reset, in graph declaration order. Raises ``KeyError`` if
    ``node_id`` is not in ``graph`` before mutating anything.
    """
    graph.node(node_id)

    children: dict[str, list[str]] = {n.id: [] for n in graph.nodes}
    for n in graph.nodes:
        for dep in n.depends_on:
            children[dep].append(n.id)

    doomed: set[str] = set()
    stack = [node_id]
    while stack:
        current = stack.pop()
        if current in doomed:
            continue
        doomed.add(current)
        stack.extend(children.get(current, ()))

    ordered = [n.id for n in graph.nodes if n.id in doomed]
    by_name = {s.get("name"): s for s in manifest.get("stages", []) if isinstance(s, dict)}
    for name in ordered:
        entry = by_name.get(name)
        if entry is None:
            continue
        entry["status"] = PENDING
        for detail in ("started", "ended", "error", "outputs"):
            entry.pop(detail, None)
    return ordered


async def acquire_profile_lock_cancellable(
    lock_factory: Callable[..., object],
    content_root: Path,
    profile: str,
    *,
    cancel_event: asyncio.Event | None = None,
    on_waiting: Callable[[], Awaitable[None]] | None = None,
    poll_s: float = _LOCK_POLL_S,
) -> tuple[_LockCM | None, bool]:
    """Acquire ``profile_lock`` without blocking cancellation (PRD-102 ER-R5.4).

    Probes ``lock_factory(content_root, profile, blocking=False)`` so a contending run
    surfaces ``waiting_lock`` immediately (even when ``GTM_COMPANY_TURN_ENABLED=0``) and
    aborts within ``<= 1s`` when ``cancel_event`` fires. Falls back to the legacy blocking
    call when a test monkeypatches ``profile_lock`` with a mock lacking ``blocking=``.
    Returns ``(lock_cm, cancelled)``.
    """
    notified = False
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return None, True
        try:
            lock = lock_factory(content_root, profile, blocking=False)
        except TypeError:
            lock = lock_factory(content_root, profile)
            enter_fn = getattr(lock, "__enter__", None)
            if callable(enter_fn):
                await asyncio.to_thread(enter_fn)
                return cast("_LockCM", lock), False
            return None, False
        try:
            enter_fn = getattr(lock, "__enter__", None)
            if callable(enter_fn):
                enter_fn()
                return cast("_LockCM", lock), False
            return None, False
        except ProfileGone:
            raise
        except LockBusy:
            if not notified and on_waiting is not None:
                notified = True
                try:
                    await on_waiting()
                except (OSError, RuntimeError, TimeoutError, ValueError):
                    pass  # observer failure must never fail lock wait
            if cancel_event is None:
                await asyncio.sleep(poll_s)
            else:
                try:
                    await asyncio.wait_for(cancel_event.wait(), timeout=poll_s)
                    return None, True
                except TimeoutError:
                    continue


#: How much of the step's final message an outputs_missing error carries.
_SAID_CHARS = 300

#: Filesystem timestamp granularity slack: some filesystems round mtime to whole seconds.
_MTIME_SLACK_S = 2.0


def _emit_stage_context_metrics(
    manifest: dict[str, object], stage_name: str, role: str, profile: str, tally: object
) -> None:
    """Emit one structured run_context_metrics line for this stage."""
    try:
        from gtm_core.context_metrics import run_context_record

        as_dict_fn = getattr(tally, "as_dict", None)
        turns_detail_fn = getattr(tally, "turns_detail", None)
        tally_dict = cast("dict[str, object]", as_dict_fn()) if callable(as_dict_fn) else {}
        turns_detail = (
            cast("list[dict[str, object]]", turns_detail_fn()) if callable(turns_detail_fn) else []
        )
        run_id_raw = manifest.get("run_id") if isinstance(manifest, dict) else None
        rec = run_context_record(
            run_id=str(run_id_raw) if isinstance(run_id_raw, str) else None,
            workspace_id=os.environ.get("GTM_WORKSPACE_ID"),
            agent_id=None,
            profile=profile,
            warm_hit=False,
            session_runs=1,
            tally=tally_dict,
            context=None,
            turns_detail=turns_detail,
        )
        rec["stage"], rec["model_role"] = stage_name, role
        logging.getLogger("gtm.context_metrics").info(
            "run_context_metrics %s", json.dumps(rec, sort_keys=True)
        )
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        pass  # telemetry must never break a stage


def _written_since(p: Path, since: float) -> bool:
    """A non-empty file whose last write is no older than ``since`` (this turn's start)."""
    try:
        st = p.stat()
    except OSError:  # missing, unreadable, or raced away: not written by this turn
        return False
    return p.is_file() and st.st_size > 0 and st.st_mtime >= since - _MTIME_SLACK_S


def _outputs_missing(
    cfg: Config, profile: str, outputs: tuple[str, ...], text: str, since: float
) -> StageOutcome | None:
    """A FAILED outcome naming each declared output that is missing, empty or not written by THIS
    turn (a copy left by an earlier run must not satisfy the contract), else None."""
    missing = [
        rel for rel in outputs if not _written_since(cfg.content_root / profile / rel, since)
    ]
    if not missing:
        return None
    # The brain reported success but left nothing behind — the run that "completed" with zero
    # files and $21 spent (client issue #415). A declared output is a contract, not a hope.
    # A step can stop on purpose and write nothing (a connector not loaded, a question for the founder).
    # The run still fails, since it did not do its job, but the client must be able to see WHY: carry the
    # step's own last words after a separator the API parser cuts at (queries._run_summary).
    said = " ".join(text.split())[:_SAID_CHARS]
    return StageOutcome(
        status=FAILED,
        error="node finished without writing: "
        + ", ".join(missing)
        + (f" | it said: {said}" if said else ""),
        error_code="outputs_missing",
        text=text,
    )
