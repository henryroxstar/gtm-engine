"""Shared async-Postgres helpers used by BOTH network-facing runtimes.

The backend (``backend/``) and the paid MCP developer surface (``mcp_server/``) each
run RLS-subject as the non-owner ``gtm_api`` role (see
``backend/schema/V009__rls_force_and_role.sql``). Two helpers are common to both and
live here so the MCP runtime never has to import the ``backend`` package:

  - :func:`workspace_scope` — acquire a connection and activate RLS for one workspace
    (``SET LOCAL app.current_workspace_id``) inside a transaction.
  - :func:`assert_runtime_role_least_privilege` — boot guard that fails fast if the
    runtime pool connected as a superuser / BYPASSRLS role (a mis-deploy that makes
    RLS inert).

Import-light on purpose (mirrors :mod:`gtm_core.metering`): the pool/connection are
duck-typed (any object exposing ``acquire()`` / ``transaction()`` / ``execute()`` /
``fetchrow()``), so there is no runtime ``asyncpg`` import — the connection and transaction
seams are typed with the structural protocols in :mod:`gtm_core.db_protocols`, and ``asyncpg``
is imported only under TYPE_CHECKING for the pool parameter. ``backend/database.py`` re-exports
both names for back-compat.
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, cast

from gtm_core import db_protocols
from gtm_core.deploy_env import is_hardened

_COMMIT_HOOKS: ContextVar[list[Callable[[], Awaitable[None]]] | None] = ContextVar(
    "gtm_workspace_commit_hooks", default=None
)


async def after_workspace_commit(fn: Callable[[], Awaitable[None]]) -> None:
    """Run ``fn`` strictly after the active ``workspace_scope`` commits (or immediately if none).

    Used for destructive external side effects such as deleting a superseded R2 object so a rolled-back
    Postgres transaction never orphans or destroys live bytes.
    """
    hooks = _COMMIT_HOOKS.get()
    if hooks is not None:
        hooks.append(fn)
    else:
        await fn()


def pool_size(name: str, default: int) -> int:
    """``os.environ[name]`` as an asyncpg pool size; ``default`` when unset or blank.

    Anything but a positive integer is a boot error that names the variable, instead of the
    driver's message once the first connection is attempted. Shared so the two runtimes
    (``BACKEND_POOL_*`` in ``backend/database.py``, ``MCP_POOL_*`` in ``mcp_server/server.py``)
    parse the knob alike.
    """
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    if not raw.isdigit() or int(raw) < 1:
        raise RuntimeError(f"{name}={raw!r} must be a positive integer")
    return int(raw)


@asynccontextmanager
async def workspace_scope(
    pool: db_protocols.Pool,
    workspace_id: str,
) -> AsyncGenerator[Any]:
    """Acquire a connection and activate RLS for one workspace.

    Sets SET LOCAL app.current_workspace_id inside a transaction so RLS
    policies in V004 automatically scope every query to this workspace.
    The SET LOCAL resets automatically when the transaction ends — there is
    no risk of one workspace's ID leaking into another request's connection.

    Raises ValueError if workspace_id is empty or obviously unsafe, or
    RuntimeError if ``conn.transaction()`` is not an async context manager.
    """
    if not workspace_id or "/" in workspace_id or "\x00" in workspace_id:
        raise ValueError(f"unsafe workspace_id: {workspace_id!r}")

    async with pool.acquire() as conn:
        tx_fn = getattr(conn, "transaction", None)
        tx = tx_fn() if callable(tx_fn) else None
        if not hasattr(tx, "__aenter__"):
            from .errors import UpstreamFailed

            raise UpstreamFailed(
                message="workspace_scope requires conn.transaction() to return an async context manager"
            )
        hooks: list[Callable[[], Awaitable[None]]] = []
        token = _COMMIT_HOOKS.set(hooks)
        committed = False
        try:
            async with cast(db_protocols.Transactional, tx):
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    workspace_id,
                )
                yield conn
            committed = True
        finally:
            _COMMIT_HOOKS.reset(token)
        if committed:
            for hook in hooks:
                await hook()


async def assert_runtime_role_least_privilege(pool: Any) -> None:
    """Fail fast if the runtime pool connected as a superuser / BYPASSRLS / object-owner role.

    FORCE RLS (V009) only constrains a role that is neither a superuser, a table
    owner, nor ``BYPASSRLS``. This guard turns a mis-deploy (``DATABASE_URL``
    still pointed at the ``gtm_app`` owner, or ``gtm_api`` owning tables or
    functions in ``public``) from a silent cross-tenant data leak into a loud
    boot failure. Hard error in hardened environments; warning locally so
    single-role dev still boots.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT current_user AS role,"
            "  (SELECT rolsuper     FROM pg_roles WHERE rolname = current_user) AS super,"
            "  (SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user) AS bypassrls,"
            "  (SELECT count(*)::int FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            "     WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
            "       AND pg_get_userbyid(c.relowner) = current_user) AS owned_tables,"
            "  (SELECT count(*)::int FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            "     WHERE n.nspname = 'public'"
            "       AND pg_get_userbyid(p.proowner) = current_user) AS owned_funcs"
        )
    if not row:
        return
    owned_tables = int(row.get("owned_tables") or 0) if hasattr(row, "get") else 0
    owned_funcs = int(row.get("owned_funcs") or 0) if hasattr(row, "get") else 0
    if row["super"] or row["bypassrls"] or owned_tables > 0 or owned_funcs > 0:
        msg = (
            f"Runtime DB role {row['role']!r} is superuser={row['super']} "
            f"bypassrls={row['bypassrls']} and owns {owned_tables} table(s), "
            f"{owned_funcs} function(s) in public — RLS is INERT. Point DATABASE_URL at the "
            f"non-owner gtm_api role (see backend/schema/V009__rls_force_and_role.sql)."
        )
        # Hardened, not just production: on staging a superuser/BYPASSRLS runtime role means
        # RLS is INERT and one tenant can read another's rows. Degrading that to a warning on
        # the only deployed stack was the fail-open this resolver exists to close.
        if is_hardened():
            raise RuntimeError(msg)
        import warnings

        warnings.warn(msg, stacklevel=2)
