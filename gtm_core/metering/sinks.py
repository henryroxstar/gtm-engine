"""The two sinks (JSONL, Postgres) and the best-effort meter / ameter writers."""

from __future__ import annotations

import asyncio
import logging
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from ..offload import run_blocking
from ..runtime_state import current_node_id
from .fallback import _append_pg_fallback
from .money import ZERO_DEC, quantize_credits, quantize_usd, usd_to_credits
from .plan import _effective_plan_cap_usd
from .record import CostRecord, _utc_now_iso
from .tables import _PG_TABLES

if TYPE_CHECKING:  # type hints only — no runtime import of the duck-typed pool contract
    from gtm_core import db_protocols

_log = logging.getLogger("gtm_core.metering")

__all__ = [
    "Sink",
    "JsonlSink",
    "PgSink",
    "meter",
    "ameter",
    "_with_ts",
    "HOSTED_RETRY_DELAYS_S",
]

HOSTED_RETRY_DELAYS_S: tuple[float, ...] = (0.2, 1.0, 3.0, 6.0)


@runtime_checkable
class Sink(Protocol):
    """Synchronous sink (VPS / JSONL)."""

    def write(self, rec: CostRecord) -> None: ...
    def month_total(self, scope: str | None = None) -> float: ...


class JsonlSink:
    """Sync sink over ``content/<profile>/costs.jsonl`` — wraps :class:`Ledgers`."""

    def __init__(self, cfg: Any, profile: str) -> None:
        from gtm_core.ledgers import Ledgers

        self._ledgers = Ledgers(cfg, profile)
        self._profile = profile

    def write(self, rec: CostRecord) -> None:
        payload = rec.to_jsonl_dict()
        payload.setdefault("profile", self._profile)
        self._ledgers.append_cost(payload)

    def month_total(self, scope: str | None = None) -> float:
        return self._ledgers.month_cost_total()


class PgSink:
    """Async sink over a Postgres cost table (``cost_records`` or ``mcp_calls``)."""

    def __init__(self, pool: Any, table: str) -> None:
        if table not in _PG_TABLES:
            raise ValueError(f"unknown cost table {table!r} (expected one of {sorted(_PG_TABLES)})")
        self._pool = pool
        self._table = table
        self._spec = _PG_TABLES[table]

    @property
    def pool(self) -> db_protocols.Pool:
        """The pool this sink writes through."""
        return self._pool

    def _row_for_table(self, rec: CostRecord) -> tuple[Any, ...]:
        """Project a CostRecord onto the target table's ordered column tuple."""
        cost = quantize_usd(rec.cost_usd)
        if self._table == "cost_records":
            return (
                rec.workspace_id,
                rec.profile or "",
                rec.run_id,
                rec.stage,
                rec.model_or_sku,
                rec.input_tokens,
                rec.output_tokens,
                cost,
                rec.agent_id,
                rec.basis,
                rec.attempt,
                uuid.UUID(rec.record_id) if rec.record_id else None,
                rec.duration_ms,
                rec.ttft_ms,
                rec.mcp_startup_ms,
                rec.turn_count or None,
                rec.tool_call_count or None,
                rec.cache_read_input_tokens or None,
                rec.cache_creation_input_tokens or None,
                rec.lease_epoch,
                rec.node_id or current_node_id(),
            )
        if self._table == "unified_metering_log":
            cost_credits = (
                quantize_credits(rec.cost_credits)
                if rec.cost_credits is not None
                else usd_to_credits(cost)
            )
            run_uuid = None
            if rec.run_id:
                try:
                    run_uuid = uuid.UUID(rec.run_id)
                except Exception:
                    run_uuid = None
            api_key_uuid = None
            if rec.api_key_id:
                try:
                    api_key_uuid = uuid.UUID(rec.api_key_id)
                except Exception:
                    api_key_uuid = None
            agent_uuid = None
            if rec.agent_id:
                try:
                    agent_uuid = uuid.UUID(rec.agent_id)
                except Exception:
                    agent_uuid = None
            return (
                rec.workspace_id,
                rec.runtime,
                rec.op or rec.source,
                cost_credits,
                rec.profile or "",
                rec.model_or_sku,
                rec.input_tokens,
                rec.output_tokens,
                cost,
                run_uuid,
                api_key_uuid,
                agent_uuid,
                rec.duration_ms,
            )
        return (
            rec.workspace_id,
            rec.api_key_id,
            rec.op or rec.source,  # tool_name
            rec.profile or "",
            rec.model_or_sku,
            rec.input_tokens,  # prompt_tokens
            rec.output_tokens,  # completion_tokens
            cost,
        )

    async def awrite(self, rec: CostRecord, *, conn: Any = None) -> None:
        """Insert one cost record."""
        cols = self._spec["columns"]
        placeholders = ", ".join(f"${i + 1}" for i in range(len(cols)))
        if self._table == "cost_records":
            run_idx = cols.index("run_id") + 1
            epoch_idx = cols.index("lease_epoch") + 1
            billable_expr = (
                f"CASE WHEN ${run_idx}::text IS NULL OR ${epoch_idx}::bigint IS NULL THEN true "  # nosec B608
                f"ELSE COALESCE((SELECT r.lease_epoch = ${epoch_idx}::bigint "
                f"FROM runs r WHERE r.id::text = ${run_idx}::text), true) END"
            )
            sql = (
                f"INSERT INTO {self._table}({', '.join(cols)}, billable) "  # noqa: S608 # nosec B608
                f"VALUES ({placeholders}, {billable_expr})"
                " ON CONFLICT (workspace_id, record_id) WHERE record_id IS NOT NULL"
                " DO UPDATE SET cost_usd_v2 = EXCLUDED.cost_usd_v2,"
                " input_tokens = EXCLUDED.input_tokens,"
                " output_tokens = EXCLUDED.output_tokens"
            )
        else:
            sql = f"INSERT INTO {self._table}({', '.join(cols)}) VALUES ({placeholders})"  # noqa: S608 # nosec B608 — table/cols from the _PG_TABLES allowlist
        args = self._row_for_table(rec)
        if conn is not None:
            await conn.execute(sql, *args)
            return
        async with self._pool.acquire() as c:
            await c.execute(sql, *args)

    async def cap_and_spent(
        self, workspace_id: str, *, conn: Any = None
    ) -> tuple[Decimal, Decimal] | None:
        """Return (cap_usd, month_to_date_spent_usd) for the workspace, or None."""
        ts_col = self._spec["ts_col"]
        if self._table in ("cost_records", "unified_metering_log"):
            from gtm_core.runtime_state import hosted_single_store

            source_filter = (
                "" if hosted_single_store() else "AND COALESCE(c.source, 'brain') = 'brain' "
            )
            spent_expr = (
                "(COALESCE((SELECT SUM(c.cost_usd_v2) FROM billable_cost_records c "  # nosec B608
                "WHERE c.workspace_id = s.workspace_id "
                f"{source_filter}"
                "AND date_trunc('month', c.recorded_at AT TIME ZONE 'UTC') "
                "= date_trunc('month', now() AT TIME ZONE 'UTC')), 0) + "
                "COALESCE((SELECT SUM(u.cost_usd_v2) "
                "FROM unified_metering_log u "
                "WHERE u.workspace_id = s.workspace_id "
                "AND date_trunc('month', u.recorded_at AT TIME ZONE 'UTC') "
                "= date_trunc('month', now() AT TIME ZONE 'UTC') "
                # F2: a backend run charge orphaned by retention (run_id FK SET NULL) is not
                # MCP spend — its cost_records rows survive and are counted in the brain sum.
                "AND (u.runtime = 'mcp' OR (u.run_id IS NULL AND u.runtime <> 'backend'))), 0))"
            )
            join_clause = ""
        else:
            spent_expr = "COALESCE(SUM(t.cost_usd_v2), 0)"
            join_clause = (
                f"LEFT JOIN {self._table} t ON t.workspace_id = s.workspace_id "
                f"AND date_trunc('month', t.{ts_col} AT TIME ZONE 'UTC') "
                f"= date_trunc('month', now() AT TIME ZONE 'UTC')"
            )
        sql = f"""
            SELECT s.monthly_cost_cap_usd_v2 AS cap,
                   s.plan_cost_cap_usd_v2 AS plan_cap,
                   s.entitlement AS entitlement,
                   s.status AS status,
                   s.current_period_end AS current_period_end,
                   {spent_expr} AS spent
            FROM   subscriptions s
            {join_clause}
            WHERE  s.workspace_id = $1
            GROUP  BY s.id
        """  # noqa: S608 # nosec B608 — ts_col/table come from the internal _PG_TABLES allowlist
        if conn is not None:
            row = await conn.fetchrow(sql, workspace_id)
        else:
            async with self._pool.acquire() as c:
                row = await c.fetchrow(sql, workspace_id)
        if row is None:
            return None
        cap, spent = quantize_usd(row["cap"] or ZERO_DEC), quantize_usd(row["spent"] or ZERO_DEC)
        if any(k in row for k in ("status", "entitlement", "plan_cap", "current_period_end")):
            cap = _effective_plan_cap_usd(
                {
                    "status": row.get("status", "active"),
                    "current_period_end": row.get("current_period_end"),
                    "entitlement": row.get("entitlement", "pro"),
                    "monthly_cost_cap_usd": cap,
                    "plan_cost_cap_usd": row.get("plan_cap", cap),
                }
            )
        return cap, spent


def meter(rec: CostRecord, *, sink: Sink) -> None:
    """Append a cost record via a sync sink."""
    try:
        if rec.ts is None:
            rec = _with_ts(rec)
        sink.write(rec)
    except Exception:  # noqa: BLE001 — metering must never break the metered call
        return


async def ameter(rec: CostRecord, *, sink: PgSink, conn: Any = None) -> None:
    """Insert a cost record via an async (Postgres) sink."""
    from gtm_core.runtime_state import hosted_single_store

    if hosted_single_store():
        await _ameter_fail_closed(rec, sink=sink, conn=conn)
        return
    try:
        if rec.ts is None:
            rec = _with_ts(rec)
        if rec.record_id is None:
            from dataclasses import replace

            rec = replace(rec, record_id=str(uuid.uuid4()))
        await sink.awrite(rec, conn=conn)
    except Exception:  # noqa: BLE001 — metering must never break the metered call
        _log.error(
            "cost PG write failed run_id=%s workspace=%s; keeping spend in costs_pg_fallback.jsonl",
            rec.run_id,
            rec.workspace_id,
            exc_info=True,
        )
        try:
            await run_blocking(_append_pg_fallback, rec)
        except Exception:  # noqa: BLE001 — the fallback itself must never break the call
            _log.error(
                "costs_pg_fallback.jsonl append failed run_id=%s workspace=%s — spend unrecorded, "
                "reconcile by hand",
                rec.run_id,
                rec.workspace_id,
                exc_info=True,
            )


async def _ameter_fail_closed(rec: CostRecord, *, sink: PgSink, conn: Any = None) -> None:
    """The single-store write."""
    from dataclasses import replace

    from gtm_core.db import workspace_scope

    from .wallet import BillingUnavailableError, mark_debit_failed

    if rec.ts is None:
        rec = _with_ts(rec)
    if rec.record_id is None:
        rec = replace(rec, record_id=str(uuid.uuid4()))

    async def _attempt() -> None:
        if conn is not None:
            await sink.awrite(rec, conn=conn)
        elif rec.workspace_id:
            async with workspace_scope(sink.pool, rec.workspace_id) as scoped:
                await sink.awrite(rec, conn=scoped)
        else:
            await sink.awrite(rec)

    delays = () if conn is not None else HOSTED_RETRY_DELAYS_S
    last: Exception | None = None
    for delay in (0.0, *delays):
        if delay:
            await asyncio.sleep(delay)
        try:
            await _attempt()
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — an opaque driver error is what a retry rides out
            last = exc
    marked = await mark_debit_failed(sink.pool, rec.workspace_id) if rec.workspace_id else False
    _log.error(
        "cost PG write failed after %d attempt(s) run_id=%s workspace=%s; wallet %s — raising "
        "BillingUnavailableError, the spend is NOT refunded and NOT forgotten",
        len(delays) + 1,
        rec.run_id,
        rec.workspace_id,
        "marked debit_failed" if marked else "NOT marked (no workspace, or the mark itself failed)",
        exc_info=last,
    )
    raise BillingUnavailableError(
        "503 Billing Unavailable: this workspace's spend could not be recorded after "
        f"{len(delays) + 1} attempts over ~{sum(delays):.0f}s, so no further metered calls are "
        "accepted until an operator reconciles the ledger. This is not a payment problem and "
        "adding credits will not clear it."
    )


def _with_ts(rec: CostRecord) -> CostRecord:
    from dataclasses import replace

    return replace(rec, ts=_utc_now_iso())
