"""Onboarding extraction: what is spent is held to the cap, recorded once, and logged without values.

The model call is doubled at ``httpx.AsyncClient.send`` (the direct path) or at the SDK stream (the
CLI path), so no test here reaches a provider.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import json

import httpx
import pytest

from gtm_core.brain_meter import compute_turn_cost_usd, worst_case_call_usd
from gtm_core.ingest import ONBOARD_EXTRACT_MAX_TOKENS, OnboardingCapReachedError
from gtm_core.models import resolve_model
from tests.agent.test_onboard_extract_fixes import DRAFT

extract_mod = importlib.import_module("agent.onboard.extract")


class _CutOff(httpx.AsyncByteStream):
    """A body that drops after the status line has arrived."""

    def __init__(self, error: Exception):
        self._error = error

    async def __aiter__(self):
        yield b'{"content": ['
        raise self._error


@pytest.fixture
def direct(monkeypatch):
    """The direct path, answered by ``seen["answer"](request)``; records posts, spends, fallbacks."""
    seen: dict = {"posts": 0, "spends": [], "fallbacks": 0, "answer": None}

    async def _send(client, request, **_kwargs):
        seen["posts"] += 1
        return seen["answer"](request)

    async def _fallback(*args, **kwargs):
        seen["fallbacks"] += 1
        return json.dumps(DRAFT)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-12345")
    monkeypatch.setenv("ONBOARD_DIRECT_ANTHROPIC_ENABLED", "true")
    monkeypatch.delenv("ONBOARD_EXTRACT_MAX_TIMEOUT_S", raising=False)
    monkeypatch.setattr("httpx.AsyncClient.send", _send)
    monkeypatch.setattr(extract_mod, "_fallback_stream_brain_query", _fallback)
    monkeypatch.setattr(
        "gtm_core.ingest.record_onboarding_spend",
        lambda cfg, event, cost, estimated=False: seen["spends"].append((cost, estimated)),
    )
    seen["answer"] = lambda request: _ok(request, json.dumps(DRAFT))
    return seen


def _ok(request: httpx.Request, text: str) -> httpx.Response:
    body = {
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1000, "output_tokens": 200},
    }
    return httpx.Response(200, json=body, request=request)


def _extract(cfg):
    return asyncio.run(extract_mod.extract("Riverbend moves freight.", cfg))


# ── the direct call is held to the remaining budget ───────────────────────────


def _cap(cfg, usd):
    import dataclasses

    return dataclasses.replace(cfg, onboarding_cap_usd=usd)


def test_a_direct_call_that_does_not_fit_the_remaining_budget_is_not_sent(cfg, direct):
    # Output alone can cost 20000 tokens at $10 a million, $0.20.
    with pytest.raises(OnboardingCapReachedError):
        _extract(_cap(cfg, 0.19))
    assert direct["posts"] == 0
    assert direct["fallbacks"] == 0
    assert direct["spends"] == []


def test_a_direct_call_that_fits_the_remaining_budget_is_sent(cfg, direct):
    _extract(_cap(cfg, 0.50))
    assert direct["posts"] == 1


def test_the_worst_case_counts_every_output_token_and_non_ascii_text_high():
    model = resolve_model("brain_plan").model
    ascii_only = worst_case_call_usd("a" * 3000, None, model, ONBOARD_EXTRACT_MAX_TOKENS)
    wide = worst_case_call_usd("貨" * 3000, None, model, ONBOARD_EXTRACT_MAX_TOKENS)
    assert ascii_only == pytest.approx(1500 * 2e-6 + 20000 * 10e-6)
    assert wide == pytest.approx(9000 * 2e-6 + 20000 * 10e-6)


# ── an answered call that cannot be read is recorded and not repeated ─────────


@pytest.mark.parametrize(
    "answer",
    [
        lambda r: httpx.Response(200, content=b"<html>gateway</html>", request=r),
        lambda r: httpx.Response(200, json=["not", "an", "object"], request=r),
        lambda r: httpx.Response(200, json={"content": []}, request=r),  # no usage, no cost
        lambda r: httpx.Response(200, stream=_CutOff(httpx.ReadError("dropped")), request=r),
    ],
    ids=["not-json", "wrong-shape", "no-usage", "cut-off"],
)
def test_a_2xx_that_cannot_be_read_is_charged_an_estimate_and_never_repeated(cfg, direct, answer):
    direct["answer"] = answer
    with pytest.raises(extract_mod.OnboardingExtractError, match="extraction_unreadable"):
        _extract(cfg)
    assert direct["posts"] == 1
    assert direct["fallbacks"] == 0
    [(cost, estimated)] = direct["spends"]
    assert estimated is True
    assert 0.20 < cost < 0.25  # one call's worst case, not the whole remaining budget


def test_a_refused_request_is_not_charged_and_still_falls_back(cfg, direct):
    direct["answer"] = lambda r: httpx.Response(400, json={}, request=r)
    _extract(cfg)
    assert direct["fallbacks"] == 1
    assert direct["spends"] == []


def test_a_gateway_timeout_status_is_not_taken_for_our_own_timeout(cfg, direct):
    # Its message says "Gateway Timeout"; only a TimeoutError is a call that was sent and cut off.
    direct["answer"] = lambda r: httpx.Response(504, text="Gateway Timeout", request=r)
    _extract(cfg)
    assert direct["fallbacks"] == 1
    assert direct["spends"] == []


# ── a crawl is not paid for when the extraction after it could not be ─────────


def _crawl(cfg, monkeypatch):
    """Run a URL import with Firecrawl doubled; the number of crawl clients built."""
    from agent.onboard import ingest

    built: list[int] = []

    class _Reached(Exception):
        pass

    def client(*_a, **_k):
        built.append(1)
        raise _Reached

    monkeypatch.setattr("gtm_core.ingest.httpx.Client", client)
    with pytest.raises((OnboardingCapReachedError, _Reached)) as err:
        ingest("https://riverbend-logistics.example", "url", cfg)
    return len(built), err.value


def _with_key(cfg, usd):
    import dataclasses

    return dataclasses.replace(cfg, firecrawl_api_key="fc-test-key", onboarding_cap_usd=usd)


def test_a_crawl_with_too_little_left_for_its_extraction_is_not_sent(cfg, monkeypatch):
    # $0.30 covers the crawl's $0.04 maximum but not the extraction after it (about $0.33).
    built, err = _crawl(_with_key(cfg, 0.30), monkeypatch)
    assert built == 0
    assert isinstance(err, OnboardingCapReachedError)
    assert not (cfg.content_root / "_system" / "costs.jsonl").exists()  # no spend row


def test_a_crawl_with_room_for_its_extraction_is_sent(cfg, monkeypatch):
    built, _ = _crawl(_with_key(cfg, 0.50), monkeypatch)
    assert built == 1


def test_the_extraction_floor_is_the_empty_source_worst_case_plus_a_margin(cfg):
    prompt, system = extract_mod._extraction_prompts(cfg, "")
    worst_case = worst_case_call_usd(prompt, system, cfg.model, ONBOARD_EXTRACT_MAX_TOKENS)
    floor = extract_mod.extraction_floor_usd(cfg)
    assert floor == pytest.approx(worst_case + extract_mod.EXTRACTION_FLOOR_MARGIN_USD)
    assert floor > 16000 * 15e-6  # at least every output token on the default model


# ── one extraction is asked for once ──────────────────────────────────────────


def test_a_type_error_is_not_retried(cfg, monkeypatch):
    calls: list[str] = []

    async def brain(prompt, cfg, **_kw):
        calls.append(prompt)
        raise TypeError("raised after the call was billed")

    monkeypatch.setattr(extract_mod, "_run_brain_query", brain)
    with pytest.raises(TypeError):
        _extract(cfg)
    assert len(calls) == 1


# ── validator errors carry paths, not what the model wrote ────────────────────

_MARKER = "Zzyzx-marker"


def _break_enum(d):
    d["confidence"] = _MARKER


def _break_key(d):
    d["company"][_MARKER] = "x"


def _break_capability(d):
    d["products"][0].update(name=_MARKER, capabilities=[_MARKER])


@pytest.mark.parametrize(
    ("damage", "path"),
    [
        (_break_enum, "$.confidence"),
        (_break_key, "$.company: additional property not allowed"),
        (_break_capability, "$.products[0].capabilities[0]"),
    ],
)
def test_a_refused_draft_names_the_path_and_quotes_nothing(damage, path):
    draft = copy.deepcopy(DRAFT)
    damage(draft)
    with pytest.raises(extract_mod.OnboardingExtractError) as err:
        extract_mod._parse_and_validate_draft(json.dumps(draft))
    assert path in str(err.value)
    assert _MARKER not in str(err.value)


def test_a_re_extraction_for_the_wrong_product_quotes_nothing(cfg, monkeypatch):
    async def brain(prompt, cfg, **_kw):
        return json.dumps({"slug": _MARKER})

    monkeypatch.setattr(extract_mod, "_run_brain_query", brain)
    draft = copy.deepcopy(DRAFT)
    with pytest.raises(extract_mod.OnboardingExtractError) as err:
        asyncio.run(extract_mod.extract_product("widget", "More text.", draft, cfg))
    assert _MARKER not in str(err.value)


def test_a_re_extraction_that_is_not_an_object_is_refused_as_an_extraction_error(cfg, monkeypatch):
    async def brain(prompt, cfg, **_kw):
        return json.dumps([{"slug": "widget"}])

    monkeypatch.setattr(extract_mod, "_run_brain_query", brain)
    draft = copy.deepcopy(DRAFT)
    with pytest.raises(extract_mod.OnboardingExtractError, match="not a product object"):
        asyncio.run(extract_mod.extract_product("widget", "More text.", draft, cfg))
    assert draft == DRAFT  # the staged draft is left as it was


# ── the cost row uses the called model's rates ────────────────────────────────

_USAGE = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}


@pytest.mark.parametrize(
    ("model", "usd"),
    [
        ("claude-sonnet-5-5", 12.0),
        ("claude-haiku-5-5", 0.6),
        ("claude-haiku-5-5-20260101", 0.6),
        ("claude-opus-5-5", 24.0),
        ("claude-unlisted-9", 24.0),  # unknown: the dearest, never under-counted
    ],
)
def test_cost_uses_the_called_models_rates(monkeypatch, model, usd):
    for var in ("BRAIN_INPUT_USD_PER_1K", "BRAIN_OUTPUT_USD_PER_1K", "HERMES_MODEL"):
        monkeypatch.delenv(var, raising=False)
    assert compute_turn_cost_usd(_USAGE, model) == pytest.approx(usd)


def test_a_model_override_does_not_borrow_the_default_models_rates(monkeypatch):
    for var in ("BRAIN_INPUT_USD_PER_1K", "BRAIN_OUTPUT_USD_PER_1K"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HERMES_MODEL", "claude-opus-5-5")
    assert compute_turn_cost_usd(_USAGE) == pytest.approx(24.0)


def test_a_direct_call_on_an_overridden_model_records_that_models_cost(cfg, direct, monkeypatch):
    import dataclasses

    monkeypatch.delenv("BRAIN_INPUT_USD_PER_1K", raising=False)
    monkeypatch.delenv("BRAIN_OUTPUT_USD_PER_1K", raising=False)
    _extract(dataclasses.replace(cfg, model="claude-opus-5-5"))
    [(cost, estimated)] = direct["spends"]
    assert estimated is False
    assert cost == pytest.approx(1000 * 4e-6 + 200 * 20e-6)


# ── the render after an extraction ────────────────────────────────────────────


def test_a_product_slug_that_cannot_be_rendered_is_not_quoted():
    from agent.onboard import render

    slug = "貨運產品"
    draft = copy.deepcopy(DRAFT)
    draft["products"][0]["slug"] = slug
    with pytest.raises(extract_mod.OnboardingExtractError) as err:
        render(draft)
    assert "$.products[].slug" in str(err.value)
    assert slug not in str(err.value)
    assert err.value.__suppress_context__  # a traceback must not carry it either
