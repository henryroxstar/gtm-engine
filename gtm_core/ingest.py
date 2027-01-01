"""URL ingestion via the Firecrawl REST API.

Kept in gtm_core/ (not agent/) so that the httpx dependency is outside the semgrep
no-raw-egress-in-brain boundary (§R6 constrains agent/ and plugin/ from making raw HTTP
calls; gtm_core/ is the Python tool layer where network I/O is allowed).

The firecrawl_api_key is always read from Config (env via Doppler) — never hardcoded,
echoed, or logged (§R6). The cost cap is checked BEFORE the paid crawl call (§R2).

A hosted workspace's crawl is held to two limits, both before the call: its own monthly cap
(``GTM_ONBOARDING_CAP_USD``, the workspace's file ledger) and one platform-wide monthly ceiling
(``GTM_ONBOARDING_PLATFORM_CAP_USD``, PRD-080 BL-R19 part 2) kept in Postgres, so that new
accounts, or one account deleted and signed up again, cannot each spend a fresh share of the
house crawl key.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Protocol, runtime_checkable

import httpx

from gtm_core.brain_meter import compute_turn_cost_usd
from gtm_core.models import anthropic_base_url, resolve_model


@runtime_checkable
class IngestConfig(Protocol):
    """Structural config shape this module needs — avoids importing agent.config."""

    content_root: Path
    firecrawl_api_key: str | None
    onboarding_cap_usd: float | None


class UrlIngestUnavailableError(RuntimeError):
    """URL ingestion is not configured on this deployment (no Firecrawl key)."""


class UrlIngestFailedError(ValueError):
    """The crawl provider answered with a body that is not the JSON it documents, or reported
    the crawl itself as failed."""


class UrlIngestInvalidUrlError(ValueError):
    """The crawl provider rejected the requested URL as invalid (e.g. HTTP 400/422)."""


class UrlIngestTimeoutError(RuntimeError):
    """The crawl did not finish within :data:`CRAWL_DEADLINE_S`."""


#: Wall-clock budget for one crawl, polls included. Onboarding runs as a background job
#: (issue #259), so this bounds provider latency, not an HTTP request.
CRAWL_DEADLINE_S = 150.0
CRAWL_POLL_INTERVAL_S = 2.0
#: Pages one crawl may fetch, sent as the crawl's ``limit``. At one credit a page it is also the most
#: a crawl can be charged, which is what the platform ceiling reserves before the call.
CRAWL_PAGE_LIMIT = 8

log = logging.getLogger(__name__)


class OnboardingCapReachedError(RuntimeError):
    """This month's onboarding spend has reached ``onboarding_cap_usd`` (§R2)."""


class OnboardingCapUnsetError(OnboardingCapReachedError):
    """No usable onboarding cap is configured, so spend is unbounded (MM11).

    A subclass of :class:`OnboardingCapReachedError` on purpose: every caller and HTTP mapping that
    already turns "the cap is reached" into a refusal turns this one into the same refusal.
    """


def _onboarding_month_spend(cfg: IngestConfig) -> float:
    """This month's onboarding spend: the ``cost_usd`` of ``content/_system/costs.jsonl`` rows whose
    ``event_type`` starts with ``onboard.`` (so ordinary pipeline costs do not count against it).

    Absent file ⇒ 0.0 (nothing was ever spent). An unreadable ledger, an interior corrupt line or a
    cost that is not a number RAISES — it was fail-open here, which made a cap compared against spend
    that could not be totalled a cap that never trips. The raise reaches the caller before any paid
    call, and the API reports it as a server fault (500), not as the caller's input.
    """
    from gtm_core.ledger_reads import _cost_records, _current_year_month

    window = _current_year_month()
    total = 0.0
    for rec in _cost_records(cfg.content_root / "_system" / "costs.jsonl", True):
        if str(rec.get("ts", "")).startswith(window) and str(rec.get("event_type", "")).startswith(
            "onboard."
        ):
            total += float(rec.get("cost_usd", 0) or 0)
    return total


def require_onboarding_headroom(cfg: IngestConfig, action: str) -> float:
    """The dollars of onboarding budget left this month, or a refusal — checked BEFORE any paid call.

    §R2. ``None`` (unset), a negative or a non-finite cap is NOT "uncapped": it refuses
    (:class:`OnboardingCapUnsetError`), because a variable nobody set cannot be the limit on spending
    money. A cap of ``0`` is a real cap that is already reached.
    """
    cap = cfg.onboarding_cap_usd
    if cap is None or not math.isfinite(cap) or cap < 0:
        raise OnboardingCapUnsetError(
            f"Cannot {action}: GTM_ONBOARDING_CAP_USD is not set to a usable number, so onboarding "
            "spend would be unbounded. Set it (dollars per month) and retry."
        )
    spent = _onboarding_month_spend(cfg)
    if spent >= cap:
        raise OnboardingCapReachedError(
            f"Onboarding cost cap exceeded before {action}: ${spent:.4f} >= ${cap:.4f} "
            "(GTM_ONBOARDING_CAP_USD). Check content/_system/costs.jsonl."
        )
    return cap - spent


def record_onboarding_spend(
    cfg: IngestConfig, event_type: str, cost_usd: float, *, estimated: bool = False
) -> None:
    """Append one ``onboard.*`` cost row — the row :func:`_onboarding_month_spend` sums.

    Nothing wrote these rows before, so the cap compared against $0 for ever. ``estimated`` marks a
    row whose cost the provider did not report and was charged at the call's ceiling instead.
    """
    from gtm_core.ledgers import Ledgers

    Ledgers(cfg, "_system").append_cost(
        {
            "tool": "onboarding",
            "event_type": event_type,
            "cost_usd": round(float(cost_usd), 6),
            **({"cost_estimated": True} if estimated else {}),
        }
    )


# ── The platform-wide monthly onboarding ceiling (PRD-080 BL-R19 part 2) ──────────────────────────
# The per-workspace cap above bounds one workspace; a new workspace, or the same person deleting the
# account and signing up again, starts a fresh one. This ceiling is one total for every workspace on the
# platform, kept in Postgres (``onboarding_platform_spend``, V071) where no account delete reaches it.

PLATFORM_CAP_SETTING = "GTM_ONBOARDING_PLATFORM_CAP_USD"
_RESERVE_SQL = "SELECT reserve_onboarding_spend($1::float8::numeric, $2::float8::numeric)"
_SETTLE_SQL = "SELECT settle_onboarding_spend($1::uuid, $2::float8::numeric)"


class OnboardingPlatformCeilingError(OnboardingCapReachedError):
    """The platform-wide onboarding ceiling refuses a crawl: it is reached, it is not set to a usable
    number, or a hosted crawl has no platform ledger to check it in.

    A subclass of :class:`OnboardingCapReachedError` for the reason :class:`OnboardingCapUnsetError` is
    one: every caller and HTTP mapping that already refuses on the workspace cap refuses on this too.
    """


def platform_ceiling_usd() -> float:
    """``GTM_ONBOARDING_PLATFORM_CAP_USD`` in dollars per month, or a refusal.

    Unset, blank, negative or non-finite REFUSES, as the per-workspace cap does (MM11): a variable nobody
    set cannot be the limit on spending the house crawl key for every tenant. ``0`` is a real ceiling.
    """
    raw = (os.getenv(PLATFORM_CAP_SETTING) or "").strip()
    try:
        ceiling = float(raw)
    except ValueError:
        ceiling = math.nan
    if not math.isfinite(ceiling) or ceiling < 0:
        raise OnboardingPlatformCeilingError(
            f"{PLATFORM_CAP_SETTING} is not set to a usable number, so onboarding spend across the "
            "platform would be unbounded. Set it (dollars per month) and retry."
        )
    return ceiling


async def reserve_platform_onboarding(pool: Any, amount_usd: float) -> str:
    """Hold ``amount_usd`` of this month's platform ceiling BEFORE a paid call; the reservation id.

    The database decides, under one lock for the whole platform, so two API processes cannot both take
    the last of the month. A crawl that would pass the ceiling is refused, never started.
    """
    ceiling = platform_ceiling_usd()
    async with pool.acquire() as conn:
        reservation = await conn.fetchval(_RESERVE_SQL, float(amount_usd), ceiling)
    if reservation is None:
        raise OnboardingPlatformCeilingError(
            f"Platform onboarding ceiling reached: a ${amount_usd:.4f} crawl does not fit under "
            f"${ceiling:.4f} this month ({PLATFORM_CAP_SETTING})."
        )
    return str(reservation)


async def settle_platform_onboarding(pool: Any, reservation: str, cost_usd: float) -> None:
    """Replace a reservation's maximum with what the crawl cost (``0`` when none was started)."""
    async with pool.acquire() as conn:
        await conn.fetchval(_SETTLE_SQL, reservation, float(cost_usd))


@dataclass(frozen=True)
class PlatformOnboardingCeiling:
    """The platform ceiling as the crawl sees it. The crawl is synchronous and runs in a worker thread
    (``asyncio.to_thread``), while the pool belongs to the event loop that made it, so each call is run
    on that loop and waited for here."""

    pool: Any
    loop: asyncio.AbstractEventLoop

    def reserve(self, amount_usd: float) -> str:
        coro = reserve_platform_onboarding(self.pool, amount_usd)
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=30)

    def settle(self, reservation: str, cost_usd: float) -> None:
        coro = settle_platform_onboarding(self.pool, reservation, cost_usd)
        asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=30)


def _reserve_platform_headroom(
    cfg: IngestConfig, platform: PlatformOnboardingCeiling | None
) -> str | None:
    """Reserve one crawl's maximum against the platform ceiling, for a hosted workspace's crawl.

    A crawl in a hosted workspace tree (``gtm_core.paths.workspace_of``) is the platform's spend and is
    refused when no platform ledger was handed in: a ceiling that cannot be read is not a ceiling that
    is clear. A single-tenant checkout has no platform and no database; its own cap is its only limit.
    """
    from gtm_core.paths import workspace_of

    if workspace_of(cfg.content_root) is None:
        return None
    if platform is None:
        raise OnboardingPlatformCeilingError(
            "Cannot crawl a URL: a hosted workspace's crawl needs the platform onboarding ledger to "
            f"check {PLATFORM_CAP_SETTING}, and none was given."
        )
    return platform.reserve(_held_usd())


def _held_usd() -> float:
    """What one crawl holds against the platform ceiling: its page limit at one credit a page."""
    from gtm_core.credit_rates import firecrawl_credits_to_usd

    return firecrawl_credits_to_usd(CRAWL_PAGE_LIMIT)


def _charge_held(
    cfg: IngestConfig, platform: PlatformOnboardingCeiling | None, reservation: str | None
) -> None:
    """A crawl failed where the provider may already have charged pages and reported none: both ledgers
    keep the crawl's maximum (§R2). The workspace row is marked estimated, the convention for a cost the
    provider never reported, so the workspace's own cap sees it as well as the platform month."""
    held = _held_usd()
    record_onboarding_spend(cfg, "onboard.crawl", held, estimated=True)
    _settle_platform(platform, reservation, held)


def _settle_platform(
    platform: PlatformOnboardingCeiling | None, reservation: str | None, cost_usd: float
) -> None:
    """Settle a reservation; a failure is logged, not raised. An unsettled reservation keeps the crawl's
    maximum, which over-counts the month — the safe direction — and the crawl's result is not lost."""
    if platform is None or reservation is None:
        return
    try:
        platform.settle(reservation, cost_usd)
    except Exception:  # noqa: BLE001 - the reservation already holds the maximum; never lose the import
        log.warning(
            "platform onboarding reservation %s left at its maximum", reservation, exc_info=True
        )


#: Firecrawl v2 (v1 returns HTTP 410 from 2026-12-10). The request uses only `url`, `limit` and
#: `scrapeOptions.formats`, none renamed in v2; the poll reads `status`, `data[].markdown` and
#: `creditsUsed`, unchanged. A hardcoded host, never config (§R6).
FIRECRAWL_CRAWL_URL = "https://api.firecrawl.dev/v2/crawl"


def _json_body(response) -> dict:
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise UrlIngestFailedError(f"Firecrawl returned a non-JSON response: {exc}") from exc


def _poll_crawl(crawl_id: str, headers: dict) -> tuple[list[str], int | None]:
    """Poll Firecrawl until the crawl completes, returning ``(pages, reported_credits)``."""
    from gtm_core.capture_cost import reported_credits

    deadline = time.monotonic() + CRAWL_DEADLINE_S
    with httpx.Client(timeout=30.0) as client:
        while True:
            try:
                result = client.get(f"{FIRECRAWL_CRAWL_URL}/{crawl_id}", headers=headers)
                result.raise_for_status()
                result_data = _json_body(result)
            except httpx.HTTPStatusError as exc:
                raise UrlIngestFailedError(
                    f"Firecrawl poll failed with status {exc.response.status_code}"
                ) from exc
            except httpx.RequestError as exc:
                raise UrlIngestFailedError(f"Firecrawl poll connection failed: {exc}") from exc

            crawl_status = result_data.get("status")
            if crawl_status == "completed":
                pages: list[str] = []
                for item in result_data.get("data", []):
                    content = item.get("markdown") or item.get("content") or ""
                    if content.strip():
                        pages.append(content)
                return pages, reported_credits(result_data)
            if crawl_status in ("failed", "cancelled"):
                raise UrlIngestFailedError(f"Firecrawl crawl ended as {crawl_status!r}")
            if time.monotonic() + CRAWL_POLL_INTERVAL_S >= deadline:
                raise UrlIngestTimeoutError(
                    f"Firecrawl crawl not completed within {CRAWL_DEADLINE_S:.0f}s"
                )
            time.sleep(CRAWL_POLL_INTERVAL_S)


def _ingest_url(
    url: str,
    cfg: IngestConfig,
    *,
    platform: PlatformOnboardingCeiling | None = None,
    then_usd: float = 0.0,
) -> str:
    """Crawl a URL via the Firecrawl REST API and return the combined markdown.

    Refuses without FIRECRAWL_API_KEY, and BEFORE the paid crawl (§R2) unless the month's onboarding
    budget covers the crawl's maximum plus ``then_usd``, the least the caller's next paid step needs
    (the onboarding extraction's floor). A hosted crawl is also held to the platform-wide ceiling
    through ``platform`` (BL-R19 part 2), reserved before the call and settled after it.
    """
    if not cfg.firecrawl_api_key:
        raise UrlIngestUnavailableError(
            "URL ingestion requires FIRECRAWL_API_KEY — set it in Doppler or .env"
        )

    # §R2: an unset cap refuses too; and a crawl its extraction could not afford is not started.
    if require_onboarding_headroom(cfg, "crawl a URL") < (need := _held_usd() + then_usd):
        raise OnboardingCapReachedError(
            f"Onboarding cost cap: less than ${need:.4f} is left this month, which a crawl and the "
            "extraction after it need (GTM_ONBOARDING_CAP_USD)."
        )
    # Then the platform-wide ceiling, also before the call: the crawl's maximum is held until it settles.
    reservation = _reserve_platform_headroom(cfg, platform)

    headers = {
        "Authorization": f"Bearer {cfg.firecrawl_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "url": url,
        "limit": CRAWL_PAGE_LIMIT,
        "scrapeOptions": {"formats": ["markdown"]},
    }

    try:
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(FIRECRAWL_CRAWL_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = _json_body(resp)
    except httpx.HTTPStatusError as exc:
        # A 4xx is the provider declining the request itself, so no crawl was started: give the hold
        # back. A 5xx may come from a gateway after the crawl was accepted and charged (§R2).
        if 400 <= exc.response.status_code < 500:
            _settle_platform(platform, reservation, 0.0)
            detail = exc.response.text.strip() or f"status {exc.response.status_code}"
            raise UrlIngestInvalidUrlError(f"Firecrawl rejected URL {url!r}: {detail}") from exc
        _charge_held(cfg, platform, reservation)
        raise UrlIngestFailedError(
            f"Firecrawl crawl failed with status {exc.response.status_code}"
        ) from exc
    except httpx.RequestError as exc:
        _charge_held(cfg, platform, reservation)
        raise UrlIngestFailedError(f"Firecrawl connection failed: {exc}") from exc
    except UrlIngestFailedError:  # a 2xx whose body is not JSON: the crawl may have been accepted
        _charge_held(cfg, platform, reservation)
        raise

    from gtm_core.capture_cost import reported_credits
    from gtm_core.credit_rates import firecrawl_credits_to_usd

    crawl_id = data.get("id")
    if crawl_id:
        try:
            pages, reported = _poll_crawl(crawl_id, headers)
        except (UrlIngestFailedError, UrlIngestTimeoutError):
            # The crawl started, so pages may already be charged.
            _charge_held(cfg, platform, reservation)
            raise
    else:
        reported = reported_credits(data)
        pages = []
        content = data.get("markdown") or data.get("content") or ""
        if content.strip():
            pages.append(content)

    credits = reported if reported is not None else max(1, len(pages))
    record_onboarding_spend(
        cfg,
        "onboard.crawl",
        firecrawl_credits_to_usd(credits),
        estimated=reported is None,
    )
    _settle_platform(platform, reservation, firecrawl_credits_to_usd(credits))
    return "\n\n---\n\n".join(pages)


#: Default timeout for direct onboarding extraction (PRD-075 R3). A full company card is
#: thousands of output tokens in one unstreamed response, so it needs minutes (issue #1033).
ONBOARD_EXTRACT_MAX_TIMEOUT_S = 300.0

#: Default output ceiling for that call. 4096 cut every real website off mid-JSON (issue #1033);
#: 20000 is about as far as a response that is not streamed should go. Sonnet 5.5 counts about 30%
#: more tokens for the same text than 4.6 did, and its thinking comes out of this too.
ONBOARD_EXTRACT_MAX_TOKENS = 20000


class DirectAnswerUnreadableError(RuntimeError):
    """A 2xx arrived but the answer could not be read. The call is billed, so never repeat it."""


class DirectExtraction(NamedTuple):
    """One answer from the direct call. ``stop_reason`` says whether ``text`` is the whole of it."""

    text: str
    cost_usd: float
    stop_reason: str | None
    output_tokens: int


async def direct_brain_extract(
    prompt: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    system: str | None = None,
    timeout: float = ONBOARD_EXTRACT_MAX_TIMEOUT_S,
    max_tokens: int = ONBOARD_EXTRACT_MAX_TOKENS,
) -> DirectExtraction:
    """Execute direct Anthropic Messages API call with ephemeral prompt caching (PRD R3)."""
    spec = resolve_model("brain_plan")
    key = api_key or os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is missing for direct extraction")

    target_model = model or spec.model
    url = f"{anthropic_base_url(spec)}/v1/messages"

    headers = {
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "prompt-caching-2024-07-31",
        "content-type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": target_model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if spec.supports_effort:
        # A 5.x model thinks at high effort by default; low stays near the no-thinking original.
        payload["output_config"] = {"effort": "low"}
    if system:
        payload["system"] = [
            {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
        ]

    answered = False
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                resp.raise_for_status()
                answered = True  # billed from here on, whatever happens to the body
                await resp.aread()
        body = resp.json()
        usage = body["usage"]
        output_tokens = usage["output_tokens"]  # no usage, no known cost: unreadable
        blocks = [b["text"] for b in body.get("content", []) if b.get("type") == "text"]
        cost = compute_turn_cost_usd(usage, target_model)
        return DirectExtraction(
            "".join(blocks).strip(), cost, body.get("stop_reason"), output_tokens
        )
    except (httpx.ReadTimeout, httpx.WriteTimeout) as exc:
        # Not a TimeoutError, and its message says "timed out": the caller must not miss it.
        # A connect or pool timeout sent nothing, so it stays an ordinary failure (no charge).
        raise TimeoutError("direct extraction timeout") from exc
    except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError) as exc:
        if not answered:
            raise
        raise DirectAnswerUnreadableError(type(exc).__name__) from exc
