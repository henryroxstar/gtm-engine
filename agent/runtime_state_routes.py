"""The runtime-state relay's route table, including the three sandbox sidecar routes (PRD-107 SS-R2, PRD-108 ES-R3).

Extracted from :mod:`agent.runtime_state_relay` for two reasons, one of them §R10 and one of them
the design: that module was at 493 physical lines against the 500-line cap for a file not on the
complexity allowlist, and ES-R3 adds three routes to the same table. The honest way to make room is a
new module, not a shorter comment. The design reason is that the table is the relay's *surface* —
what a child may ask for — and it reads better as one list than scattered below the HTTP plumbing.

Every handler has the same shape: ``(relay, lease, payload) -> (status, body)``. The lease is
already validated by the time a handler runs, so nothing here re-authenticates; what each handler
does add is its own argument validation, because a valid lease is not a valid request.

The last three routes are the ``ES-R3`` sidecar. They exist because a sandbox on ``sandbox_egress``
cannot reach the news database, the deck renderer or the motion renderer: ``ES-R4``'s host firewall
drops RFC1918, loopback and link-local from ``br-gtm-sbx`` by design, and the news database is not
on a network the sandbox joins at all. So the sandbox posts here, through the relay socket the
broker bind-mounts read-only, and the WORKER — which does hold ``NEWS_DB_DSN`` and the internal
renderer addresses — makes the call. That is the difference between a capability the run holds and
one it can print.

Each of the three forwards through the module that already owns the destination, so no new §R6
egress surface is added: news through :func:`agent.mcp.news.server.run_readonly_query` (the same
three-layer read-only discipline the MCP tool uses), deck through
:func:`agent.mcp.deck.server.forward_render` (inside ``/agent/mcp/deck/**``, already registered),
motion through :func:`gtm_core.screen_ui.html_backend.forward_motion_render` (already registered).
"""

from __future__ import annotations

import asyncio
import os
import stat
import uuid
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from gtm_core.deploy_env import news_workspaces

if TYPE_CHECKING:  # pragma: no cover - typing only; a runtime import would be a cycle
    from .runtime_state_lease import StateRelayLease
    from .runtime_state_relay import RuntimeStateRelay

_Handler = Callable[["RuntimeStateRelay", "StateRelayLease", Mapping], Awaitable[tuple[int, dict]]]

#: PRD-108 ``ES-R3``: the bound on a sidecar payload. The relay already caps a request body at
#: 4 MiB; this is the same number named at the route, so a reader of the sidecar code does not have
#: to go and find the transport's limit to know what "bounded" means.
MAX_SIDECAR_SQL_BYTES = 64 * 1024


def _audit_row_json(row) -> dict:
    return {
        "seq": row.seq,
        "event_type": row.event_type,
        "payload": row.payload,
        "prev_sha256": row.prev_sha256,
        "row_sha256": row.row_sha256,
        "run_id": row.run_id,
        "recorded_at": row.recorded_at,
    }


async def _cost(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    cost = payload.get("cost")
    if not isinstance(cost, dict):
        return 422, {"error": "cost must be an object"}
    claimed_run_id = cost.get("run_id")
    if lease.run_id and claimed_run_id and str(claimed_run_id) != str(lease.run_id):
        return 422, {"error": "cost run_id conflicts with relay lease"}
    record_id = await relay._guarded(lease, lambda a: a.arecord_cost(cost))
    return 200, {"record_id": str(record_id)}


async def _unit_total(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    tool = str(payload.get("tool") or "")
    unit_kind = str(payload.get("unit_kind") or "")
    if not tool or not unit_kind:
        return 422, {"error": "tool and unit_kind are required"}
    year_month = payload.get("year_month")
    total = await relay._guarded(
        lease, lambda a: a.aunit_total(tool, unit_kind, str(year_month) if year_month else None)
    )
    return 200, {"total": float(total)}


async def _run_spend(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    run_id = str(payload.get("run_id") or lease.run_id or "")
    if not run_id:
        return 422, {"error": "run_id is required"}
    usd = await relay._guarded(lease, lambda a: a.arun_spend_usd(run_id))
    return 200, {"usd": str(usd)}


async def _audit(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    event_type = str(payload.get("event_type") or "")
    body = payload.get("payload")
    if not event_type or not isinstance(body, dict):
        return 422, {"error": "event_type and an object payload are required"}
    claimed_run_id = payload.get("run_id")
    if lease.run_id and claimed_run_id and str(claimed_run_id) != str(lease.run_id):
        return 422, {"error": "audit run_id conflicts with relay lease"}
    run_id = lease.run_id or claimed_run_id
    row = await relay._guarded(
        lease, lambda a: a.aappend_audit(event_type, body, run_id=str(run_id) if run_id else None)
    )
    return 200, _audit_row_json(row)


async def _audit_query(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    if payload.get("committed_hashes"):
        hashes = await relay._guarded(lease, lambda a: a.apublished_content_hashes())
        return 200, {"hashes": sorted(hashes)}
    limit = payload.get("limit")
    rows = await relay._guarded(
        lease, lambda a: a.aaudit_rows(limit=int(limit) if isinstance(limit, int) else None)
    )
    return 200, {"rows": [_audit_row_json(r) for r in rows]}


async def _denial(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    denial = payload.get("denial")
    if not isinstance(denial, dict):
        return 422, {"error": "denial must be an object"}
    claimed_run_id = denial.get("run_id")
    if lease.run_id and claimed_run_id and str(claimed_run_id) != str(lease.run_id):
        return 422, {"error": "denial run_id conflicts with relay lease"}
    await relay._guarded(lease, lambda a: a.aappend_denial(denial))
    return 200, {"ok": True}


async def _dispatch_claim(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    scope = str(payload.get("scope") or "")
    recipients = payload.get("recipients")
    tool = str(payload.get("tool") or "")
    if not scope or not tool or not isinstance(recipients, list):
        return 422, {"error": "scope, tool and a recipients list are required"}
    label = payload.get("label")
    provider = str(payload.get("provider") or "saleshandy")
    outcome = await relay._guarded(
        lease,
        lambda a: a.aclaim_dispatch(
            scope,
            [str(r) for r in recipients],
            tool=tool,
            label=str(label) if label else None,
            provider=provider,
        ),
    )
    return 200, {
        "ok": outcome.ok,
        "batch_id": outcome.batch_id,
        "reason": outcome.reason,
        "overlap": list(outcome.overlap),
        "message": outcome.message,
    }


async def _dispatch_outcome(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    batch_id = str(payload.get("batch_id") or "")
    state = str(payload.get("state") or "")
    if not batch_id or not state:
        return 422, {"error": "batch_id and state are required"}
    detail = payload.get("detail")
    await relay._guarded(
        lease,
        lambda a: a.arecord_dispatch_outcome(
            batch_id, state, detail=str(detail) if detail is not None else None
        ),
    )
    return 200, {"ok": True}


async def _denials_summary(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    days = int(payload.get("days") or 7)
    recent = int(payload.get("recent") or 10)
    summary = await relay._guarded(lease, lambda a: a.adenials_summary(days=days, recent=recent))
    return 200, summary


async def _month_cost(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    year_month = payload.get("year_month")
    total = await relay._guarded(
        lease, lambda a: a.amonth_cost_total(str(year_month) if year_month else None)
    )
    return 200, {"total": float(total)}


async def _dispatch_rows(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    scope = payload.get("scope")
    rows = await relay._guarded(lease, lambda a: a.adispatch_rows(str(scope) if scope else None))
    return 200, {"rows": rows}


# ── PRD-108 ES-R3: the three sidecar routes a sandbox reaches instead of an internal service ────


def _news_admitted(lease: StateRelayLease) -> bool:
    """Whether this lease's workspace is on the operator's news allowance.

    Reads the lease, never the payload: the lease's HMAC covers the workspace, so a payload cannot
    claim a different one and get the news database with it (that spoof is refused upstream by
    ``_scope_conflict`` anyway). ``news_workspaces()`` fails CLOSED — one malformed entry in
    ``GTM_NEWS_WORKSPACE_IDS`` grants nobody — so a typo in the operator's list is a ``403`` here
    rather than a news database handed to every workspace.
    """
    try:
        workspace = uuid.UUID(str(lease.workspace_id))
    except (ValueError, TypeError, AttributeError):
        return False
    return workspace in news_workspaces()


async def _sidecar_news_query(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    """Run one read-only news query for an allowlisted workspace. ``403`` for everyone else.

    ``NEWS_DB_DSN`` never crosses into the sandbox: the query is executed here, in the worker, by
    the same function the ``news`` MCP tool uses, so the read-only transaction, the always-rollback
    and the one-statement-only guarantee of the extended query protocol are the ones that were
    already reviewed rather than a second copy of them.

    ``403`` and not ``404`` for a workspace off the list: the route's existence is not a secret (it
    is in this file and in the PRD), and a ``404`` would send the caller looking for a typo in its
    own request instead of at the operator's allowance list.
    """
    if not _news_admitted(lease):
        return 403, {
            "error": "this workspace is not on GTM_NEWS_WORKSPACE_IDS, so it gets no news query"
        }
    sql = payload.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        return 422, {"error": "sql must be a non-empty string"}
    if len(sql.encode("utf-8")) > MAX_SIDECAR_SQL_BYTES:
        return 413, {"error": f"sql exceeds {MAX_SIDECAR_SQL_BYTES} bytes"}
    from agent.mcp.news.server import run_readonly_query

    async with relay._semaphore:
        rows = await run_readonly_query(sql)
    return 200, {"rows": rows}


_ALL_SIDECAR_PATH_KEYS = frozenset(
    {"slides_md_path", "stage_dir", "composition_path", "out_dir", "output_path"}
)
_DECK_PATH_KEYS = frozenset({"slides_md_path", "output_path"})
_MOTION_PATH_KEYS = frozenset({"stage_dir", "composition_path", "out_dir"})


def _has_symlink_component(raw_path: Path) -> bool:
    """True when ``raw_path`` or any ancestor inside the path is a symlink."""
    cur = raw_path
    while True:
        try:
            st = os.lstat(cur)
            if stat.S_ISLNK(st.st_mode):
                return True
        except FileNotFoundError:
            pass
        except OSError:
            return True
        parent = cur.parent
        if parent == cur:
            return False
        cur = parent


def _confine_scratch_payload(
    relay: RuntimeStateRelay,
    lease: StateRelayLease,
    payload: Mapping,
    allowed_path_keys: frozenset[str],
) -> tuple[dict | None, tuple[int, dict] | None]:
    """Confine every path-bearing sidecar field to ``<scratch_root>/<lease.run_id>`` (SBX-C1)."""
    run_id = (lease.run_id or "").strip()
    if not run_id or "/" in run_id or ".." in run_id:
        return None, (
            403,
            {
                "error": (
                    "sidecar render refused: run lease carries no bound run_id; "
                    "start the run with a run-scoped RuntimeStateRelay lease"
                )
            },
        )
    scratch_root = getattr(relay, "scratch_root", None) or Path("/var/lib/gtm-scratch")
    allowed_root = Path(os.path.realpath(Path(scratch_root) / run_id))

    confined: dict = dict(payload)
    for key in payload:
        is_path_key = key in _ALL_SIDECAR_PATH_KEYS or key.endswith(("_path", "_dir"))
        if is_path_key and key not in allowed_path_keys:
            return None, (
                422,
                {"error": f"sidecar render refused: unsupported path field {key!r}"},
            )
    for key in allowed_path_keys:
        if key not in payload or payload[key] is None:
            continue
        raw = payload[key]
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            return None, (
                422,
                {"error": f"sidecar render refused: {key!r} must be a non-empty path string"},
            )
        candidate = Path(raw)
        if not candidate.is_absolute() or ".." in candidate.parts:
            return None, (
                422,
                {
                    "error": (
                        f"sidecar render refused: {key!r} must be an absolute path inside "
                        f"{allowed_root} with no parent traversal"
                    )
                },
            )
        if _has_symlink_component(candidate):
            return None, (
                422,
                {"error": f"sidecar render refused: symlink path rejected for {key!r}"},
            )
        resolved = Path(os.path.realpath(candidate))
        if resolved != allowed_root and allowed_root not in resolved.parents:
            return None, (
                422,
                {
                    "error": (
                        f"sidecar render refused: {key!r} resolves outside this run's scratch "
                        f"directory {allowed_root}"
                    )
                },
            )
        confined[key] = str(resolved)
    return confined, None


async def _sidecar_deck_render(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    """Forward one bounded deck export to ``deck-renderer`` — the worker holds the address.

    The forwarding, the size bound and the renderer's host allow-list all live in
    :func:`agent.mcp.deck.server.forward_render`, which is inside the ``/agent/mcp/deck/**`` §R6
    registration. Nothing here invents a destination.
    """
    confined, refusal = _confine_scratch_payload(relay, lease, payload, _DECK_PATH_KEYS)
    if refusal is not None:
        return refusal
    from agent.mcp.deck.server import forward_render

    async with relay._semaphore:
        return await forward_render(confined)


async def _sidecar_motion_render(
    relay: RuntimeStateRelay, lease: StateRelayLease, payload: Mapping
) -> tuple[int, dict]:
    """Forward one bounded motion scene to ``GTM_MOTION_RENDERER_HOST`` — the worker holds it.

    Run in a thread because the forwarder is sync ``urllib`` (matching the module that already owns
    that dispatch), and this relay's loop also serves the ledger writes that ``heartbeat`` and the
    spend checks depend on — blocking it for a 180 s render would starve them (PRD-107 ST-10).
    """
    confined, refusal = _confine_scratch_payload(relay, lease, payload, _MOTION_PATH_KEYS)
    if refusal is not None:
        return refusal
    from gtm_core.screen_ui.html_backend import forward_motion_render

    async with relay._semaphore:
        return await asyncio.to_thread(forward_motion_render, confined)


#: The relay's whole surface. Keyed by exact path — the router does no prefix or pattern matching,
#: so a route that is not listed here is a ``404`` and there is no way to reach one by reshaping a
#: path.
ROUTES: dict[str, _Handler] = {
    "/v1/state/cost": _cost,
    "/v1/state/month-cost": _month_cost,
    "/v1/state/unit-total": _unit_total,
    "/v1/state/run-spend": _run_spend,
    "/v1/state/audit": _audit,
    "/v1/state/audit-query": _audit_query,
    "/v1/state/denial": _denial,
    "/v1/state/denials-summary": _denials_summary,
    "/v1/state/dispatch-claim": _dispatch_claim,
    "/v1/state/dispatch-outcome": _dispatch_outcome,
    "/v1/state/dispatch-rows": _dispatch_rows,
    # PRD-108 ES-R3: the sidecar half. A sandbox reaches an internal service through these and
    # never by joining its network.
    "/v1/sidecar/news-query": _sidecar_news_query,
    "/v1/sidecar/deck-render": _sidecar_deck_render,
    "/v1/sidecar/motion-render": _sidecar_motion_render,
}
