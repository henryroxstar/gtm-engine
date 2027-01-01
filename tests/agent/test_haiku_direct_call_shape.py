"""The direct Messages API calls on Haiku 5.5 carry only parameters that model accepts.

Haiku 5.5 answers a sampling parameter with a 400, and thinks by default, which spends the small
``max_tokens`` these calls set. The judge turns any failed call into an UNSCORED row rather than an
error, so a rejected payload would look like a quiet judge and not like a bug. Network-free.
"""

from __future__ import annotations

import asyncio
import json

import pytest

httpx = pytest.importorskip("httpx")
pytest.importorskip("mcp", reason="mcp not installed")

_REPLY = {
    "content": [{"type": "text", "text": "{}"}],
    "usage": {"input_tokens": 1, "output_tokens": 1},
}


def _assert_accepted_by_haiku_5_5(body: dict) -> None:
    assert body["model"] == "claude-haiku-5-5"
    assert body["thinking"] == {"type": "disabled"}
    assert not {"temperature", "top_p", "top_k"} & body.keys()


def _transport(seen: list[dict]):
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_REPLY)

    return httpx.MockTransport(handler)


def _patch_client(monkeypatch, module, seen: list[dict]) -> None:
    real = httpx.AsyncClient
    monkeypatch.setattr(
        module.httpx, "AsyncClient", lambda **kw: real(transport=_transport(seen), **kw)
    )


def test_the_email_judge(monkeypatch):
    from agent.mcp.judge import server

    seen: list[dict] = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setattr(server, "budget_ok", lambda profile: True)
    monkeypatch.setattr(server, "meter", lambda *a, **k: None)
    monkeypatch.setattr(server, "load_case_studies", lambda profile: None)
    monkeypatch.setattr(server, "_rendered", lambda row, touch, extra: ("Hi", "Body", "", 1))
    monkeypatch.setattr(server, "build_record", lambda row, **kw: kw["verdict"])
    _patch_client(monkeypatch, server, seen)

    asyncio.run(
        server._score_api(
            [{"company": "Acme Cloud"}],
            1,
            profile="",
            reverse=False,
            spec_path="",
            csv_path="",
            repair_attempt=0,
            repaired=False,
            op="score_emails",
        )
    )
    [body] = seen
    _assert_accepted_by_haiku_5_5(body)


def test_the_draft_reader(monkeypatch, tmp_path):
    drafts = pytest.importorskip("agent.mcp.judge.drafts", reason="not in the public tree")

    seen: list[dict] = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setattr(drafts, "budget_ok", lambda profile: True)
    monkeypatch.setattr(drafts, "meter", lambda *a, **k: None)
    _patch_client(monkeypatch, drafts, seen)
    doc = tmp_path / "brief.md"
    doc.write_text("# Brief\n\nA fictional brief.\n", encoding="utf-8")

    asyncio.run(drafts.score_document(next(iter(drafts.KINDS)), str(doc)))
    [body] = seen
    _assert_accepted_by_haiku_5_5(body)


def test_the_vision_worker(monkeypatch):
    from agent.mcp.vision import server

    seen: list[dict] = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setattr(server, "_profile", lambda: "")
    monkeypatch.setattr(server, "_load_image", lambda path: ("image/png", "AAAA"))

    asyncio.run(server._extract("image.png", "", transport=_transport(seen)))
    [body] = seen
    _assert_accepted_by_haiku_5_5(body)
