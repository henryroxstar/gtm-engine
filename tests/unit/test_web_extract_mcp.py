"""Unit tests for web_extract FastMCP server (PRD-073)."""

from __future__ import annotations

import pytest

from agent.mcp.web_extract import extract_page


def test_extract_page_success(monkeypatch):
    html = "<html><body><h1>Acme AI</h1><p>Autonomous pipelines for sales.</p></body></html>"

    def mock_fetch(url, **kwargs):
        return 200, html.encode("utf-8"), {"content-type": "text/html"}

    monkeypatch.setattr("agent.mcp.web_extract.fetch_with_redirect_guard", mock_fetch)

    res = extract_page("https://acme.example/about")
    assert "<untrusted_web_data" in res
    assert "Acme AI" in res
    assert "Autonomous pipelines for sales." in res


def test_extract_page_ssrf_prohibited(monkeypatch):
    from gtm_core.ssrf_guard import SSRFProhibitedError

    def mock_fetch(url, **kwargs):
        raise SSRFProhibitedError("Prohibited IP 169.254.169.254 resolved")

    monkeypatch.setattr("agent.mcp.web_extract.fetch_with_redirect_guard", mock_fetch)

    res = extract_page("http://169.254.169.254/latest/meta-data")
    assert "SSRF prohibited" in res
    assert "169.254.169.254" in res


@pytest.mark.parametrize("status", [403, 429, 503])
def test_bot_wall_is_refused_and_never_escalates_to_a_paid_service(monkeypatch, status):
    """§R2: a key in env must not turn a bot wall into an unmetered paid call (removed 2026-11-07)."""
    import agent.mcp.web_extract as worker

    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key-1234")

    def mock_fetch(url, **kwargs):
        return status, b"Cloudflare challenge required", {"content-type": "text/html"}

    monkeypatch.setattr("agent.mcp.web_extract.fetch_with_redirect_guard", mock_fetch)

    res = extract_page("https://protected.example/blog")
    assert res.startswith(f"Blocked: HTTP {status}")
    assert "Firecrawl MCP" in res
    assert "<untrusted_web_data" not in res
    assert not hasattr(worker, "_scrape_firecrawl")


def test_the_worker_imports_no_http_client():
    """Its only egress is gtm_core.ssrf_guard; a raw client here would be an unguarded path."""
    import ast
    from pathlib import Path

    import agent.mcp.web_extract as worker

    tree = ast.parse(Path(worker.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"httpx", "requests", "aiohttp", "urllib.request"}


def test_extract_page_client_error_does_not_escalate(monkeypatch):
    def mock_fetch(url, **kwargs):
        return 404, b"Not Found", {"content-type": "text/html"}

    monkeypatch.setattr("agent.mcp.web_extract.fetch_with_redirect_guard", mock_fetch)

    res = extract_page("https://example.com/missing-page")
    assert "HTTP 404 client error" in res
    assert "will not escalate" in res


def test_extract_page_refuses_an_oversized_body(monkeypatch):
    from gtm_core.ssrf_guard import SSRFResponseTooLargeError

    def mock_fetch(url, **kwargs):
        raise SSRFResponseTooLargeError("body exceeds the 5000000-byte cap")

    monkeypatch.setattr("agent.mcp.web_extract.fetch_with_redirect_guard", mock_fetch)

    res = extract_page("https://example.com/huge")
    assert res.startswith("Refused: response too large")
