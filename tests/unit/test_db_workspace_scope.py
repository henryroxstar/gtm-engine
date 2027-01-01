"""Tests for PRD-095 ER-R3.4: workspace_scope requires conn.transaction()."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from gtm_core.db import workspace_scope
from gtm_core.errors import UpstreamFailed


class _NoTxConn:
    async def execute(self, _query: str, *_args: object) -> str:
        return "OK"


class _NoTxPool:
    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[_NoTxConn]:
        yield _NoTxConn()


def test_workspace_scope_requires_transaction() -> None:
    """ER-T7: workspace_scope raises UpstreamFailed if conn lacks transaction()."""

    async def _run() -> None:
        async with workspace_scope(_NoTxPool(), "ws-1"):  # type: ignore[arg-type]
            pass

    with pytest.raises(UpstreamFailed, match="transaction"):
        asyncio.run(_run())
