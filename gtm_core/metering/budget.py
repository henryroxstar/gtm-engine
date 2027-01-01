"""The pre-call budget guards."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ..offload import run_blocking
from .holds import open_hold_usd_beyond_spend
from .money import USD_QUANT, ZERO_DEC, quantize_credits, quantize_usd, to_decimal, usd_to_credits
from .plan import _effective_plan_cap_usd
from .sinks import PgSink, Sink
from .tables import _PG_TABLES
from .totals import workspace_jsonl_month_total, workspace_spent_this_month_usd
from .wallet import _wallet_debit_failed, wallet_has_credits

__all__ = [
    "check_budget",
    "_wallet_covers_budget_floor",
    "acheck_budget",
    "areserve_budget",
]


def check_budget(
    scope: str | None,
    cap_usd: float,
    *,
    sink: Sink,
    hard_ceiling_usd: float | None = None,
) -> bool:
    """Sync pre-call guard (VPS)."""
    try:
        total = sink.month_total(scope)
    except Exception:  # noqa: BLE001
        return True  # fail-open; per-run SDK cap backstops the unreadable case
    if hard_ceiling_usd is not None and total >= hard_ceiling_usd:
        return False
    return total < cap_usd


async def _wallet_covers_budget_floor(
    pool: Any, workspace_id: str, min_cred_dec: Decimal, *, conn: Any = None
) -> bool:
    if conn is not None:
        wallet_row = await conn.fetchrow(
            "SELECT balance_credits, balance_usd_v2 AS balance_usd FROM workspace_wallets WHERE workspace_id = $1::uuid",
            workspace_id,
        )
    elif pool is not None and hasattr(pool, "acquire"):
        from gtm_core.db import workspace_scope

        async with workspace_scope(pool, workspace_id) as c:
            wallet_row = await c.fetchrow(
                "SELECT balance_credits, balance_usd_v2 AS balance_usd FROM workspace_wallets WHERE workspace_id = $1::uuid",
                workspace_id,
            )
    else:
        wallet_row = None

    if wallet_row is None:
        return False
    b_credits = (
        quantize_credits(wallet_row["balance_credits"])
        if wallet_row["balance_credits"] is not None
        else None
    )
    b_usd = (
        quantize_usd(wallet_row["balance_usd"]) if wallet_row["balance_usd"] is not None else None
    )
    return wallet_has_credits(b_credits, b_usd) and (b_credits or ZERO_DEC) >= min_cred_dec


async def acheck_budget(
    pool: Any,
    workspace_id: str,
    *,
    table: str,
    hard_ceiling_multiplier: float | Decimal | None = Decimal("2"),
    conn: Any = None,
    fail_closed: bool = False,
    min_credits: float | Decimal = ZERO_DEC,
    raise_on_db_error: bool = False,
) -> bool:
    """Async pre-call guard (Backend / MCP)."""
    try:
        if await _wallet_debit_failed(pool, workspace_id, conn=conn):
            return False
    except Exception:  # noqa: BLE001
        if raise_on_db_error:
            raise
        if fail_closed:
            return False
    try:
        result = await PgSink(pool, table).cap_and_spent(workspace_id, conn=conn)
    except Exception:  # noqa: BLE001
        if raise_on_db_error:
            raise
        return not fail_closed  # fail-open (VPS/MCP) vs fail-closed (backend paid)
    if result is not None:
        raw_cap, raw_spent = result
        cap = quantize_usd(raw_cap)
        try:
            spent = await workspace_spent_this_month_usd(
                workspace_id, strict=fail_closed, db_spent=raw_spent, conn=conn, pool=pool
            )
        except Exception:  # noqa: BLE001
            if raise_on_db_error:
                raise
            return False  # strict read of an untrustworthy ledger: deny (only reachable when fail_closed)
        mult_dec = (
            to_decimal(hard_ceiling_multiplier) if hard_ceiling_multiplier is not None else None
        )
        if (
            cap > ZERO_DEC
            and not (mult_dec is not None and mult_dec > ZERO_DEC and spent >= cap * mult_dec)
            and spent < cap
        ):
            return True

    try:
        if await _wallet_covers_budget_floor(
            pool, workspace_id, quantize_credits(min_credits), conn=conn
        ):
            return True
    except Exception:  # noqa: BLE001
        if raise_on_db_error:
            raise
        if fail_closed:
            return False

    return not fail_closed if result is None else False


async def areserve_budget(
    conn: Any,
    workspace_id: str,
    *,
    run_id: str | None,
    estimate: float | Decimal,
    table: str = "cost_records",
    fail_closed: bool = True,
) -> str | None:
    """Atomically reserve budget for a paid run — the exact-under-concurrency gate."""
    if table not in _PG_TABLES:
        raise ValueError(f"unknown cost table {table!r} (expected one of {sorted(_PG_TABLES)})")
    est_dec = quantize_usd(estimate)
    try:
        if await _wallet_debit_failed(None, workspace_id, conn=conn):
            return None
        jsonl_spent = await run_blocking(
            workspace_jsonl_month_total, workspace_id, strict=fail_closed
        )
        sub_row = await conn.fetchrow(
            "SELECT status, current_period_end, entitlement, "
            "monthly_cost_cap_usd_v2 AS monthly_cost_cap_usd, "
            "plan_cost_cap_usd_v2 AS plan_cost_cap_usd "
            "FROM subscriptions WHERE workspace_id = $1 FOR UPDATE",
            workspace_id,
        )
        if sub_row is not None:
            cap = _effective_plan_cap_usd(sub_row)
            spent_usd = await workspace_spent_this_month_usd(
                workspace_id,
                conn=conn,
                strict=fail_closed,
                table=table,
                jsonl_spent=jsonl_spent,
            )
            open_sum = await open_hold_usd_beyond_spend(conn, workspace_id)
            total_needed = (spent_usd + quantize_usd(open_sum or ZERO_DEC) + est_dec).quantize(
                USD_QUANT, rounding=ROUND_HALF_UP
            )
            if total_needed > cap:
                return None  # denied — admitting this reservation would breach the cap
        elif fail_closed:
            return None  # no subscription row → deny on the paid route
        est_credits = usd_to_credits(est_dec)
        return await conn.fetchval(
            "INSERT INTO cost_reservations(workspace_id, run_id, estimated_usd_v2, estimated_credits) "
            "VALUES($1, $2::uuid, $3, $4) RETURNING id::text",
            workspace_id,
            run_id,
            est_dec,
            est_credits,
        )
    except Exception:  # noqa: BLE001
        return None
