"""gtm_core.db_protocols — structural DB protocols for typed seams (PRD-095 ER-R3).

Allows ``gtm_core``, ``backend``, ``mcp_server``, and test fakes to share one typed contract
without importing ``asyncpg`` at runtime or branching on ``unittest.mock``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Transactional(Protocol):
    """Async transaction context returned by ``conn.transaction()``."""

    async def __aenter__(self) -> Any: ...
    # Positional-only: the interpreter always calls ``__aexit__`` positionally, and naming these
    # parameters would force every implementation (asyncpg's included) to use the same three names.
    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any, /) -> Any: ...


@runtime_checkable
class Connection(Protocol):
    """Minimal async DB connection surface used across ``gtm_core`` and ``backend``."""

    def transaction(self) -> Transactional: ...
    async def execute(self, query: str, *args: Any) -> str: ...
    async def fetch(self, query: str, *args: Any) -> Sequence[Any]: ...
    async def fetchrow(self, query: str, *args: Any) -> Any: ...
    async def fetchval(self, query: str, *args: Any) -> Any: ...


@runtime_checkable
class AcquireContext(Protocol):
    """Async context manager returned by ``pool.acquire()``."""

    async def __aenter__(self) -> Any: ...
    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any: ...


@runtime_checkable
class Pool(Protocol):
    """Minimal async DB pool surface supporting ``async with pool.acquire() as conn``.

    ``acquire`` returns ``Any`` rather than ``AcquireContext`` on purpose: the concrete
    acquire-context type differs between asyncpg (``PoolAcquireContext``) and the test
    fakes, and only its ``async with`` shape is relied on here (PI-R4.3).
    """

    def acquire(self) -> Any: ...
