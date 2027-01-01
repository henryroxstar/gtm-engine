"""The one effective-cap rule, the plan's remaining allowance, and payable headroom."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .holds import open_exposure_credits
from .money import (
    CREDIT_QUANT,
    ZERO_DEC,
    credits_to_usd,
    quantize_credits,
    quantize_usd,
    to_decimal,
    usd_to_credits,
)
from .totals import workspace_spent_this_month_usd

__all__ = [
    "compute_payable_headroom_usd",
    "_effective_plan_cap_usd",
    "_check_subscription_allowance",
    "_plan_left_credits",
]


async def compute_payable_headroom_usd(
    conn: Any,
    workspace_id: str,
    exclude_run_id: str | None = None,
    own_run_spend_credits: Decimal | None = None,
) -> Decimal:
    """What the workspace can still pay, in USD, on an RLS-scoped conn."""
    wallet_row = await conn.fetchrow(
        "SELECT balance_credits FROM workspace_wallets WHERE workspace_id = $1::uuid",
        workspace_id,
    )
    balance = (
        quantize_credits(wallet_row["balance_credits"])
        if wallet_row is not None and wallet_row["balance_credits"] is not None
        else ZERO_DEC
    )
    plan_left = await _plan_left_credits(conn, workspace_id, for_update=False) or ZERO_DEC
    exposure = await open_exposure_credits(
        conn,
        workspace_id,
        exclude_run_id=exclude_run_id,
        own_run_spend_credits=own_run_spend_credits,
    )
    return credits_to_usd(max(ZERO_DEC, balance + plan_left - exposure))


def _effective_plan_cap_usd(sub_row: Any) -> Decimal:
    """The paid plan's monthly allowance in USD (Decimal), or ZERO_DEC when no plan applies."""
    if sub_row is None:
        return ZERO_DEC
    s_status = (
        sub_row["status"] if "status" in sub_row and sub_row["status"] is not None else "active"
    )
    s_end = sub_row["current_period_end"] if "current_period_end" in sub_row else None
    s_ent = sub_row["entitlement"] if "entitlement" in sub_row else None
    try:
        cap_val = (
            sub_row.get("monthly_cost_cap_usd")
            if hasattr(sub_row, "get")
            else (
                sub_row["monthly_cost_cap_usd"] if "monthly_cost_cap_usd" in sub_row else ZERO_DEC
            )
        )
        cap_usd = quantize_usd(cap_val or ZERO_DEC)
        if "plan_cost_cap_usd" in sub_row:
            plan_val = (
                sub_row.get("plan_cost_cap_usd")
                if hasattr(sub_row, "get")
                else sub_row["plan_cost_cap_usd"]
            )
            plan_cap = quantize_usd(plan_val or ZERO_DEC)
        else:
            plan_cap = cap_usd
    except Exception:
        cap_usd = plan_cap = ZERO_DEC

    now = datetime.now(UTC)
    is_active = s_status in ("active", "trialing") and (s_end is None or s_end >= now)
    if not (
        is_active
        and s_ent in ("pro", "pro_plus")
        and plan_cap > ZERO_DEC
        and ZERO_DEC < cap_usd <= plan_cap
    ):
        return ZERO_DEC
    return cap_usd


async def _check_subscription_allowance(
    c: Any,
    workspace_id: str,
    available_wallet: float | Decimal,
    estimate: float | Decimal,
    *,
    raise_on_db_error: bool = False,
) -> bool:
    """Return True if subscription allowance (or combined with wallet) covers estimate in exact Decimal."""
    avail_dec = quantize_credits(available_wallet)
    est_dec = quantize_credits(estimate)
    sub_row = await c.fetchrow(
        """
        SELECT status, current_period_end, entitlement,
               monthly_cost_cap_usd_v2 AS monthly_cost_cap_usd,
               plan_cost_cap_usd_v2       AS plan_cost_cap_usd
          FROM subscriptions
         WHERE workspace_id = $1::uuid
        """,
        workspace_id,
    )
    cap_usd = _effective_plan_cap_usd(sub_row)
    if cap_usd <= ZERO_DEC:
        return False

    try:
        spent_usd = await workspace_spent_this_month_usd(workspace_id, conn=c, strict=True)
    except Exception:  # noqa: BLE001
        if raise_on_db_error:
            raise
        return False
    remaining_sub_usd = max(ZERO_DEC, cap_usd - spent_usd)
    remaining_sub_credits = usd_to_credits(remaining_sub_usd)
    total_available = (avail_dec + remaining_sub_credits).quantize(
        CREDIT_QUANT, rounding=ROUND_HALF_UP
    )
    return total_available > ZERO_DEC and total_available >= est_dec


async def _plan_left_credits(c: Any, ws_id: str, *, for_update: bool = True) -> Decimal | None:
    """What the workspace's paid plan has left this calendar month, in credits."""
    if not hasattr(c, "fetchrow"):
        return None
    lock_clause = " FOR UPDATE" if for_update else ""
    sub_row = await c.fetchrow(
        "SELECT status, current_period_end, entitlement, "
        "monthly_cost_cap_usd_v2 AS monthly_cost_cap_usd, "
        "plan_cost_cap_usd_v2 AS plan_cost_cap_usd "
        f"FROM subscriptions WHERE workspace_id = $1::uuid{lock_clause}",  # noqa: S608 # nosec B608 — static lock_clause
        ws_id,
    )
    cap_usd = _effective_plan_cap_usd(sub_row)
    if cap_usd <= 0.0:
        return None
    allowance_usd = (
        to_decimal(sub_row["plan_cost_cap_usd"])
        if "plan_cost_cap_usd" in sub_row and sub_row["plan_cost_cap_usd"] is not None
        else to_decimal(cap_usd)
    )
    plan_paid = await c.fetchval(
        "SELECT COALESCE(SUM(COALESCE(plan_credits, cost_credits)), 0) FROM unified_metering_log "
        "WHERE workspace_id = $1::uuid "
        "AND date_trunc('month', recorded_at AT TIME ZONE 'UTC') = date_trunc('month', now() AT TIME ZONE 'UTC')",
        ws_id,
    )
    left = usd_to_credits(allowance_usd) - quantize_credits(plan_paid or ZERO_DEC)
    return max(ZERO_DEC, left).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)
