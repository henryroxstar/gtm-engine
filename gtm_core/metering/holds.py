"""What open holds and uncharged spend already claim of a workspace's money."""

from __future__ import annotations

from decimal import Decimal

from .. import db_protocols
from .money import ZERO_DEC, credits_to_usd, quantize_credits, to_decimal

__all__ = ["lock_wallet", "open_exposure_credits", "open_hold_usd_beyond_spend", "raise_run_hold"]

_HOLD_USD_BEYOND_SPEND = """
SELECT COALESCE(SUM(GREATEST(0, h.held - COALESCE(s.spend, 0))), 0)
  FROM (SELECT run_id, SUM(estimated_usd_v2) AS held
          FROM cost_reservations WHERE workspace_id = $1::uuid AND state = 'open'
         GROUP BY run_id) h
  LEFT JOIN (SELECT run_id, SUM(cost_usd_v2) AS spend
               FROM billable_cost_records WHERE workspace_id = $1::uuid GROUP BY run_id) s
    ON s.run_id = h.run_id::text
"""

_HOLD_CREDITS_UNCHARGED = """
SELECT COALESCE(SUM(GREATEST(0, h.held - COALESCE(c.charged, 0))), 0)
  FROM (SELECT run_id, SUM(estimated_credits) AS held
          FROM cost_reservations WHERE workspace_id = $1::uuid AND state = 'open'
         GROUP BY run_id) h
  LEFT JOIN (SELECT run_id, SUM(cost_credits) AS charged FROM unified_metering_log
              WHERE workspace_id = $1::uuid AND runtime = 'backend' GROUP BY run_id) c
    ON c.run_id = h.run_id
"""

_EXPOSURE = """
WITH held AS (
    SELECT run_id, SUM(estimated_credits) AS held FROM cost_reservations
     WHERE workspace_id = $1::uuid AND state = 'open'
       AND ($4::uuid IS NULL OR run_id IS DISTINCT FROM $4::uuid)
     GROUP BY run_id
), spent AS (
    SELECT run_id, SUM(cost_usd_v2) * credits_per_usd() AS spend
      FROM billable_cost_records WHERE workspace_id = $1::uuid GROUP BY run_id
), charged AS (
    SELECT run_id, SUM(cost_credits) AS charged FROM unified_metering_log
     WHERE workspace_id = $1::uuid AND runtime = 'backend' GROUP BY run_id
), active AS (
    SELECT id FROM runs WHERE workspace_id = $1::uuid AND status IN
        ('pending', 'queued', 'running', 'awaiting_approval', 'blocked_on_resume')
       AND id IS DISTINCT FROM $4::uuid
)
SELECT
    COALESCE((
        SELECT SUM(GREATEST(
            0,
            CASE WHEN a.id IS DISTINCT FROM $2::uuid THEN COALESCE(h.held, 0) END
                - COALESCE(c.charged, 0),
            GREATEST(COALESCE(s.spend, 0), CASE WHEN a.id = $2::uuid THEN $3::numeric END)
                - COALESCE(c.charged, 0)
        ))
          FROM active a
          LEFT JOIN held h ON h.run_id = a.id
          LEFT JOIN spent s ON s.run_id = a.id::text
          LEFT JOIN charged c ON c.run_id = a.id
    ), 0)
  + COALESCE((
        SELECT SUM(h.held) FROM held h
         WHERE ($2::uuid IS NULL OR h.run_id IS DISTINCT FROM $2::uuid)
           AND NOT EXISTS (SELECT 1 FROM active a WHERE a.id = h.run_id)
    ), 0)
"""


async def open_exposure_credits(
    conn: db_protocols.Connection,
    workspace_id: str,
    *,
    exclude_run_id: str | None = None,
    own_run_spend_credits: Decimal | None = None,
    new_hold_run_id: str | None = None,
) -> Decimal:
    """Credits that are promised or spent and not yet taken off the wallet, on an RLS-scoped conn."""
    value = await conn.fetchval(
        _EXPOSURE, workspace_id, exclude_run_id, own_run_spend_credits, new_hold_run_id
    )
    return quantize_credits(value or ZERO_DEC)


async def open_hold_credits_uncharged(conn: db_protocols.Connection, workspace_id: str) -> Decimal:
    """Credits that open holds still claim off the wallet."""
    value = await conn.fetchval(_HOLD_CREDITS_UNCHARGED, workspace_id)
    return quantize_credits(value or ZERO_DEC)


async def open_hold_usd_beyond_spend(conn: db_protocols.Connection, workspace_id: str) -> Decimal:
    """USD that open holds claim past what their runs have already spent (the monthly cap check)."""
    value = await conn.fetchval(_HOLD_USD_BEYOND_SPEND, workspace_id)
    return to_decimal(value or ZERO_DEC)


async def lock_wallet(conn: db_protocols.Connection, workspace_id: str) -> None:
    """Take the wallet row lock for the rest of this transaction, creating the row if absent."""
    await conn.execute(
        "INSERT INTO workspace_wallets (workspace_id, balance_credits) "
        "VALUES ($1::uuid, 0.0000) ON CONFLICT (workspace_id) DO NOTHING",
        workspace_id,
    )
    await conn.fetchval(
        "SELECT 1 FROM workspace_wallets WHERE workspace_id = $1::uuid FOR UPDATE", workspace_id
    )


async def raise_run_hold(
    conn: db_protocols.Connection, workspace_id: str, run_id: str, credits: Decimal
) -> None:
    """Set this run's open hold to ``credits``."""
    amount = quantize_credits(credits)
    await conn.execute(
        "UPDATE cost_reservations SET estimated_credits = $3, estimated_usd_v2 = $4 "
        "WHERE workspace_id = $1::uuid AND run_id = $2::uuid AND state = 'open'",
        workspace_id,
        run_id,
        amount,
        credits_to_usd(amount),
    )
