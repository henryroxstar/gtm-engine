"""The shared request path keeps asking the limiter until it says go: one capped sleep would let a call
through over the vendor's cap when the shared bucket asks for longer."""

from __future__ import annotations

import asyncio

import pytest

from agent.mcp.sequencer import adapter as adapter_mod
from agent.mcp.sequencer.adapter import RateLimiter, SequencerAdapter, route
from tests.support_sequencer import install_fake, json_response


class _Probe(SequencerAdapter):
    PROVIDER = "probe"
    BASE_URL = "https://api.example.com"
    ALLOWED_ROUTES = (route("GET", "/things"),)


class _Scripted(RateLimiter):
    def __init__(self, delays):
        self.delays, self.asked = list(delays), 0

    async def acquire(self, provider, cost=1):
        self.asked += 1
        return self.delays.pop(0) if self.delays else 0.0


@pytest.fixture
def slept(monkeypatch):
    naps: list[float] = []

    async def fake_sleep(seconds):
        naps.append(seconds)

    monkeypatch.setattr(adapter_mod.asyncio, "sleep", fake_sleep)
    return naps


def test_a_long_wait_is_slept_in_capped_slices_and_re_asked(monkeypatch, slept):
    rec = install_fake(monkeypatch, lambda r: json_response({"ok": True}))
    limiter = _Scripted([25.0, 12.0, 0.0])
    data, failure = asyncio.run(_Probe("k", limiter=limiter).request("GET", "/things"))
    assert failure is None and data == {"ok": True}
    assert slept == [10.0, 10.0]  # each slice capped; the limiter was asked again after each
    assert limiter.asked == 3 and len(rec.requests) == 1


def test_a_budget_that_never_frees_refuses_and_sends_nothing(monkeypatch, slept):
    rec = install_fake(monkeypatch, lambda r: json_response({"ok": True}))
    limiter = _Scripted([60.0] * 50)
    data, failure = asyncio.run(_Probe("k", limiter=limiter).request("GET", "/things"))
    assert data is None and failure.startswith("[sequencer-error] rate limited")
    assert rec.requests == []
