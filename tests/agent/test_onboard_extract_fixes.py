"""Onboarding extraction: the three failures of the first real run (issues #1032, #1033, #1034).

* #1032 — ``ANTHROPIC_BASE_URL`` present but empty (compose passes it that way) sent the request
  to a URL with no host.
* #1033 — the answer was cut off at 4096 output tokens and reported as invalid JSON.
* #1034 — the model's own ``source.type`` label, or a ``null`` optional field, threw the draft out.

The direct path is doubled at ``httpx.AsyncClient.send``, so the URL, payload and spend are the real code's.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from gtm_core.models import anthropic_base_url, resolve_model

extract_mod = importlib.import_module("agent.onboard.extract")

REPO = Path(__file__).resolve().parents[2]
REGISTRY_URL = "https://api.anthropic.com"

DRAFT = {
    "source": {"type": "text", "value": "sample"},
    "confidence": "medium",
    "company": {
        "name": "Riverbend Logistics",
        "slug": "riverbend-logistics",
        "brand_name": "Riverbend",
        "description": "We move freight for regional carriers.",
        "markets": ["United States"],
        "social_handle": "",
    },
    "voice": {
        "tone": "Plain and operational.",
        "principles": ["Be concrete.", "Lead with the load.", "No jargon."],
        "ban_list": [],
        "examples": [],
    },
    "icp": {
        "personas": [{"title": "VP Operations", "pain_points": ["empty"], "goals": ["full"]}],
        "verticals": [],
        "company_size": "",
    },
    "competitors": [],
    "pillars": ["Freight operations", "Carrier networks"],
    "products": [
        {
            "slug": "widget",
            "name": "Widget",
            "description": "Load-matching for regional carriers.",
            "capabilities": [],
            "use_cases": ["Fill a backhaul"],
            "references": [],
        }
    ],
    "brand": {"palette": ["#000000"]},
    "gaps": [],
}


def _draft(**product_fields) -> dict:
    draft = copy.deepcopy(DRAFT)
    draft["products"][0].update(product_fields)
    return draft


@pytest.fixture
def direct(monkeypatch):
    """Switch the direct path on; answer it from ``reply``; record posts, spends, fallbacks."""
    seen = {"posts": [], "spends": [], "fallbacks": 0}
    reply = {"stop_reason": "end_turn", "text": json.dumps(DRAFT), "raises": None}

    async def _send(client, request, **_kwargs):
        seen["posts"].append({"url": str(request.url), "payload": json.loads(request.content)})
        if reply.get("hangs"):
            await asyncio.sleep(30)
        if reply["raises"]:
            raise reply["raises"]
        body = {
            "content": [{"type": "text", "text": reply["text"]}],
            "stop_reason": reply["stop_reason"],
            "usage": {"input_tokens": 1000, "output_tokens": 200},
        }
        return httpx.Response(200, json=body, request=request)

    async def _fallback(*args, **kwargs):
        seen["fallbacks"] += 1
        return reply["text"]

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-12345")
    monkeypatch.setenv("ONBOARD_DIRECT_ANTHROPIC_ENABLED", "true")
    monkeypatch.delenv("ONBOARD_EXTRACT_MAX_TIMEOUT_S", raising=False)
    monkeypatch.setattr("httpx.AsyncClient.send", _send)
    monkeypatch.setattr(extract_mod, "_fallback_stream_brain_query", _fallback)
    monkeypatch.setattr(
        "gtm_core.ingest.record_onboarding_spend",
        lambda cfg, event, cost, estimated=False: seen["spends"].append((cost, estimated)),
    )
    seen["reply"] = reply
    return seen


def _run(cfg, **kwargs):
    return asyncio.run(extract_mod.extract("Riverbend moves freight.", cfg, **kwargs))


# ── #1032 the base URL ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, REGISTRY_URL),
        ("", REGISTRY_URL),
        ("   ", REGISTRY_URL),
        ("https://gateway.example.com/v1/anthropic/", "https://gateway.example.com/v1/anthropic"),
    ],
)
def test_base_url_treats_empty_as_unset(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", value)
    assert anthropic_base_url(resolve_model("brain_plan")) == expected


@pytest.mark.parametrize(
    ("module", "attribute"),
    [
        ("agent.mcp.vision.server", "ANTHROPIC_BASE_URL"),
        ("agent.mcp.judge.scoring", "ANTHROPIC_BASE_URL"),
        # the cut withholds mcp_server/
        pytest.param("mcp_server.server", "_DRAFT_BASE", marks=pytest.mark.private_tree),
    ],
)
def test_import_time_base_urls_survive_an_empty_variable(module, attribute):
    """These are read at import, so a fresh interpreter is what a container does."""
    env = {**os.environ, "ANTHROPIC_BASE_URL": ""}
    out = subprocess.run(
        [sys.executable, "-c", f"import {module} as m; print(m.{attribute})"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip().splitlines()[-1] == REGISTRY_URL


def test_direct_call_posts_to_the_registry_host_when_the_variable_is_empty(
    cfg, direct, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "")
    monkeypatch.setenv("ONBOARD_EXTRACT_MAX_TIMEOUT_S", "")  # compose-style empty is unset too
    _run(cfg)
    assert direct["posts"][0]["url"] == f"{REGISTRY_URL}/v1/messages"
    assert direct["posts"][0]["payload"]["max_tokens"] == 20000
    assert direct["posts"][0]["payload"]["output_config"] == {"effort": "low"}
    assert direct["fallbacks"] == 0


# ── #1033 the cut-off ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("stop_reason", "code"),
    [
        ("max_tokens", "extraction_truncated"),
        ("refusal", "extraction_refused"),
        ("pause_turn", "extraction_stopped: pause_turn"),
    ],
)
def test_an_incomplete_answer_is_named_charged_once_and_not_repeated(
    cfg, direct, stop_reason, code
):
    direct["reply"].update(stop_reason=stop_reason, text='{"source": {"type": "te')
    with pytest.raises(extract_mod.OnboardingExtractError, match=code):
        _run(cfg)
    assert len(direct["posts"]) == 1
    assert direct["fallbacks"] == 0
    assert len(direct["spends"]) == 1
    assert direct["spends"][0][1] is False  # the real usage, not an estimate


def test_an_http_timeout_is_a_timeout_and_is_not_retried(cfg, direct):
    # httpx's error is no TimeoutError and says "timed out", so a text match misses it.
    direct["reply"]["raises"] = httpx.ReadTimeout("The read operation timed out")
    with pytest.raises(extract_mod.OnboardingExtractError, match="extraction_timeout"):
        _run(cfg)
    assert direct["fallbacks"] == 0
    _assert_charged_one_call_at_most(direct)


def test_a_call_cut_off_by_the_outer_deadline_is_still_recorded(cfg, direct, monkeypatch):
    # The outer ``wait_for`` starts first, so it is the one that fires on a slow answer, and it
    # cancels the call: no exception the fallback handler sees.
    monkeypatch.setenv("ONBOARD_EXTRACT_MAX_TIMEOUT_S", "0.05")
    direct["reply"]["hangs"] = True
    with pytest.raises(extract_mod.OnboardingExtractError, match="extraction_timeout"):
        _run(cfg)
    assert direct["fallbacks"] == 0
    _assert_charged_one_call_at_most(direct)


def _assert_charged_one_call_at_most(direct) -> None:
    """One estimated row, for the call's own ceiling and not the whole remaining budget."""
    [(cost, estimated)] = direct["spends"]
    assert estimated is True
    assert 0 < cost < 1  # the fixture's remaining budget is 100


def test_a_connect_timeout_sent_nothing_so_it_charges_nothing(cfg, direct):
    direct["reply"]["raises"] = httpx.ConnectTimeout("timed out")
    _run(cfg)
    assert direct["fallbacks"] == 1
    assert direct["spends"] == []


def test_another_direct_failure_still_falls_back_and_says_why(cfg, direct, caplog):
    direct["reply"]["raises"] = httpx.ConnectError("no route")
    _run(cfg)
    assert direct["fallbacks"] == 1
    assert "ConnectError" in caplog.text
    assert "no route" not in caplog.text  # a library message can quote a header


# ── #1034 the labels ──────────────────────────────────────────────────────────


def test_the_reported_draft_validates_and_keeps_the_requests_source(cfg, direct):
    draft = _draft(technical_notes=None)
    draft["source"] = {"type": "pasted", "value": "model's own words"}
    direct["reply"]["text"] = json.dumps(draft)
    result = _run(cfg, source="Riverbend moves freight.", source_type="text")
    assert result["source"] == {"type": "text", "value": "Riverbend moves freight."}
    assert "technical_notes" not in result["products"][0]


def test_without_a_request_source_an_unknown_label_becomes_text(cfg, direct):
    draft = _draft()
    draft["source"] = {"type": "pasted", "value": "sample"}
    direct["reply"]["text"] = json.dumps(draft)
    assert _run(cfg)["source"] == {"type": "text", "value": "sample"}


@pytest.mark.parametrize(
    ("product_fields", "refusal"),
    [
        ({"description": None}, "description"),  # required: null is still wrong
        ({"homepage": None}, "additional property"),  # unknown key: still refused
    ],
)
def test_the_null_rule_loosens_nothing_else(cfg, direct, product_fields, refusal):
    direct["reply"]["text"] = json.dumps(_draft(**product_fields))
    with pytest.raises(extract_mod.OnboardingExtractError, match=refusal):
        _run(cfg)


@pytest.mark.parametrize("had_notes", [True, False])
def test_re_extract_null_keeps_what_was_there(cfg, direct, had_notes):
    draft = _draft(technical_notes="REST API.") if had_notes else _draft()
    direct["reply"]["text"] = json.dumps(_draft(technical_notes=None)["products"][0])
    result = asyncio.run(extract_mod.extract_product("widget", "More text.", draft, cfg))
    assert result["products"][0].get("technical_notes") == ("REST API." if had_notes else None)
    assert ("technical_notes" in result["products"][0]) is had_notes
