from __future__ import annotations

import asyncio
import functools
from unittest.mock import AsyncMock, MagicMock

from agent.enroll_adapter import _prechecks as adapter_prechecks


def sync(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


@sync
async def test_enroll_adapter_prechecks_short_circuits_on_expiry():
    """Ensure adapter prechecks refuses expired drafts before vendor network calls."""
    expired_draft = {
        "sequence_id": "camp_expired_99",
        "expires_on": "2021-06-01",
        "prospect_list": [{"email": "lead@company.example"}],
        "steps": [{"variants": [{"content": "Approved copy"}]}],
    }

    cfg = MagicMock()
    ledgers = MagicMock()
    mock_adapter = MagicMock()
    mock_adapter.PROVIDER = "smartlead"
    mock_adapter.campaign_state = AsyncMock()

    refusal, from_records = await adapter_prechecks(mock_adapter, cfg, ledgers, expired_draft)
    assert refusal == "draft expired on 2021-06-01"
    assert from_records is False
    # Crucially, adapter network calls were never made:
    mock_adapter.campaign_state.assert_not_called()
