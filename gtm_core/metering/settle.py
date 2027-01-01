"""Settle a reservation."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .money import CREDIT_QUANT, ZERO_DEC, credits_to_usd, quantize_credits, quantize_usd
from .plan import _plan_left_credits
from .wallet import DebitFailedError

_log = logging.getLogger("gtm_core.metering")

__all__ = [
    "_settled_or_raise",
    "_deduct_wallet_credits",
    "_mark_review_if_reversed",
    "_SettleParams",
    "_settle_debit_and_log",
    "_settle_handle_non_open",
    "_settle_do",
    "settle_credits",
]


class SettleWorkspaceMissing(ValueError):
    """PI-R1.1."""


async def _settled_or_raise(settle: Any) -> bool:
    """Run ``settle()``."""
    try:
        settled = await settle()
    except DebitFailedError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DebitFailedError("wallet debit failed before or after the settle") from exc
    if not settled:
        raise DebitFailedError("wallet debit not attempted: no connection or workspace to debit")
    return True


async def _deduct_wallet_credits(
    c: Any, ws_id: str, actual: float | Decimal
) -> tuple[Decimal, Decimal, bool, Decimal]:
    """Deduct settled credits from workspace_wallets."""
    actual_dec = quantize_credits(actual)
    if hasattr(c, "fetchrow"):
        await c.execute(
            "INSERT INTO workspace_wallets (workspace_id, balance_credits) "
            "VALUES ($1::uuid, 0.0000) ON CONFLICT (workspace_id) DO NOTHING",
            ws_id,
        )
        wallet_row = await c.fetchrow(
            "SELECT balance_credits, balance_usd_v2 AS balance_usd "
            "FROM workspace_wallets WHERE workspace_id = $1::uuid FOR UPDATE",
            ws_id,
        )
    else:
        wallet_row = None
    current_credits = (
        quantize_credits(wallet_row["balance_credits"])
        if wallet_row and wallet_row["balance_credits"] is not None
        else ZERO_DEC
    )
    plan_left = await _plan_left_credits(c, ws_id)
    wallet_share = (
        actual_dec
        if plan_left is None
        else max(ZERO_DEC, actual_dec - plan_left).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)
    )
    wallet_deduct = min(max(ZERO_DEC, current_credits), wallet_share).quantize(
        CREDIT_QUANT, rounding=ROUND_HALF_UP
    )
    if wallet_deduct > ZERO_DEC:
        try:
            raw_usd = wallet_row["balance_usd"] if wallet_row is not None else None
            usd = quantize_usd(raw_usd) if raw_usd is not None else None
        except (KeyError, TypeError, ValueError):
            usd = None
        if usd is not None and (usd - credits_to_usd(wallet_deduct)) <= Decimal("-0.000010"):
            _log.error(
                "wallet_balance_drift workspace=%s balance_credits=%s balance_usd=%s debit_credits=%s: the "
                "dollar column holds less than the credits being taken; balance_usd stops at zero. Reconcile "
                "the two columns by hand",
                ws_id,
                current_credits,
                usd,
                wallet_deduct,
            )
        await c.execute(
            """
            UPDATE workspace_wallets
               SET balance_credits = balance_credits - $1,
                   updated_at = now()
             WHERE workspace_id = $2::uuid
            """,
            wallet_deduct,
            ws_id,
        )
    absorbed = max(ZERO_DEC, wallet_share - wallet_deduct).quantize(
        CREDIT_QUANT, rounding=ROUND_HALF_UP
    )
    marked = absorbed > ZERO_DEC and await _mark_review_if_reversed(c, ws_id)
    plan_paid = (actual_dec - wallet_share).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)
    return wallet_deduct, absorbed, marked, plan_paid


async def _mark_review_if_reversed(c: Any, ws_id: str) -> bool:
    """Mark the wallet for review (``reversal_review_at``, first time kept) when it has any reversal."""
    if not hasattr(c, "fetchval"):
        return False
    return (
        await c.fetchval(
            "UPDATE workspace_wallets SET reversal_review_at = COALESCE(reversal_review_at, now()) "
            "WHERE workspace_id = $1::uuid "
            "AND EXISTS (SELECT 1 FROM wallet_reversals WHERE workspace_id = $1::uuid) "
            "RETURNING 1",
            ws_id,
        )
        is not None
    )


@dataclass(frozen=True)
class _SettleParams:
    """Immutable inputs :func:`settle_credits` hands its module-level settle helpers."""

    reservation_id: str
    run_id: str | None
    workspace_id: str | None
    raise_on_error: bool
    actual_dec: Decimal
    calculated_cost_usd: Decimal
    runtime: str
    tool_name: str
    profile_name: str | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    api_key_id: str | None
    agent_id: str | None
    duration_ms: int | None = None


async def _settle_debit_and_log(
    c: Any, p: _SettleParams, ws_id: str, r_id: str | None, shortfall: dict[str, Any]
) -> None:
    """Deduct wallet credits and insert the immutable audit row."""
    _taken, absorbed, marked, plan_paid = await _deduct_wallet_credits(c, ws_id, p.actual_dec)
    shortfall.update(ws=ws_id, run=r_id, credits=absorbed, marked=marked)
    await c.execute(
        """
        INSERT INTO unified_metering_log (
            workspace_id, runtime, tool_name, cost_credits,
            profile_name, model, prompt_tokens, completion_tokens,
            cost_usd_v2, run_id, api_key_id, recorded_at,
            plan_credits, agent_id, reservation_id, duration_ms
        ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9,
                  $10::uuid, $11::uuid, now(), $12, $13::uuid, $14::uuid, $15)
        """,
        ws_id,
        p.runtime,
        p.tool_name,
        p.actual_dec,
        p.profile_name or "",
        p.model,
        p.prompt_tokens,
        p.completion_tokens,
        p.calculated_cost_usd,
        r_id,
        p.api_key_id,
        plan_paid,
        p.agent_id,
        p.reservation_id or None,
        p.duration_ms,
    )


async def _settle_handle_non_open(c: Any, p: _SettleParams, shortfall: dict[str, Any]) -> bool:
    """PRD-101 PI-R1.1."""
    state_row = await c.fetchrow(
        "SELECT state, workspace_id, run_id FROM cost_reservations WHERE id = $1::uuid",
        p.reservation_id,
    )
    if state_row is None:
        if p.raise_on_error:
            raise DebitFailedError("reservation not found")
        return False
    state = state_row["state"]
    if state == "settled":
        return True  # idempotent no-op
    if state == "released":
        import asyncpg

        ws = str(state_row["workspace_id"])
        r = str(state_row["run_id"]) if state_row["run_id"] else p.run_id
        try:
            async with c.transaction():
                await _settle_debit_and_log(c, p, ws, r, shortfall)
        except asyncpg.UniqueViolationError as exc:
            if getattr(exc, "constraint_name", None) != "idx_unified_metering_log_ws_res":
                raise
            shortfall.clear()
            shortfall["credits"] = ZERO_DEC
            return True
        return True
    if p.raise_on_error:
        raise DebitFailedError(f"reservation in unexpected state: {state}")
    return False


async def _settle_do(c: Any, p: _SettleParams, shortfall: dict[str, Any]) -> bool:
    ws_id = p.workspace_id
    r_id = p.run_id
    try:
        if p.reservation_id:
            res_row = await c.fetchrow(
                "SELECT workspace_id, run_id, estimated_credits, state FROM cost_reservations "
                "WHERE id = $1::uuid AND state = 'open' FOR UPDATE",
                p.reservation_id,
            )
            if res_row is not None:
                ws_id = str(res_row["workspace_id"])
                if res_row["run_id"]:
                    r_id = str(res_row["run_id"])
                await c.execute(
                    "UPDATE cost_reservations SET state = 'settled', closed_at = now() WHERE id = $1::uuid",
                    p.reservation_id,
                )
            else:
                return await _settle_handle_non_open(c, p, shortfall)

        if ws_id:
            await _settle_debit_and_log(c, p, ws_id, r_id, shortfall)
        return True
    except DebitFailedError:
        raise
    except Exception as exc:
        if p.raise_on_error:
            raise DebitFailedError("wallet debit failed") from exc
        return False


async def settle_credits(
    target: Any,
    arg2: Any = None,
    actual_cost_credits: float | Decimal | None = None,
    *,
    conn: Any = None,
    pool: Any = None,
    workspace_id: str | None = None,
    runtime: str = "backend",
    tool_name: str = "inference",
    profile_name: str | None = None,
    model: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float | Decimal | None = None,
    api_key_id: str | None = None,
    run_id: str | None = None,
    agent_id: str | None = None,
    duration_ms: int | None = None,
    raise_on_error: bool = False,
) -> bool:
    """Settle an atomic cost reservation, deduct credits from workspace_wallets, and append an immutable audit record to unified_metering_log."""
    effective_conn = conn
    if isinstance(target, str):
        reservation_id = target
        raw_actual = arg2 if arg2 is not None else (actual_cost_credits or ZERO_DEC)
    else:
        effective_conn = target
        reservation_id = str(arg2) if arg2 is not None else ""
        raw_actual = actual_cost_credits if actual_cost_credits is not None else ZERO_DEC

    if effective_conn is None and pool is not None and not workspace_id:
        raise SettleWorkspaceMissing(
            "settle_credits requires workspace_id when no scoped conn is given"
        )

    actual_dec = max(ZERO_DEC, quantize_credits(raw_actual))
    calculated_cost_usd = (
        quantize_usd(cost_usd) if cost_usd is not None else credits_to_usd(actual_dec)
    )

    shortfall: dict[str, Any] = {"credits": ZERO_DEC}
    params = _SettleParams(
        reservation_id=reservation_id,
        run_id=run_id,
        workspace_id=workspace_id,
        raise_on_error=raise_on_error,
        actual_dec=actual_dec,
        calculated_cost_usd=calculated_cost_usd,
        runtime=runtime,
        tool_name=tool_name,
        profile_name=profile_name,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        api_key_id=api_key_id,
        agent_id=agent_id,
        duration_ms=duration_ms,
    )

    async def _settle() -> bool:
        if effective_conn is not None:
            return await _settle_do(effective_conn, params, shortfall)
        if pool is not None and workspace_id:
            from gtm_core.db import workspace_scope

            async with workspace_scope(pool, workspace_id) as c:
                return await _settle_do(c, params, shortfall)
        return False

    settled = await (_settled_or_raise(_settle) if raise_on_error else _settle())
    if settled and effective_conn is None and shortfall["credits"] > ZERO_DEC:
        from gtm_core.absorbed_log import log_absorbed

        log_absorbed(
            shortfall["ws"],
            shortfall["run"],
            float(shortfall["credits"]),
            marked_review=shortfall.get("marked", False),
        )
    return settled
