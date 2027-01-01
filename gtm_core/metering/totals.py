"""Month-to-date spend across cost_records, unified_metering_log and the file ledgers."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from ..offload import run_blocking
from .fallback import workspace_pg_fallback_month_rows
from .money import USD_QUANT, ZERO_DEC, quantize_usd
from .tables import _PG_TABLES

if TYPE_CHECKING:  # type hints only — no runtime import of the duck-typed connection contract
    from gtm_core import db_protocols

__all__ = [
    "workspace_jsonl_month_total",
    "workspace_jsonl_run_total",
    "workspace_spent_this_month_usd",
    "reconcile_pg_fallback_usd",
]

_BRAIN_MONTH_WHERE = (
    "WHERE workspace_id = $1::uuid "
    "AND date_trunc('month', recorded_at AT TIME ZONE 'UTC') = date_trunc('month', now() AT TIME ZONE 'UTC')"
)
_DUAL_STORE_SOURCE_CLAUSE = "AND COALESCE(source, 'brain') = 'brain' "


def _source_clause() -> str:
    from gtm_core.runtime_state import hosted_single_store

    return "" if hosted_single_store() else _DUAL_STORE_SOURCE_CLAUSE


def _brain_month_sql() -> str:
    """Every dollar read is ``*_usd_v2``."""
    return f"SELECT COALESCE(SUM(cost_usd_v2), 0.0) FROM billable_cost_records {_BRAIN_MONTH_WHERE} {_source_clause()}"  # nosec B608 — static WHERE constant, workspace_id bound as $1


def _brain_month_rows_sql() -> str:
    """The same rows with their stable ``record_id`` — the dedup side of the per-record fallback reconcile (F1), read only while the fallback ledger holds spend."""
    return f"SELECT record_id, cost_usd_v2 AS cost_usd FROM billable_cost_records {_BRAIN_MONTH_WHERE} {_source_clause()}"  # nosec B608 — static WHERE constant, workspace_id bound as $1


def reconcile_pg_fallback_usd(pg_rows: Any, fallback_rows: list[dict]) -> tuple[Decimal, Decimal]:
    """Reconcile brain spend across PG ``cost_records`` and ``costs_pg_fallback.jsonl``."""
    pg_ids = {str(r["record_id"]) for r in pg_rows if r["record_id"] is not None}
    pg_sum = sum((quantize_usd(r["cost_usd"]) for r in pg_rows), ZERO_DEC)
    extra = sum(
        (
            quantize_usd(r.get("cost_usd"))
            for r in fallback_rows
            if str(r.get("record_id")) not in pg_ids
        ),
        ZERO_DEC,
    )
    return (pg_sum + extra).quantize(USD_QUANT, rounding=ROUND_HALF_UP), pg_sum


async def _brain_pg_month_rows(conn: Any, pool: Any, workspace_id: str) -> Any:
    """This month's brain rows (``record_id``, ``cost_usd``) from PG — the dedup side of the fallback reconcile, read only while the fallback ledger holds spend."""
    if conn is not None:
        return await conn.fetch(_brain_month_rows_sql(), workspace_id)
    if pool is not None and hasattr(pool, "acquire"):
        from gtm_core.db import workspace_scope

        async with workspace_scope(pool, workspace_id) as c:
            return await c.fetch(_brain_month_rows_sql(), workspace_id)
    from gtm_core.ledgers import LedgerUnreadableError

    raise LedgerUnreadableError(
        "cannot reconcile costs_pg_fallback.jsonl against cost_records without a connection"
    )


def workspace_jsonl_month_total(workspace_id: str, *, strict: bool = False) -> float:
    """Sum every profile's ``costs.jsonl`` under one workspace's content root."""
    from gtm_core.ledgers import LedgerUnreadableError, sum_month_costs
    from gtm_core.paths import workspace_content_root
    from gtm_core.runtime_state import hosted_single_store

    if hosted_single_store():
        return 0.0
    try:
        root = workspace_content_root(workspace_id)
        if not root.is_dir():
            return 0.0
        return sum(sum_month_costs(p, strict=strict) for p in root.glob("*/costs.jsonl"))
    except LedgerUnreadableError:
        if strict:
            raise
        return 0.0
    except Exception as exc:  # noqa: BLE001 — a roll-up failure must not break the cap read
        if strict:
            raise LedgerUnreadableError(f"cannot total the workspace ledgers: {exc}") from exc
        return 0.0


def workspace_jsonl_run_total(workspace_id: str, run_id: str, *, strict: bool = True) -> float:
    """Sum every profile ledger's rows stamped with ``run_id``."""
    from gtm_core.ledgers import LedgerUnreadableError, sum_run_costs
    from gtm_core.paths import workspace_content_root
    from gtm_core.runtime_state import hosted_single_store

    if not isinstance(run_id, str) or not run_id.strip():
        return 0.0
    if hosted_single_store():
        return 0.0
    try:
        root = workspace_content_root(workspace_id)
        if not root.is_dir():
            return 0.0
        return sum(sum_run_costs(p, run_id, strict=strict) for p in root.glob("*/costs.jsonl"))
    except LedgerUnreadableError:
        raise
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise LedgerUnreadableError(f"cannot total the workspace ledgers: {exc}") from exc
        return 0.0


async def _fallback_month_rows(workspace_id: str, *, strict: bool) -> list[dict]:
    """This month's ``costs_pg_fallback.jsonl`` rows — always empty under the single store."""
    from gtm_core.runtime_state import hosted_single_store

    if hosted_single_store():
        return []
    return await run_blocking(workspace_pg_fallback_month_rows, workspace_id, strict=strict)


_RUN_SPEND_SQL = (
    "SELECT COALESCE(SUM(cost_usd_v2), 0.0) AS usd "
    "FROM billable_cost_records WHERE workspace_id = $1::uuid AND run_id = $2::text"
)


async def run_spend_usd(conn: db_protocols.Connection, workspace_id: str, run_id: str) -> Decimal:
    """What one run has cost, in exact ``Decimal`` USD, from ONE indexed read."""
    row = await conn.fetchrow(_RUN_SPEND_SQL, workspace_id, run_id)
    return quantize_usd(row["usd"]) if row else ZERO_DEC


async def workspace_spent_this_month_usd(
    workspace_id: str,
    *,
    conn: Any = None,
    pool: Any = None,
    strict: bool = True,
    table: str | None = None,
    db_spent: float | Decimal | None = None,
    jsonl_spent: float | Decimal | None = None,
) -> Decimal:
    """One definition of a workspace's month-to-date spend across brain (`cost_records`), MCP (`unified_metering_log`), and worker file ledgers (`costs.jsonl`)."""
    file_usd = (
        quantize_usd(jsonl_spent)
        if jsonl_spent is not None
        else quantize_usd(
            await run_blocking(workspace_jsonl_month_total, workspace_id, strict=strict)
        )
    )
    if db_spent is not None:
        db_dec = quantize_usd(db_spent)
        fallback_rows = await _fallback_month_rows(workspace_id, strict=strict)
        if not fallback_rows:
            return (db_dec + file_usd).quantize(USD_QUANT, rounding=ROUND_HALF_UP)
        pg_rows = await _brain_pg_month_rows(conn, pool, workspace_id)
        brain_usd, rec_sum = reconcile_pg_fallback_usd(pg_rows, fallback_rows)
        remainder = max(ZERO_DEC, db_dec - rec_sum)
        return (brain_usd + remainder + file_usd).quantize(USD_QUANT, rounding=ROUND_HALF_UP)
    if conn is None and pool is not None and hasattr(pool, "acquire"):
        from gtm_core.db import workspace_scope

        async with workspace_scope(pool, workspace_id) as c:
            return await workspace_spent_this_month_usd(
                workspace_id, conn=c, strict=strict, table=table, jsonl_spent=file_usd
            )
    if conn is None:
        return file_usd
    if table not in (None, "cost_records", "unified_metering_log"):
        ts_col = _PG_TABLES[table]["ts_col"]
        val = await conn.fetchval(
            f"SELECT COALESCE(SUM(cost_usd_v2), 0) FROM {table} "  # noqa: S608 # nosec B608
            f"WHERE workspace_id = $1 AND date_trunc('month', {ts_col} AT TIME ZONE 'UTC') "
            f"= date_trunc('month', now() AT TIME ZONE 'UTC')",
            workspace_id,
        )
        return (quantize_usd(val or ZERO_DEC) + file_usd).quantize(
            USD_QUANT, rounding=ROUND_HALF_UP
        )
    fallback_rows = await _fallback_month_rows(workspace_id, strict=strict)
    if fallback_rows:
        pg_rows = await conn.fetch(_brain_month_rows_sql(), workspace_id)
        brain_usd, _ = reconcile_pg_fallback_usd(pg_rows, fallback_rows)
    else:
        brain_usd = quantize_usd(await conn.fetchval(_brain_month_sql(), workspace_id) or ZERO_DEC)
    mcp_usd = await conn.fetchval(
        "SELECT COALESCE(SUM(cost_usd_v2), 0.0) FROM unified_metering_log "
        "WHERE workspace_id = $1::uuid "
        "AND date_trunc('month', recorded_at AT TIME ZONE 'UTC') = date_trunc('month', now() AT TIME ZONE 'UTC') "
        # F2: a backend run charge orphaned by retention (runs deleted -> run_id FK SET NULL)
        # must not reclassify as MCP spend — its underlying cost_records rows survive and are
        # already counted above. Only genuine MCP rows and non-backend NULL-run rows add here.
        "AND (runtime = 'mcp' OR (run_id IS NULL AND runtime <> 'backend'))",
        workspace_id,
    )
    return (brain_usd + quantize_usd(mcp_usd or ZERO_DEC) + file_usd).quantize(
        USD_QUANT, rounding=ROUND_HALF_UP
    )
