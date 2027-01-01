from __future__ import annotations

import asyncio
import functools
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from gtm_core.metering import _check_subscription_allowance


def sync(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


@sync
async def test_subscription_allowance_does_not_clamp_wallet_deficit():
    """R3.1 (#488): When open reservations exceed wallet balance (available_wallet < 0),

    the deficit must subtract from remaining subscription credits, not clamp to 0.0.
    """
    mock_conn = AsyncMock()

    # Mock active pro subscription with $2.00 cap (2000 credits)
    mock_conn.fetchrow = AsyncMock(
        return_value={
            "status": "active",
            "current_period_end": datetime(2030, 1, 1, tzinfo=UTC),
            "entitlement": "pro",
            "monthly_cost_cap_usd": 2.0,
        }
    )

    # 0 spend so far this month
    mock_conn.fetchval = AsyncMock(return_value=0.0)

    # Scenario:
    # Wallet balance is 500, but open reservations are 1500 credits.
    # available_wallet = -1000 credits.
    # Remaining subscription allowance = $2.00 * 1000 = 2000 credits.
    # Total available credits should be: -1000 + 2000 = 1000 credits.
    available_wallet = -1000.0

    # Requesting 1500 credits: should be REFUSED (1000 < 1500)
    admitted = await _check_subscription_allowance(
        mock_conn, "test-ws-uuid", available_wallet, estimate=1500.0
    )
    assert admitted is False

    # Requesting 800 credits: should be ADMITTED (1000 >= 800)
    admitted = await _check_subscription_allowance(
        mock_conn, "test-ws-uuid", available_wallet, estimate=800.0
    )
    assert admitted is True
