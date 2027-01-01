"""The read-only news MCP server (FastMCP, stdio).

One tool, ``query(sql)``, with the contract of the npm server it replaces: run the SQL inside a
READ ONLY transaction that is always rolled back, and return the rows as a JSON array.

Read-only holds in three layers:

1. The database role behind ``NEWS_DB_DSN`` can only SELECT ``discovery_items`` (the real control).
2. Every query runs in a ``READ ONLY`` transaction, rolled back afterwards.
3. The SQL goes through the extended query protocol (asyncpg ``fetch``), which accepts exactly one
   statement. The deprecated npm server sent the text as a simple query, so ``COMMIT; <write>``
   ended its read-only transaction and ran the write; here a second statement is a refusal.

The DSN is read from the environment, never from argv, so it is not visible in the process list.
Every failure returns a ``[news-error] …`` string rather than raising, so the brain sees a tool
result it can act on (the radar falls back to a web sweep) and the MCP connection never breaks.
"""

from __future__ import annotations

import json
import os

from mcp.server.fastmcp import FastMCP

#: Seconds a single query may run before it is cancelled, so a slow query cannot hang a radar run.
_COMMAND_TIMEOUT_S = 30.0

mcp = FastMCP("news")


async def run_readonly_query(sql: str) -> str:
    """Run one read-only query and return the rows as JSON, or a ``[news-error] …`` string.

    Split out of :func:`query` (PRD-108 ``ES-R3``) so the runtime-state relay's
    ``/v1/sidecar/news-query`` endpoint runs the SAME three-layer read-only discipline instead of a
    second copy of it. That matters more than it looks: the discipline is a security control, and a
    copy of a security control is a control that drifts. The sandbox side never holds
    ``NEWS_DB_DSN`` — it reaches this function through the relay, which admits the call only for a
    workspace on ``GTM_NEWS_WORKSPACE_IDS``, so the DSN stays in the worker's environment.

    Never raises for a bad DSN, an unreachable host, a refused query or a timeout: the caller gets a
    string it can act on. Anything else is a bug and is left to surface.
    """
    dsn = (os.environ.get("NEWS_DB_DSN") or "").strip()
    if not dsn:
        return "[news-error] NEWS_DB_DSN is not set"
    try:
        import asyncpg
    except ModuleNotFoundError:
        return "[news-error] asyncpg is not installed"
    # What a bad DSN, an unreachable host, a refused or failed query, or a timeout raises. Each
    # becomes a tool result so the MCP connection never breaks; anything else is a bug and is left
    # to surface.
    failures = (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError, ValueError)
    try:
        conn = await asyncpg.connect(dsn, command_timeout=_COMMAND_TIMEOUT_S)
    except failures as exc:
        return f"[news-error] could not connect: {type(exc).__name__}"
    try:
        tx = conn.transaction(readonly=True)
        await tx.start()
        try:
            rows = await conn.fetch(sql)
        finally:
            await tx.rollback()
        return json.dumps([dict(r) for r in rows], default=str, indent=2)
    except failures as exc:
        return f"[news-error] {type(exc).__name__}: {exc}"
    finally:
        await conn.close()


@mcp.tool()
async def query(sql: str) -> str:
    """Run a read-only SQL query against the news database and return the rows as JSON."""
    return await run_readonly_query(sql)
