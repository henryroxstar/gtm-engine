"""A refusal for a running erasure is one a later delivery clears (PRD-116 ER-R2), so no inbound
path treats it as final: the event, signal or held reply is kept for a retry."""

from __future__ import annotations

import asyncio

import pytest

try:
    from backend.callers.ports import Refusal
    from backend.services import erasure_block, inbound_runs, reply_ceiling, signal_enqueue
except ImportError:  # withheld from the OSS export, so these tests go with it
    pytest.skip("backend is not in this tree", allow_module_level=True)

pytestmark = pytest.mark.unit

_PATHS = [inbound_runs._is_transient, signal_enqueue._transient, reply_ceiling._busy]


@pytest.mark.parametrize("retries", _PATHS, ids=["webhook", "signal", "held-reply"])
def test_an_erasure_refusal_is_retried(retries):
    assert retries(Refusal(409, "erasure_in_progress", "busy"))


@pytest.mark.parametrize("retries", _PATHS, ids=["webhook", "signal", "held-reply"])
def test_another_conflict_stays_final(retries):
    assert not retries(Refusal(409, "profile_busy", "busy"))


class _Held:
    """A connection whose shared-lock attempt fails: an erasure is running."""

    async def fetchval(self, sql, *args):
        return False


def test_only_an_exempt_hydration_goes_ahead_during_an_erasure():
    def check() -> None:
        asyncio.run(erasure_block.refuse_if_erasing(_Held(), "ws"))

    with erasure_block.exempt(True):
        check()
    with pytest.raises(Refusal), erasure_block.exempt(False):
        check()
    with pytest.raises(Refusal):  # the exemption ends with its block
        check()
