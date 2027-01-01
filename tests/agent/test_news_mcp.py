"""The in-repo read-only news MCP (``agent.mcp.news``) that replaced ``server-postgres@0.6.2``.

Registration: operator runs get it with the DSN in env (never argv); hosted runs never get it.
The tool: one ``query(sql)`` that reads only. The live tier proves the three refusals against a
real Postgres (a write, and the ``COMMIT; <write>`` escape the deprecated npm server allowed).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sys
import uuid

import pytest

from agent import mcp_config
from agent.config import Config
from agent.mcp.news import server as news

_DSN = "postgresql://ro@db.example.invalid:5432/news"


def _cfg(**overrides) -> Config:
    return dataclasses.replace(Config.from_env(), **overrides)


def test_operator_run_registers_the_in_repo_server_with_the_dsn_in_env():
    servers = mcp_config.build_mcp_servers(_cfg(news_db_dsn=_DSN), "example2", run_id="run-1")
    assert servers["news"] == {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "agent.mcp.news", "--transport", "stdio"],
        "env": {"NEWS_DB_DSN": _DSN},
    }
    assert _DSN not in " ".join(servers["news"]["args"])  # not visible in the process list


def test_no_dsn_means_no_server():
    servers = mcp_config.build_mcp_servers(_cfg(news_db_dsn=None), "example2", run_id="run-1")
    assert "news" not in servers


def test_hosted_run_never_gets_the_news_server():
    cfg = _cfg(news_db_dsn=_DSN, persist_sessions=False)
    assert "news" not in mcp_config.build_mcp_servers(cfg, "example2", run_id="run-hosted-1")


def test_the_one_tool_keeps_the_npm_servers_name():
    """``mcp__news__query`` is what the content-radar skill calls."""
    tools = asyncio.run(news.mcp.list_tools())
    assert [t.name for t in tools] == ["query"]
    assert list(tools[0].inputSchema["properties"]) == ["sql"]


def test_missing_dsn_is_a_tool_result_not_a_crash(monkeypatch):
    monkeypatch.delenv("NEWS_DB_DSN", raising=False)
    assert asyncio.run(news.query("SELECT 1")) == "[news-error] NEWS_DB_DSN is not set"


def test_connect_failure_names_no_part_of_the_dsn(monkeypatch):
    pytest.importorskip("asyncpg")
    monkeypatch.setenv("NEWS_DB_DSN", "postgresql://ro@127.0.0.1:1/news")
    out = asyncio.run(news.query("SELECT 1"))
    assert out.startswith("[news-error] could not connect")
    assert "127.0.0.1" not in out and "ro@" not in out


# --------------------------------------------------------------------------- live Postgres


@pytest.fixture
def news_table(monkeypatch):
    """A throwaway schema with one fictional row; the server is pointed at the owner DSN so the
    read-only guarantee under test is the server's own, not the database role's."""
    dsn = os.getenv("GTM_TEST_PG_ADMIN_DSN")
    if not dsn:
        pytest.skip("live-DB tier: set GTM_TEST_PG_ADMIN_DSN (owner-role DSN) to run")
    asyncpg = pytest.importorskip("asyncpg")
    schema = f"news_test_{uuid.uuid4().hex[:8]}"

    async def _run(sql: str) -> None:
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(
        _run(
            f"CREATE SCHEMA {schema}; CREATE TABLE {schema}.items (id int, title text);"
            f"INSERT INTO {schema}.items VALUES (1, 'Example Corp ships a widget');"
        )
    )
    monkeypatch.setenv("NEWS_DB_DSN", dsn)
    yield f"{schema}.items"
    asyncio.run(_run(f"DROP SCHEMA {schema} CASCADE"))


async def _count(table: str) -> int:
    rows = json.loads(await news.query(f"SELECT count(*) AS n FROM {table}"))
    return rows[0]["n"]


@pytest.mark.dbtest
def test_live_select_returns_rows_as_json(news_table):
    rows = json.loads(asyncio.run(news.query(f"SELECT id, title FROM {news_table}")))
    assert rows == [{"id": 1, "title": "Example Corp ships a widget"}]


@pytest.mark.dbtest
def test_live_write_is_refused(news_table):
    out = asyncio.run(news.query(f"INSERT INTO {news_table} VALUES (2, 'x')"))
    assert out.startswith("[news-error]") and "read-only" in out
    assert asyncio.run(_count(news_table)) == 1


@pytest.mark.dbtest
def test_live_commit_then_write_escape_is_refused(news_table):
    """The deprecated npm server ran ``COMMIT; DROP …`` as two statements and lost read-only."""
    out = asyncio.run(news.query(f"COMMIT; DELETE FROM {news_table}"))
    assert out.startswith("[news-error]")
    assert asyncio.run(_count(news_table)) == 1
