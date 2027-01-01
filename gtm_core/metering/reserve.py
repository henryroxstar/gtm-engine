"""Credit-based atomic reservations (reserve_credits) under a wallet row lock."""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .. import payment_required
from .holds import open_exposure_credits, open_hold_usd_beyond_spend
from .money import CREDIT_QUANT, ZERO_DEC, credits_to_usd, quantize_credits, usd_to_credits
from .plan import _check_subscription_allowance
from .wallet import BillingUnavailableError, InsufficientCreditsError

_log = logging.getLogger("gtm_core.metering")

__all__ = [
    "_handle_reserve_failure",
    "_do_reserve_on_conn",
    "reserve_credits",
]


def _handle_reserve_failure(
    workspace_id: str, *, fail_closed: bool, raise_on_error: bool, msg: str
) -> None:
    _log.error(msg, workspace_id, exc_info=True)
    if fail_closed and raise_on_error:
        raise BillingUnavailableError(
            "service_unavailable: Metering database temporarily unavailable; "
            "your credits were not charged. [retryable=true]\n"
            "Next step: Retry the tool call in a few seconds."
        ) from None


async def _do_reserve_on_conn(
    c: Any,
    workspace_id: str,
    estimate_dec: Decimal,
    *,
    run_id: str | None,
    fail_closed: bool,
    raise_on_error: bool,
) -> str | None:
    try:
        await c.execute(
            "INSERT INTO workspace_wallets (workspace_id, balance_credits) "
            "VALUES ($1::uuid, 0.0000) ON CONFLICT (workspace_id) DO NOTHING",
            workspace_id,
        )
        wallet_row = await c.fetchrow(
            "SELECT balance_credits, balance_usd_v2 AS balance_usd, debit_failed_at FROM workspace_wallets "
            "WHERE workspace_id = $1::uuid FOR UPDATE",
            workspace_id,
        )
        if wallet_row is not None and wallet_row.get("debit_failed_at") is not None:
            if raise_on_error:
                raise BillingUnavailableError()
            return None
        balance_credits = (
            quantize_credits(wallet_row["balance_credits"])
            if wallet_row and wallet_row["balance_credits"] is not None
            else ZERO_DEC
        )

        exposure = await open_exposure_credits(c, workspace_id, new_hold_run_id=run_id)
        available = (balance_credits - exposure).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)

        admitted = available > ZERO_DEC and available >= estimate_dec
        if not admitted:
            claimed = usd_to_credits(await open_hold_usd_beyond_spend(c, workspace_id))
            admitted = await _check_subscription_allowance(
                c,
                workspace_id,
                balance_credits - claimed,
                estimate_dec,
                raise_on_db_error=(fail_closed and raise_on_error),
            )
        if not admitted:
            if raise_on_error:
                raise InsufficientCreditsError(
                    payment_required.text(
                        "credits",
                        detail=f"Available: {max(ZERO_DEC, available):.4f}, Required: {estimate_dec:.4f}",
                    )
                )
            return None

        res_id = await c.fetchval(
            "INSERT INTO cost_reservations(workspace_id, run_id, estimated_credits, estimated_usd_v2, state) "
            "VALUES($1::uuid, $2::uuid, $3, $4, 'open') RETURNING id::text",
            workspace_id,
            run_id,
            estimate_dec,
            credits_to_usd(estimate_dec),
        )
        return str(res_id)
    except (InsufficientCreditsError, BillingUnavailableError):
        raise
    except Exception:
        _handle_reserve_failure(
            workspace_id,
            fail_closed=fail_closed,
            raise_on_error=raise_on_error,
            msg="reserve_credits failed for workspace %s",
        )
        return None


async def reserve_credits(
    target: Any,
    arg2: Any = None,
    estimated_credits: float | Decimal | None = None,
    *,
    conn: Any = None,
    pool: Any = None,
    run_id: str | None = None,
    fail_closed: bool = True,
    raise_on_error: bool = False,
) -> str | None:
    """Atomically reserve credits for a metered execution."""
    effective_conn = conn
    if isinstance(target, str):
        workspace_id = target
        raw_est = arg2 if arg2 is not None else (estimated_credits or ZERO_DEC)
    else:
        effective_conn = target
        workspace_id = str(arg2)
        raw_est = estimated_credits if estimated_credits is not None else ZERO_DEC

    estimate_dec = quantize_credits(raw_est)
    if estimate_dec < ZERO_DEC:
        raise ValueError(f"estimated_credits must be >= 0, got {raw_est}")

    if effective_conn is not None:
        return await _do_reserve_on_conn(
            effective_conn,
            workspace_id,
            estimate_dec,
            run_id=run_id,
            fail_closed=fail_closed,
            raise_on_error=raise_on_error,
        )
    if pool is not None:
        from gtm_core.db import workspace_scope

        try:
            async with workspace_scope(pool, workspace_id) as c:
                return await _do_reserve_on_conn(
                    c,
                    workspace_id,
                    estimate_dec,
                    run_id=run_id,
                    fail_closed=fail_closed,
                    raise_on_error=raise_on_error,
                )
        except (InsufficientCreditsError, BillingUnavailableError):
            raise
        except Exception:
            _handle_reserve_failure(
                workspace_id,
                fail_closed=fail_closed,
                raise_on_error=raise_on_error,
                msg="reserve_credits pool acquire failed for workspace %s",
            )
            return None
    raise ValueError("Either conn or pool must be provided to reserve_credits")
