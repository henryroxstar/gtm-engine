"""Unit test for agent.turn_transport and agent.fake_brain (PRD R3.1)."""

from __future__ import annotations

import asyncio
import functools
from types import SimpleNamespace

import pytest

from agent.fake_brain import _FAKE_MODEL, _fake_draft, stream_fake_brain_messages
from agent.session import RequiredMcpServersUnavailable
from agent.turn_transport import is_fake_brain


def _sync(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


def test_is_fake_brain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GTM_FAKE_BRAIN", raising=False)
    assert not is_fake_brain()

    monkeypatch.setenv("GTM_FAKE_BRAIN", "1")
    assert is_fake_brain()

    monkeypatch.setenv("GTM_FAKE_BRAIN", "true")
    assert is_fake_brain()


@_sync
async def test_fake_brain_missing_required_mcp_raises() -> None:
    options = SimpleNamespace(mcp_servers={"saleshandy": {}})
    with pytest.raises(RequiredMcpServersUnavailable) as exc:
        async for _ in stream_fake_brain_messages(options, "prompt", require_mcp=("rocketreach",)):
            pass
    assert "rocketreach" in exc.value.servers


@_sync
async def test_fake_brain_generates_artifacts_and_messages(tmp_path) -> None:
    options = SimpleNamespace(
        cwd=str(tmp_path),
        mcp_servers={"saleshandy": {}},
    )

    messages = [m async for m in stream_fake_brain_messages(options, "Run the content-plan skill.")]
    assert len(messages) == 2
    assert "⟦GATE:plan⟧" in messages[0].content[0].text
    assert (tmp_path / ".pending" / "2026-W44.draft.json").exists()
    assert messages[1].total_cost_usd == 0.001
    assert _FAKE_MODEL in messages[1].model_usage


def test_fake_draft_reads_industries_line_else_none() -> None:
    """An `Industries:` line feeds the onboarding rubric writer; without one the list stays empty,
    which tests/live/test_p3_onboarding.py relies on for the 422 refusal (#415, #565)."""
    with_line = _fake_draft("Example Freight\nIndustries: Cold-Chain Warehousing; Freight ,\n")
    assert with_line["icp"]["verticals"] == ["Cold-Chain Warehousing", "Freight"]
    assert _fake_draft("Example Freight\nWe move boxes.\n")["icp"]["verticals"] == []


def test_fake_draft_industries_parse_is_linear_on_long_whitespace() -> None:
    """A long whitespace run must not make the scan quadratic (#565 review)."""
    import time

    blob = " \n\t" * 66_667 + "\n"  # ~200k chars of whitespace
    start = time.monotonic()
    assert _fake_draft(blob + "x")["icp"]["verticals"] == []
    parsed = _fake_draft(blob + "Industries:  Freight, Cold-Chain Warehousing  \n")
    assert time.monotonic() - start < 0.5
    assert parsed["icp"]["verticals"] == ["Freight", "Cold-Chain Warehousing"]


def test_fake_brain_answers_a_product_re_extract_with_that_product(monkeypatch) -> None:
    """``extract_product`` asks for ONE product object back. Answered with a whole ProfileDraft (no
    top-level ``slug``) it refuses, so ``POST /v1/onboard/{draft}/product/{slug}/extract`` could never
    succeed on a ``GTM_FAKE_BRAIN`` stack (#568). The fake now returns the product it was shown, with
    one scripted use case added, as ``backend/services/onboard_fake.py`` does for ``GTM_FAKE_RUNS``."""
    import importlib

    extract_mod = importlib.import_module("agent.onboard.extract")

    async def brain(prompt, cfg, **_kw):
        messages = [m async for m in stream_fake_brain_messages(SimpleNamespace(), prompt)]
        return messages[0].content[0].text

    monkeypatch.setattr(extract_mod, "_run_brain_query", brain)
    monkeypatch.setattr("gtm_core.ingest.require_onboarding_headroom", lambda *_a, **_k: None)
    draft = _fake_draft("Example Freight\nWe move boxes.\n")
    out = asyncio.run(
        extract_mod.extract_product("core-service", "More boxes.\n", draft, SimpleNamespace())
    )
    product = next(p for p in out["products"] if p["slug"] == "core-service")
    assert product["use_cases"] == [
        "Placeholder use case written by the scripted extractor.",
        "Scripted re-extraction #2.",
    ]
    assert product["name"] == "Core Service"


@pytest.mark.parametrize("block", ["not json", "[1, 2]", '"a string"'])
def test_fake_brain_product_turn_ignores_a_block_that_is_not_a_json_object(block) -> None:
    """A malformed product block is not a product turn: the ordinary answer, never a raise."""
    from agent.fake_brain import _fake_product

    assert _fake_product(f"Current product data (JSON):\n```json\n{block}\n```\n") is None
