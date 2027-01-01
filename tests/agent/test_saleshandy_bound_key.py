"""Saleshandy's read tools use the key a Python caller bound for the call, and never the process env when one
was bound: the backend's own environment may hold the operator's key, and a tenant's poll must not read it."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from agent.mcp.saleshandy import server as sh
from agent.sequencer_tools import read_tools

ENV_KEY = "operator-env-key-0001"  # gitleaks:allow - fictional fixture


@pytest.fixture
def seen(monkeypatch):
    """Capture the key header of every request Saleshandy's client would send."""
    keys: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("x-api-key"))
        return httpx.Response(200, json={"payload": {"items": [], "meta": {}}})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        sh.httpx,
        "AsyncClient",
        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}),
    )
    monkeypatch.setenv("SALESHANDY_API_KEY", ENV_KEY)
    return keys


def _cfg(key):
    return SimpleNamespace(saleshandy_api_key=key, profiles_root=None)


def test_the_bound_workspace_key_is_used_not_the_env_key(seen, monkeypatch):
    monkeypatch.setattr("agent.sequencer_tools.active_sequencer", lambda cfg, profile: "saleshandy")
    tools = read_tools(_cfg("tenant-key-0002"), "acme")
    asyncio.run(tools.get_inbox_threads(page=1, page_size=10))
    assert seen == ["tenant-key-0002"]


def test_a_workspace_with_no_key_is_not_configured_and_sends_nothing(seen, monkeypatch):
    monkeypatch.setattr("agent.sequencer_tools.active_sequencer", lambda cfg, profile: "saleshandy")
    tools = read_tools(_cfg(None), "acme")
    out = asyncio.run(tools.get_inbox_threads(page=1, page_size=10))
    assert out == tools.not_configured == sh.NOT_CONFIGURED
    assert seen == []  # the operator's env key was NOT used


def test_unbound_calls_keep_using_the_env_key_as_the_mcp_server_does(seen):
    asyncio.run(sh.get_inbox_threads(page=1, page_size=10))
    assert seen == [ENV_KEY]


def test_the_binding_is_undone_after_each_call(seen, monkeypatch):
    monkeypatch.setattr("agent.sequencer_tools.active_sequencer", lambda cfg, profile: "saleshandy")
    asyncio.run(read_tools(_cfg("tenant-key-0002"), "acme").get_inbox_threads(page=1, page_size=10))
    asyncio.run(sh.get_inbox_threads(page=1, page_size=10))
    assert seen == ["tenant-key-0002", ENV_KEY]
