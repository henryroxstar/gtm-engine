"""The wallet predicate, the failed-debit marker, and the billing refusal errors."""

from __future__ import annotations

import logging
from typing import Any

from .. import payment_required
from .money import ZERO_DEC, to_decimal

_log = logging.getLogger("gtm_core.metering")

__all__ = [
    "InsufficientCreditsError",
    "BillingUnavailableError",
    "DebitFailedError",
    "wallet_has_credits",
    "_wallet_debit_failed",
    "mark_debit_failed",
]


class InsufficientCreditsError(ValueError):
    """Raised when workspace has insufficient credits for execution."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or payment_required.text("credits"))


class BillingUnavailableError(ValueError):
    """Refusal."""

    def __init__(
        self,
        message: str = (
            "503 Billing Unavailable: a previous charge for this workspace could not be "
            "recorded and is awaiting reconciliation, so no further metered calls are accepted. "
            "This is not a payment problem, and adding credits will not clear it. "
            "Please contact support."
        ),
    ) -> None:
        super().__init__(message)


class DebitFailedError(RuntimeError):
    """A metered call already ran, but its wallet debit could not be written."""


def wallet_has_credits(balance_credits: Any, balance_usd: Any = None) -> bool:
    """The one "is this wallet positive" predicate — strictly above zero on ``balance_credits``."""
    return balance_credits is not None and to_decimal(balance_credits) > ZERO_DEC


async def _wallet_debit_failed(pool: Any, workspace_id: str, *, conn: Any = None) -> bool:
    """True when the workspace carries an unreconciled failed-debit marker (V044)."""
    sql = "SELECT debit_failed_at FROM workspace_wallets WHERE workspace_id = $1::uuid"
    if conn is not None:
        return await conn.fetchval(sql, workspace_id) is not None
    from gtm_core.db import workspace_scope

    async with workspace_scope(pool, workspace_id) as c:
        return await c.fetchval(sql, workspace_id) is not None


async def mark_debit_failed(pool: Any, workspace_id: str) -> bool:
    """Durably record that a debit for ``workspace_id`` failed, so the NEXT call is refused."""
    from gtm_core.db import workspace_scope

    try:
        async with workspace_scope(pool, workspace_id) as c:
            await c.execute(
                "INSERT INTO workspace_wallets (workspace_id, balance_credits, debit_failed_at) "
                "VALUES ($1::uuid, 0.0000, now()) "
                "ON CONFLICT (workspace_id) DO UPDATE "
                "SET debit_failed_at = COALESCE(workspace_wallets.debit_failed_at, now()), "
                "    updated_at = now()",
                workspace_id,
            )
    except Exception:  # noqa: BLE001
        _log.error(
            "mark_debit_failed: could not record the failed debit for workspace %s; the next "
            "call will NOT be refused by the marker — reconcile this workspace by hand",
            workspace_id,
            exc_info=True,
        )
        return False
    return True
