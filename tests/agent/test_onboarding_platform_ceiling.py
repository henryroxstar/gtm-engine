"""PRD-080 BL-R19 part 2: a hosted workspace's crawl is held to one platform-wide monthly ceiling.

The live proof that the ceiling refuses an import once reached, across two workspaces and an account
delete, is ``tests/backend/test_onboarding_ceiling_grant_record_live.py`` (T26). This file pins the
legs that need no database, each with a positive twin:

* an unset or unusable ``GTM_ONBOARDING_PLATFORM_CAP_USD`` refuses, as the per-workspace cap does (MM11);
* a hosted crawl with no platform ledger to check the ceiling in is refused before any HTTP: a ceiling
  that cannot be read is not a ceiling that is clear. A single-tenant crawl has no platform and is not;
* the crawl's maximum is reserved before the call and settled to what it cost after; a crawl the
  provider refused gives the reservation back, one that may have been charged keeps it;
* a settle that fails never loses an import that was paid for.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from gtm_core import ingest as ingest_mod
from gtm_core.credit_rates import firecrawl_credits_to_usd
from gtm_core.ingest import (
    PLATFORM_CAP_SETTING,
    OnboardingCapReachedError,
    OnboardingPlatformCeilingError,
    UrlIngestFailedError,
    UrlIngestInvalidUrlError,
    _ingest_url,
    platform_ceiling_usd,
)

_CRAWL_URL = "https://api.firecrawl.dev/v2/crawl"
_MAXIMUM = firecrawl_credits_to_usd(ingest_mod.CRAWL_PAGE_LIMIT)


def _cfg(content_root: Path) -> SimpleNamespace:
    return SimpleNamespace(
        content_root=content_root, firecrawl_api_key="fc-key", onboarding_cap_usd=5.0
    )


def _hosted(tmp_path: Path) -> SimpleNamespace:
    return _cfg(tmp_path / "data" / "workspaces" / str(uuid.uuid4()) / "content")


def _single_tenant(tmp_path: Path) -> SimpleNamespace:
    return _cfg(tmp_path / "content")


class _Platform:
    """A platform ledger that records what was asked of it, in order, alongside the HTTP calls."""

    def __init__(self, events: list, *, refuse: bool = False, settle_fails: bool = False) -> None:
        self.events, self.refuse, self.settle_fails = events, refuse, settle_fails

    def reserve(self, amount_usd: float) -> str:
        self.events.append(("reserve", amount_usd))
        if self.refuse:
            raise OnboardingPlatformCeilingError("reached")
        return "res-1"

    def settle(self, reservation: str, cost_usd: float) -> None:
        self.events.append(("settle", reservation, cost_usd))
        if self.settle_fails:
            raise ConnectionError("database went away")


def _provider(
    monkeypatch, events: list, *, post_status: int = 200, poll_status="completed", post=None
):
    """Stand in for the crawl provider; every call lands in ``events``. ``post`` is ``"drop"`` (the
    connection fails mid-request) or ``"html"`` (a 2xx whose body is not the JSON it documents)."""

    class _Client:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, url, **_kw):
            events.append(("POST", url))
            request = httpx.Request("POST", url)
            if post == "drop":
                raise httpx.ReadError("connection reset", request=request)
            if post == "html":
                return httpx.Response(200, content=b"<html>gateway</html>", request=request)
            return httpx.Response(post_status, json={"id": "crawl-1"}, request=request)

        def get(self, url, **_kw):
            events.append(("GET", url))
            body = {
                "status": poll_status,
                "creditsUsed": 3,
                "data": [{"markdown": "Riverbend Logistics plans delivery routes."}],
            }
            return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(ingest_mod.httpx, "Client", _Client)


# ── the setting ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", [None, "", "  ", "-1", "nan", "inf", "-inf", "two dollars"])
def test_a_ceiling_that_is_unset_or_unusable_refuses_rather_than_meaning_uncapped(
    monkeypatch, value
):
    if value is None:
        monkeypatch.delenv(PLATFORM_CAP_SETTING, raising=False)
    else:
        monkeypatch.setenv(PLATFORM_CAP_SETTING, value)
    with pytest.raises(OnboardingPlatformCeilingError, match=PLATFORM_CAP_SETTING):
        platform_ceiling_usd()


@pytest.mark.parametrize(("value", "dollars"), [("0", 0.0), ("25", 25.0), (" 12.5 ", 12.5)])
def test_a_usable_ceiling_is_read_in_dollars_and_zero_is_a_real_ceiling(
    monkeypatch, value, dollars
):
    monkeypatch.setenv(PLATFORM_CAP_SETTING, value)
    assert platform_ceiling_usd() == dollars


def test_the_platform_refusal_is_a_cap_refusal_so_every_existing_handler_maps_it():
    """``backend.routers.onboard._onboarding_errors`` turns it into 503 ``onboarding_cap_reached``."""
    assert issubclass(OnboardingPlatformCeilingError, OnboardingCapReachedError)


# ── where the ceiling applies ─────────────────────────────────────────────────


def test_a_hosted_crawl_with_no_platform_ledger_is_refused_before_any_http(tmp_path, monkeypatch):
    events: list = []
    _provider(monkeypatch, events)
    with pytest.raises(OnboardingPlatformCeilingError, match=PLATFORM_CAP_SETTING):
        _ingest_url("https://riverbend-logistics.example", _hosted(tmp_path))
    assert events == []


def test_a_single_tenant_crawl_is_not_held_to_a_platform_it_does_not_have(tmp_path, monkeypatch):
    events: list = []
    _provider(monkeypatch, events)
    text = _ingest_url("https://riverbend-logistics.example", _single_tenant(tmp_path))
    assert "Riverbend" in text and events[0] == ("POST", _CRAWL_URL)


def test_a_refused_reservation_never_reaches_the_provider(tmp_path, monkeypatch):
    events: list = []
    _provider(monkeypatch, events)
    platform = _Platform(events, refuse=True)
    with pytest.raises(OnboardingPlatformCeilingError):
        _ingest_url("https://riverbend-logistics.example", _hosted(tmp_path), platform=platform)
    assert events == [("reserve", _MAXIMUM)]


# ── reserve before, settle after ──────────────────────────────────────────────


def test_a_hosted_crawl_reserves_its_maximum_first_and_settles_what_it_cost(tmp_path, monkeypatch):
    events: list = []
    _provider(monkeypatch, events)
    platform = _Platform(events)
    _ingest_url("https://riverbend-logistics.example", _hosted(tmp_path), platform=platform)
    assert events[0] == ("reserve", _MAXIMUM)
    assert events[1] == ("POST", _CRAWL_URL)
    assert events[-1] == ("settle", "res-1", firecrawl_credits_to_usd(3))


@pytest.mark.parametrize("status", [400, 404, 422])
def test_a_crawl_the_provider_refused_gives_the_reservation_back(tmp_path, monkeypatch, status):
    """A 4xx is the provider declining the request itself: no crawl was started, nothing was charged."""
    events: list = []
    _provider(monkeypatch, events, post_status=status)
    platform = _Platform(events)
    with pytest.raises(UrlIngestInvalidUrlError):
        _ingest_url("https://riverbend-logistics.example", _hosted(tmp_path), platform=platform)
    assert events[-1] == ("settle", "res-1", 0.0)


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_a_5xx_on_the_crawl_request_keeps_the_hold(tmp_path, monkeypatch, status):
    """§R2: a gateway 5xx can follow a crawl the provider accepted and charged, so the month keeps the
    crawl's maximum (settled at the held amount), never zero."""
    events: list = []
    _provider(monkeypatch, events, post_status=status)
    platform = _Platform(events)
    with pytest.raises(UrlIngestFailedError):
        _ingest_url("https://riverbend-logistics.example", _hosted(tmp_path), platform=platform)
    assert events[-1] == ("settle", "res-1", _MAXIMUM)


_MAY_HAVE_BEEN_CHARGED = {
    "a 5xx on the crawl request": {"post_status": 502},
    "a dropped connection": {"post": "drop"},
    "a 2xx that is not JSON": {"post": "html"},
    "a crawl that failed after it started": {"poll_status": "failed"},
    "a crawl that ran out of time": {"poll_status": "scraping"},
}


@pytest.mark.parametrize("failure", sorted(_MAY_HAVE_BEEN_CHARGED))
def test_a_failure_that_may_follow_a_charged_crawl_is_charged_at_its_maximum_on_both_ledgers(
    tmp_path, monkeypatch, failure
):
    """§R2: the provider may have charged pages, so the platform month AND the workspace's own cap keep
    the crawl's maximum, the workspace row marked estimated (the repo's convention for a cost the
    provider never reported)."""
    from gtm_core.ingest import UrlIngestTimeoutError, _onboarding_month_spend

    monkeypatch.setattr(ingest_mod, "CRAWL_DEADLINE_S", 0.0)
    events: list = []
    _provider(monkeypatch, events, **_MAY_HAVE_BEEN_CHARGED[failure])
    cfg = _hosted(tmp_path)
    with pytest.raises((UrlIngestFailedError, UrlIngestTimeoutError)):
        _ingest_url("https://riverbend-logistics.example", cfg, platform=_Platform(events))
    assert events[-1] == ("settle", "res-1", _MAXIMUM)
    assert _onboarding_month_spend(cfg) == pytest.approx(_MAXIMUM)
    assert ingest_mod.require_onboarding_headroom(cfg, "x") == pytest.approx(5.0 - _MAXIMUM)
    rows = (cfg.content_root / "_system" / "costs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1 and '"cost_estimated": true' in rows[0] and "onboard.crawl" in rows[0]


def test_a_crawl_the_provider_declined_charges_neither_ledger(tmp_path, monkeypatch):
    from gtm_core.ingest import _onboarding_month_spend

    events: list = []
    _provider(monkeypatch, events, post_status=422)
    cfg = _hosted(tmp_path)
    with pytest.raises(UrlIngestInvalidUrlError):
        _ingest_url("https://riverbend-logistics.example", cfg, platform=_Platform(events))
    assert _onboarding_month_spend(cfg) == 0.0


def test_a_settle_that_fails_never_loses_an_import_that_was_paid_for(tmp_path, monkeypatch, caplog):
    events: list = []
    _provider(monkeypatch, events)
    platform = _Platform(events, settle_fails=True)
    with caplog.at_level(logging.WARNING, logger="gtm_core.ingest"):
        text = _ingest_url(
            "https://riverbend-logistics.example", _hosted(tmp_path), platform=platform
        )
    assert "Riverbend" in text
    assert "left at its maximum" in caplog.text
