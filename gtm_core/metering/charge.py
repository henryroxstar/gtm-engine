"""Charge a run's recorded spend once (charge_run_spend), plan first, clamped at zero."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .money import CREDIT_QUANT, ZERO_DEC, credits_to_usd, quantize_credits
from .settle import _deduct_wallet_credits
from .wallet import DebitFailedError

__all__ = [
    "ChargeResult",
    "charge_run_spend",
]


class ChargeResult(float):
    """What :func:`charge_run_spend` returns."""

    absorbed: float = 0.0
    marked_review: bool = False

    def __new__(
        cls, owed: float, absorbed: float = 0.0, marked_review: bool = False
    ) -> ChargeResult:
        self = super().__new__(cls, owed)
        self.absorbed = absorbed
        self.marked_review = marked_review
        return self


async def charge_run_spend(
    conn: Any,
    workspace_id: str,
    run_id: str,
    spend_credits: float | Decimal,
    *,
    profile_name: str | None = None,
) -> float:
    """Charge a run's recorded spend to its wallet, once."""
    try:
        await conn.execute(
            "INSERT INTO workspace_wallets (workspace_id) VALUES ($1::uuid) "
            "ON CONFLICT (workspace_id) DO NOTHING",
            workspace_id,
        )
        await conn.fetchrow(
            "SELECT 1 FROM workspace_wallets WHERE workspace_id = $1::uuid FOR UPDATE", workspace_id
        )
        charged = await conn.fetchval(
            "SELECT COALESCE(SUM(cost_credits), 0) FROM unified_metering_log "
            "WHERE workspace_id = $1::uuid AND run_id = $2::uuid AND runtime = 'backend'",
            workspace_id,
            run_id,
        )
        owed = max(
            ZERO_DEC, quantize_credits(spend_credits) - quantize_credits(charged or ZERO_DEC)
        ).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)
        if owed <= ZERO_DEC:
            return ChargeResult(0.0)
        _taken, absorbed, marked, plan_paid = await _deduct_wallet_credits(conn, workspace_id, owed)
        await conn.execute(
            """
            INSERT INTO unified_metering_log (
                workspace_id, runtime, tool_name, cost_credits, profile_name, model,
                prompt_tokens, completion_tokens, cost_usd_v2, run_id, recorded_at, plan_credits
            ) VALUES ($1::uuid, 'backend', 'run', $2, $3, NULL, 0, 0, $4, $5::uuid, now(), $6)
            """,
            workspace_id,
            owed,
            profile_name or "",
            credits_to_usd(owed),
            run_id,
            plan_paid,
        )
        return ChargeResult(float(owed), float(absorbed), marked)
    except DebitFailedError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DebitFailedError("run charge failed") from exc
