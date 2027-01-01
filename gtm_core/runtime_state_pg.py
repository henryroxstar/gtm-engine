"""Postgres runtime state: the hosted single store, written inside ``workspace_scope`` (PRD-107 SS-R2).

The third :class:`gtm_core.runtime_state.RuntimeStatePort` adapter, in its own module because
``runtime_state.py`` sits at the 500-line ceiling. This is the adapter the backend, the queue
worker and the loopback relay use directly: it holds a pool, so it needs no relay hop.

Two rules hold every method here:

  * **Every statement runs inside :func:`gtm_core.db.workspace_scope`**, so FORCE RLS is in force
    and the workspace is bound by the caller, never by a payload field.
  * **Spend and unit reads are single indexed queries.** ``arun_spend_usd`` names both
    ``workspace_id`` and ``run_id`` so the planner takes ``idx_cost_records_ws_run_v2`` (V104);
    no method here globs a ``costs.jsonl``.

Each operation has an ``a*`` async twin (what an async caller uses) and the port's synchronous
name, which delegates through :func:`gtm_core.runtime_state_sync.run_sync` and therefore refuses
inside a running loop — an ``asyncpg`` pool cannot be driven from a loop it was not created on.

The dispatch-claim SQL deliberately mirrors ``backend/services/dispatch_intents.py``: ``gtm_core``
may not import ``backend`` (PRD-107 EA-15), and the relay lives in ``agent``, which may not either.
Both read the kind→state map from :data:`gtm_core.dispatch_intents.KIND_TO_STATE`, so the one part
that could silently drift is shared rather than copied.
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from gtm_core import db_protocols
from gtm_core import runtime_state_sql as _sql
from gtm_core.db import workspace_scope
from gtm_core.dispatch_intents import (
    KIND_TO_STATE,
    OUTCOMES,
    decide,
    new_batch_id,
    qualified_scope,
    refusal_message,
)
from gtm_core.errors import InvalidInput, ValidationError
from gtm_core.metering.money import ZERO_DEC, quantize_usd
from gtm_core.runtime_state import (
    GENESIS_SHA256,
    AuditRow,
    ClaimOutcome,
    _profile_of,
    canonical_payload,
    current_node_id,
    row_sha256,
)
from gtm_core.runtime_state_sync import run_sync

_month_window = _sql.month_window
_RUN_SPEND = _sql.RUN_SPEND


def _canonical_json(payload: Mapping) -> str:
    """The chain's one canonical spelling, shared with the backfill (PRD-107 SS-R4)."""
    return canonical_payload(payload)


class PostgresRuntimeStateAdapter:
    """``workspace_audit_events`` / ``workspace_denial_events`` / ``cost_records`` for one workspace.

    Bound to ``(workspace_id, profile)`` at construction: neither is a per-call argument, so a
    caller cannot aim one workspace's adapter at another's rows, even by mistake.
    """

    def __init__(
        self,
        pool: db_protocols.Pool,
        workspace_id: str,
        profile: str,
        *,
        run_id: str | None = None,
        lease_epoch: int | None = None,
        node_id: str | None = None,
    ) -> None:
        self._pool = pool
        self._ws = workspace_id
        self._profile = _profile_of(profile)
        self._run_id = run_id
        self._lease_epoch = lease_epoch
        self._node_id = node_id

    def _scope(self):
        return workspace_scope(self._pool, self._ws)

    # -- spend -----------------------------------------------------------------------------
    async def arecord_cost(self, record: Mapping) -> str:
        """One spend row (or primary + deterministic unit rows for dict ``units``), deduped by ``record_id``.

        Uses V119's partial unique index on ``(workspace_id, record_id)`` so a retried worker write
        is an idempotent upsert of its own row, never a second charge for one model turn.
        RocketReach and Apollo emit mapping-shaped
        ``units`` (such as ``{"lookups": 5}`` or ``{"credits": 3}``); :func:`expand_unit_rows` in
        :mod:`gtm_core.runtime_state_sql` splits multi-key dicts into one primary row carrying the
        dollar total and deterministic ``uuid5`` secondary unit rows carrying zero USD so retries
        remain idempotent and pooled unit totals stay exact.
        """
        row = dict(record)
        record_id = str(row.get("record_id") or uuid.uuid4())
        raw_usd = row.get("cost_usd") if row.get("cost_usd") is not None else row.get("cost_usd_v2")
        try:
            raw_dec = Decimal(str(0 if raw_usd is None else raw_usd))
        except InvalidOperation as exc:
            raise InvalidInput(f"cost_usd must be a finite decimal, got {raw_usd!r}") from exc
        if not raw_dec.is_finite() or raw_dec < ZERO_DEC:
            raise InvalidInput(f"cost_usd must be finite and >= 0, got {raw_usd!r}")
        usd = quantize_usd(raw_dec)
        stamp = self._run_id or row.get("run_id")
        stage = (
            row.get("stage")
            or row.get("runtime")
            or ("metering_lost" if row.get("kind") == "metering_lost" else None)
        )
        model = row.get("model") or row.get("model_or_sku") or None
        source = str(row.get("source") or "mcp_worker")
        tool = row.get("tool")
        unit_rows = _sql.expand_unit_rows(record_id, usd, row)
        async with self._scope() as conn:
            for rid, row_usd, units_dec, unit_kind in unit_rows:
                await conn.execute(
                    _sql.INSERT_COST,
                    self._ws,
                    self._profile,
                    str(stamp) if stamp else None,
                    stage,
                    model,
                    row_usd,
                    rid,
                    source,
                    tool,
                    units_dec,
                    unit_kind,
                    self._lease_epoch,
                    self._node_id or current_node_id(),
                )
        return record_id

    async def amonth_cost_total(self, year_month: str | None = None) -> float:
        """Sum ``cost_usd_v2`` for this profile over a half-open UTC month window.

        Uses ``[start, end)`` from :func:`gtm_core.runtime_state_sql.month_window` so the planner
        can satisfy the query from an index rather than scanning every historical cost row.
        """
        start, end = _sql.month_window(year_month)
        async with self._scope() as conn:
            val = await conn.fetchval(_sql.MONTH_COST, self._ws, self._profile, start, end)
        return float(val or 0.0)

    async def aunit_total(self, tool: str, unit_key: str, year_month: str | None = None) -> float:
        """A pooled non-dollar unit total (MM4): flat-subscription connectors record a COUNT that
        no dollar cap sees. Queries a half-open UTC month window so an index can serve it."""
        start, end = _sql.month_window(year_month)
        async with self._scope() as conn:
            row = await conn.fetchrow(_sql.UNIT_TOTAL, self._ws, tool, unit_key, start, end)
        return float(row["total"]) if row else 0.0

    async def arun_spend_usd(self, run_id: str) -> Decimal:
        """What one run has cost. Names both ``workspace_id`` and ``run_id`` so Postgres takes
        ``idx_cost_records_ws_run_v2`` (V104) rather than V056's un-scoped run_id index."""
        async with self._scope() as conn:
            row = await conn.fetchrow(_sql.RUN_SPEND, self._ws, run_id)
        return Decimal(str(row["usd"])) if row else Decimal(0)

    # -- audit chain -----------------------------------------------------------------------
    async def aappend_audit(
        self, event_type: str, payload: Mapping, *, run_id: str | None = None
    ) -> AuditRow:
        """Append one hash-chained row. The lock and the INSERT share ONE transaction.

        That is what makes 20 callers starting from an empty chain serialise into ``seq = 1..20``
        instead of all reading ``max(seq) = 0`` (PRD-107 SS-T2).
        """
        body = dict(payload)
        stamp = self._run_id or run_id
        blob = _canonical_json(body)
        async with self._scope() as conn:
            await conn.execute(_sql.AUDIT_LOCK, f"{self._ws}:{self._profile}")
            tail = await conn.fetchrow(_sql.AUDIT_TAIL, self._ws, self._profile)
            seq = int(tail["max_seq"]) + 1
            prev = str(tail["prev_sha256"] or GENESIS_SHA256)
            row = await conn.fetchrow(
                _sql.INSERT_AUDIT,
                self._ws,
                self._profile,
                stamp,
                seq,
                event_type,
                blob,
                prev,
                row_sha256(prev, seq, event_type, body),
            )
        return _sql.row_to_audit(row)

    async def aaudit_rows(self, *, limit: int | None = None) -> list[AuditRow]:
        async with self._scope() as conn:
            rows = await conn.fetch(_sql.AUDIT_ROWS, self._ws, self._profile)
        out = [_sql.row_to_audit(r) for r in rows]
        return out[-limit:] if limit else out

    async def apublished_content_hashes(self) -> set[str]:
        """Last event wins per digest in ``seq`` order — matching ``Ledgers.published_content_hashes``
        so a voided schedule re-blocks when re-booked while never freeing live published bytes."""
        async with self._scope() as conn:
            rows = await conn.fetch(
                _sql.COMMITTED_HASHES, self._ws, self._profile, list(_sql.COMMITTED_EVENTS)
            )
        last: dict[str, str] = {}
        for row in rows:
            digest = str(row["digest"])
            if row["event_type"] == "schedule_voided":
                if last.get(digest) == "scheduled":
                    last.pop(digest, None)
                continue
            last[digest] = str(row["event_type"])
        return set(last)

    # -- denials ---------------------------------------------------------------------------
    async def aappend_denial(self, record: Mapping) -> None:
        """Append one permission or admission refusal to ``workspace_denial_events``."""
        body = dict(record)
        detail = {
            k: v for k, v in body.items() if k not in {"tool", "tool_name", "reason", "run_id"}
        }
        async with self._scope() as conn:
            await conn.execute(
                _sql.INSERT_DENIAL,
                self._ws,
                self._profile,
                self._run_id or body.get("run_id"),
                str(body.get("tool") or body.get("tool_name") or "unknown"),
                str(body.get("reason") or body.get("outcome") or "denied"),
                _canonical_json(detail),
            )

    async def adenials_summary(self, days: int = 7, recent: int = 10) -> dict:
        """Aggregate ``workspace_denial_events`` over the trailing ``days`` window into the exact
        summary dictionary shape returned by ``Ledgers.denials_summary``."""
        cutoff = datetime.now(UTC) - timedelta(days=days)
        async with self._scope() as conn:
            rows = await conn.fetch(_sql.DENIAL_ROWS, self._ws, self._profile, cutoff)
        return _sql.summarize_denials(self._profile, days, recent, rows)

    # -- dispatch intents ------------------------------------------------------------------
    async def aclaim_dispatch(
        self,
        scope: str,
        recipients: Sequence[str],
        *,
        tool: str,
        label: str | None = None,
        provider: str = "saleshandy",
    ) -> ClaimOutcome:
        """Claim recipients under a per-scope advisory lock and per-recipient ``generation`` counter.

        Mirrors ``backend/services/dispatch_intents.py`` (SS-H4): binds ``provider``, computes
        ``generation = count(failed/not_sent/removed) + 1`` so retries after a failed or released
        send never hit the partial unique claim index, and retries once on ``UniqueViolationError``.
        """
        prov = (provider or "saleshandy").strip().casefold()
        qualified = qualified_scope(prov, scope)
        wanted = list(dict.fromkeys(recipients))
        if not wanted:
            return ClaimOutcome(
                False,
                None,
                "empty_batch",
                (),
                refusal_message("empty_batch", qualified, (), count=0, label=label),
            )
        batch_id = new_batch_id()
        asyncpg_mod = sys.modules.get("asyncpg")
        uniq_err = getattr(asyncpg_mod, "UniqueViolationError", None)
        retry_errors: tuple[type[BaseException], ...] = (
            (uniq_err,)
            if isinstance(uniq_err, type) and issubclass(uniq_err, BaseException)
            else ()
        )
        for attempt in range(2):
            try:
                return await self._claim_once(qualified, wanted, tool, label, batch_id, prov)
            except retry_errors:
                if attempt == 0:
                    continue
                raise
        raise AssertionError("unreachable")  # pragma: no cover

    async def _claim_once(
        self,
        qualified: str,
        wanted: list[str],
        tool: str,
        label: str | None,
        batch_id: str,
        provider: str,
    ) -> ClaimOutcome:
        async with self._scope() as conn:
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1))", f"{self._ws}|{qualified}"
            )
            if await conn.fetchval(_sql.DISPATCH_HOLD, self._ws) == "hold":
                return ClaimOutcome(
                    False,
                    None,
                    "on_hold",
                    (),
                    refusal_message("on_hold", qualified, (), count=len(wanted), label=label),
                )
            rows = await conn.fetch(_sql.DISPATCH_LATEST, self._ws, qualified, wanted)
            decision = decide({r["recipient_key"]: KIND_TO_STATE[r["kind"]] for r in rows}, wanted)
            if not decision.ok:
                return ClaimOutcome(
                    False,
                    None,
                    decision.code,
                    tuple(decision.overlap),
                    refusal_message(
                        decision.code or "",
                        qualified,
                        decision.overlap,
                        count=len(wanted),
                        label=label,
                    ),
                )
            gens = {
                r["recipient_key"]: int(r["n"])
                for r in await conn.fetch(
                    _sql.DISPATCH_GENS, self._ws, qualified, wanted, list(_sql.RELEASE_KINDS)
                )
            }
            await conn.execute(
                _sql.INSERT_CLAIM,
                self._ws,
                batch_id,
                qualified,
                tool,
                label,
                wanted,
                [gens.get(k, 0) + 1 for k in wanted],
                provider,
            )
        return ClaimOutcome(True, batch_id, None, (), "")

    async def arecord_dispatch_outcome(
        self, batch_id: str, state: str, *, detail: str | None = None
    ) -> None:
        if state not in OUTCOMES:
            raise ValidationError(message=f"unknown outcome {state!r}")
        async with self._scope() as conn:
            owned = await conn.fetch(_sql.DISPATCH_OWNED, self._ws, batch_id)
            if owned:
                await conn.execute(
                    _sql.INSERT_DISPATCH_EVENTS,
                    self._ws,
                    batch_id,
                    detail,
                    [r["sequence_id"] for r in owned],
                    [r["recipient_key"] for r in owned],
                    [state for _ in owned],
                )

    async def adispatch_rows(self, scope: str | None = None) -> list[dict]:
        qualified = None if scope is None else qualified_scope("saleshandy", scope)
        async with self._scope() as conn:
            rows = await conn.fetch(_sql.DISPATCH_ROWS, self._ws, qualified)
        return [dict(r) for r in rows]

    # -- the port's synchronous names --------------------------------------------------------
    def record_cost(self, record: Mapping) -> str:
        return run_sync(self.arecord_cost(record))

    def month_cost_total(self, year_month: str | None = None) -> float:
        return run_sync(self.amonth_cost_total(year_month))

    def unit_total(self, tool: str, unit_key: str, year_month: str | None = None) -> float:
        return run_sync(self.aunit_total(tool, unit_key, year_month))

    def run_spend_usd(self, run_id: str) -> Decimal:
        return run_sync(self.arun_spend_usd(run_id))

    def append_audit(
        self, event_type: str, payload: Mapping, *, run_id: str | None = None
    ) -> AuditRow:
        return run_sync(self.aappend_audit(event_type, payload, run_id=run_id))

    def audit_rows(self, *, limit: int | None = None) -> list[AuditRow]:
        return run_sync(self.aaudit_rows(limit=limit))

    def published_content_hashes(self) -> set[str]:
        return run_sync(self.apublished_content_hashes())

    def append_denial(self, record: Mapping) -> None:
        run_sync(self.aappend_denial(record))

    def denials_summary(self, days: int = 7, recent: int = 10) -> dict:
        return run_sync(self.adenials_summary(days=days, recent=recent))

    def claim_dispatch(
        self,
        scope: str,
        recipients: Sequence[str],
        *,
        tool: str,
        label: str | None = None,
        provider: str = "saleshandy",
    ) -> ClaimOutcome:
        return run_sync(
            self.aclaim_dispatch(scope, recipients, tool=tool, label=label, provider=provider)
        )

    def record_dispatch_outcome(
        self, batch_id: str, state: str, *, detail: str | None = None
    ) -> None:
        run_sync(self.arecord_dispatch_outcome(batch_id, state, detail=detail))

    def dispatch_rows(self, scope: str | None = None) -> list[dict]:
        return run_sync(self.adispatch_rows(scope))
