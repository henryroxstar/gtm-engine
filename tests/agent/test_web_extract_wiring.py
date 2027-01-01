"""PRD-073: the web_extract worker is registered, reachable from a pack run, and refuses loopback.

WHY THIS EXISTS (2026-11-07). The worker, the SSRF guard and the sanitizer all shipped, and
``"web_extract"`` was admitted by both server-name sets, but ``build_mcp_servers`` never added the
server, so no run could call the tool while pack runs had WebFetch denied. The worker also
registered a second tool literally named ``mcp__web_extract__extract_page``, which the SDK would
have namespaced to ``mcp__web_extract__mcp__web_extract__extract_page``.
"""

from __future__ import annotations

import asyncio
import dataclasses
import sys
from pathlib import Path

import pytest

from agent import mcp_config
from agent.config import Config
from agent.permissions import classify_tool

REPO = Path(__file__).resolve().parents[2]


def _cfg(repo_root: Path = REPO) -> Config:
    # A Firecrawl key on the config must NOT reach the worker: it needs no secret (and has no paid path).
    return dataclasses.replace(Config.from_env(repo_root=repo_root), firecrawl_api_key="fc-test")


def test_registered_by_default_with_an_empty_env(monkeypatch):
    monkeypatch.delenv("GTM_WEB_EXTRACT_ENABLED", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    servers = mcp_config.build_mcp_servers(_cfg(), "example2", run_id="run-1")
    assert servers["web_extract"] == {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "agent.mcp.web_extract"],
        "env": {},
    }
    assert "web_extract" in mcp_config.ALL_MCP_SERVER_NAMES


@pytest.mark.parametrize("value", ["0", "false", "OFF", " no "])
def test_kill_switch_off_omits_the_server(monkeypatch, value):
    monkeypatch.setenv("GTM_WEB_EXTRACT_ENABLED", value)
    assert "web_extract" not in mcp_config.build_mcp_servers(_cfg(), "example2")


@pytest.mark.parametrize("value", ["", "1", "true", "on"])
def test_kill_switch_on_or_blank_keeps_the_server(monkeypatch, value):
    monkeypatch.setenv("GTM_WEB_EXTRACT_ENABLED", value)
    assert "web_extract" in mcp_config.build_mcp_servers(_cfg(), "example2")


def test_registered_where_mcp_servers_is_not_shipped(monkeypatch, tmp_path):
    """T6 (PRD-078 TI-R5): The image copies agent/ and not mcp_servers/, and web_extract still registers."""
    monkeypatch.delenv("GTM_WEB_EXTRACT_ENABLED", raising=False)
    (tmp_path / "agent").mkdir()
    assert "web_extract" in mcp_config.build_mcp_servers(_cfg(tmp_path), "example2")


def test_spawned_worker_lists_extract_page_from_empty_cwd(monkeypatch, tmp_path):
    """T6 (PRD-078 TI-R5): From an empty working directory with no mcp_servers/ on disk,
    spawn the command build_mcp_servers registers for web_extract and assert tools/list returns extract_page.
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import get_default_environment, stdio_client

    monkeypatch.delenv("GTM_WEB_EXTRACT_ENABLED", raising=False)
    srv = mcp_config.build_mcp_servers(_cfg(tmp_path), "example2")["web_extract"]
    assert srv["env"] == {}
    params = StdioServerParameters(
        command=srv["command"],
        args=srv["args"],
        env={**get_default_environment(), "PYTHONPATH": str(REPO), **srv["env"]},
        cwd=tmp_path,
    )

    async def _list_tools() -> list[str]:
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                res = await session.list_tools()
                return [t.name for t in res.tools]

    assert asyncio.run(_list_tools()) == ["extract_page"]


def test_research_pack_nodes_include_web_extract(monkeypatch):
    """T6 (PRD-078 TI-R5): Research nodes in packs include web_extract in their server set."""
    from gtm_core.packs.loader import load_pack_graph

    monkeypatch.delenv("GTM_WEB_EXTRACT_ENABLED", raising=False)
    research_graphs = (
        ("marketing", "linkedin-post.toml", "research"),
        ("marketing", "long-form-blog.toml", "research-evidence"),
        ("marketing", "long-form-blog.toml", "research-competitive"),
        ("prospecting", "prospect-outreach.toml", "prospect"),
        ("prospecting", "prospect-outreach.toml", "dossier"),
        ("prospecting", "prospect-research.toml", "prospect"),
        ("prospecting", "prospect-research.toml", "dossier"),
        ("market-intelligence", "market-watch.toml", "scan"),
        ("market-intelligence", "market-watch.toml", "brief"),
        ("knowledge-refresh", "knowledge-refresh.toml", "refresh"),
        ("engagement", "call-prep.toml", "prep"),
    )
    for pack, fname, node_id in research_graphs:
        graph = load_pack_graph(REPO / "packs" / pack / "graphs" / fname)
        node = graph.node(node_id)
        assert node.mcp_servers is not None and "web_extract" in node.mcp_servers, (
            f"{pack}/{fname}:{node_id} missing web_extract"
        )
        built = mcp_config.build_mcp_servers(
            _cfg(), "example2", allowed_mcp_servers=frozenset(node.mcp_servers)
        )
        assert "web_extract" in built


def test_hosted_stdio_commands_resolve_or_are_omitted_when_missing(monkeypatch, tmp_path):
    """T18 (PRD-078 TI-R5): Every stdio command build_mcp_servers registers for a hosted run
    resolves in PATH or is omitted when the external binary is absent.
    """
    import shutil

    cfg = dataclasses.replace(
        _cfg(tmp_path),
        persist_sessions=False,
        news_db_dsn="postgresql://ro@db/news",
        firecrawl_api_key="fc-test",
        anthropic_api_key="sk-ant-test",
    )
    monkeypatch.setattr(
        shutil,
        "which",
        lambda cmd: None if cmd == "firecrawl-mcp" else f"/usr/bin/{cmd}",
    )
    servers = mcp_config.build_mcp_servers(cfg, "example2", run_id="run-hosted-1")
    assert "firecrawl" not in servers
    assert "news" not in servers
    assert "web_extract" in servers
    for name, spec in servers.items():
        if spec.get("type") == "stdio":
            cmd = spec["command"]
            assert Path(cmd).is_file() or shutil.which(cmd) is not None, (
                f"{name}: {cmd!r} does not resolve"
            )


def test_an_allowed_server_subset_still_narrows_it(monkeypatch):
    monkeypatch.delenv("GTM_WEB_EXTRACT_ENABLED", raising=False)
    narrowed = mcp_config.build_mcp_servers(
        _cfg(), "example2", allowed_mcp_servers=frozenset({"judge"})
    )
    assert "web_extract" not in narrowed


def test_the_worker_exposes_exactly_one_tool_named_extract_page():
    from agent.mcp.web_extract import mcp

    names = [tool.name for tool in asyncio.run(mcp.list_tools())]
    assert names == ["extract_page"]


def test_pack_runs_reach_the_tool_and_not_webfetch():
    url = {"url": "https://acme.example/about"}
    assert classify_tool("mcp__web_extract__extract_page", url, pack="outbound") == "allow"
    assert classify_tool("WebFetch", url, pack="outbound") == "deny"


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8080/metrics", "http://[::1]/", "http://localhost/admin"]
)
def test_extract_page_refuses_loopback_without_connecting(monkeypatch, url):
    import socket

    import httpx

    from agent.mcp.web_extract import extract_page
    from gtm_core import ssrf_guard

    def _refuse(request):
        raise AssertionError("the SSRF guard let a loopback URL reach the HTTP client")

    def _NoConnect():  # the client is built before the first hop is validated; a GET must not happen
        return httpx.Client(transport=httpx.MockTransport(_refuse), trust_env=False)

    def _loopback_only(host, port, *args, **kwargs):  # a name resolving to loopback, no DNS
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 80))]

    monkeypatch.setattr(ssrf_guard, "get_http_client", _NoConnect)
    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo", _loopback_only)

    result = extract_page(url)
    assert result.startswith(f"Refused: SSRF prohibited for {url}"), result
