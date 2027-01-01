"""Tests for PRD-095 ER-R3.1/.2: DB protocols and shared typed fake."""

from __future__ import annotations

import asyncio

from gtm_core.db import workspace_scope
from gtm_core.db_protocols import Connection, Pool, Transactional
from tests._fakes.db import FakeConn, FakePool, FakeTx


def test_fake_pool_satisfies_protocols() -> None:
    """ER-T5: FakePool, FakeConn, FakeTx satisfy runtime protocols and workspace_scope."""
    tx = FakeTx()
    conn = FakeConn()
    pool = FakePool(conn)
    assert isinstance(tx, Transactional)
    assert isinstance(conn, Connection)
    assert isinstance(pool, Pool)

    async def _run() -> None:
        async with workspace_scope(pool, "ws-1") as c:
            assert c is conn

    asyncio.run(_run())
    assert len(conn.transactions) == 1
    assert conn.transactions[0].entered and conn.transactions[0].exited
    assert any("app.current_workspace_id" in q for q, _ in conn.executed)
