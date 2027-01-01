"""Shared typed DB fakes satisfying ``gtm_core.db_protocols`` (PRD-095 ER-R3)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any


class FakeTx:
    """Async transaction context manager recording commit/rollback."""

    def __init__(self) -> None:
        self.entered = False
        self.exited = False
        self.rolled_back = False

    async def __aenter__(self) -> FakeTx:
        self.entered = True
        return self

    async def __aexit__(self, exc_type: Any, _exc: Any, _tb: Any) -> bool:
        self.exited = True
        if exc_type is not None:
            self.rolled_back = True
        return False


class FakeConn:
    """Typed fake asyncpg connection with ``transaction()`` support."""

    def __init__(
        self,
        *,
        fetchrow_result: Any = None,
        fetch_result: list[Any] | None = None,
        fetchval_result: Any = None,
        execute_result: str = "OK",
        fetchrow_fn: Callable[..., Any] | None = None,
        fetch_fn: Callable[..., list[Any]] | None = None,
        fetchval_fn: Callable[..., Any] | None = None,
        execute_fn: Callable[..., str] | None = None,
    ) -> None:
        self.fetchrow_result = fetchrow_result
        self.fetch_result = list(fetch_result or [])
        self.fetchval_result = fetchval_result
        self.execute_result = execute_result
        self._fetchrow_fn = fetchrow_fn
        self._fetch_fn = fetch_fn
        self._fetchval_fn = fetchval_fn
        self._execute_fn = execute_fn
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.transactions: list[FakeTx] = []

    def transaction(self) -> FakeTx:
        tx = FakeTx()
        self.transactions.append(tx)
        return tx

    async def execute(self, query: str, *args: Any) -> str:
        self.executed.append((query, args))
        if self._execute_fn is not None:
            return self._execute_fn(query, *args)
        return self.execute_result

    async def fetch(self, query: str, *args: Any) -> list[Any]:
        self.executed.append((query, args))
        if self._fetch_fn is not None:
            return self._fetch_fn(query, *args)
        return self.fetch_result

    async def fetchrow(self, query: str, *args: Any) -> Any:
        self.executed.append((query, args))
        if self._fetchrow_fn is not None:
            return self._fetchrow_fn(query, *args)
        return self.fetchrow_result

    async def fetchval(self, query: str, *args: Any) -> Any:
        self.executed.append((query, args))
        if self._fetchval_fn is not None:
            return self._fetchval_fn(query, *args)
        return self.fetchval_result


class FakePool:
    """Typed fake asyncpg pool yielding a :class:`FakeConn`."""

    def __init__(self, conn: FakeConn | None = None) -> None:
        self.conn = conn or FakeConn()

    @asynccontextmanager
    async def acquire(self, *, timeout: float | None = None) -> AsyncIterator[FakeConn]:
        _ = timeout
        yield self.conn


def auth_pool(
    *,
    fetchrow_result: Any = None,
    fetch_result: list[Any] | None = None,
    fetchval_result: Any = None,
    execute_result: str = "OK",
) -> FakePool:
    """Return a :class:`FakePool` whose connection satisfies ``SESSION_ROW_SQL`` and ``transaction()``."""

    def _fetchrow(query: str, *_args: Any) -> Any:
        if "sessions_invalid_before" in query:
            return {"password_changed_at": None, "sessions_invalid_before": None}
        return fetchrow_result

    def _fetchval(query: str, *_args: Any) -> Any:
        if "workspace_members" in query:
            return "owner"
        return fetchval_result

    return FakePool(
        FakeConn(
            fetchrow_result=fetchrow_result,
            fetch_result=fetch_result,
            fetchval_result=fetchval_result,
            execute_result=execute_result,
            fetchrow_fn=_fetchrow,
            fetchval_fn=_fetchval,
        )
    )
