"""Read-only news MCP — a thin stdio MCP server over the news-feed Postgres database.

Replaces the deprecated ``@modelcontextprotocol/server-postgres@0.6.2`` npm server with the same
single tool, ``query(sql)``, so ``mcp__news__query`` and the ``content-radar`` skill are unchanged.
Run it with::

    python -m agent.mcp.news --transport stdio
"""
