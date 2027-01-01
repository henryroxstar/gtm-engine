"""Apollo endpoint wiring: base URLs, documented paths, page caps, and the registry price.

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1); the constants and their
spec-provenance comments are unchanged.
"""

from __future__ import annotations

import os

from gtm_core.provider_registry import Pricing

__all__ = [
    "APOLLO_AUTH_HEALTH_URL",
    "APOLLO_BASE_URL",
    "_API_KEY_ENV",
    "_APOLLO_AUTH_HEALTH_LEGACY_URL",
    "_BULK_MAX",
    "_DEFAULT_PAGE_SIZE",
    "_HTTP_TIMEOUT_S",
    "_JOB_POSTINGS_MAX_PAGE_SIZE",
    "_MONTHLY_CREDIT_CAP_ENV",
    "_PRICING",
    "_SEARCH_MAX_PAGE",
    "_SEARCH_MAX_PAGE_SIZE",
    "_USAGE_STATS_PATH",
    "_USER_PROFILE_PATH",
]

# --- Apollo wiring -------------------------------------------------------------- #
# Every endpoint path, parameter placement, and response top-level key here is checked
# against Apollo's PUBLISHED OpenAPI spec — https://docs.apollo.io/openapi/apollo-rest-api.json
# (3.1.0, 71 paths, server `https://api.apollo.io/api/v1`), read 2026-07-27. Prefer that
# artifact over the rendered reference pages when the two disagree: three separate rounds of
# defects in this module came from interpreting docs prose, and the spec is the thing Apollo
# regenerates on every docs publish.
#
# Confirmed from the spec: POST /mixed_people/api_search, POST /people/match (response
# `{request_id, person}`), POST /people/bulk_match (the only one with a requestBody),
# POST /mixed_companies/search, GET /organizations/enrich (response `{organization}`),
# GET /organizations/{organization_id}/job_postings, POST /usage_stats/api_usage_stats.
#
# Auth is the ``X-Api-Key`` header. Base URL is overridable for tests/misconfiguration
# recovery — no secret in this module (the key is read at call time).
APOLLO_BASE_URL = os.getenv("APOLLO_BASE_URL", "https://api.apollo.io/api/v1").rstrip("/")
_API_KEY_ENV = "APOLLO_API_KEY"
_HTTP_TIMEOUT_S = 30.0

# The auth health-check. Apollo's CURRENT authentication reference gives the canonical curl as
# `--url 'https://api.apollo.io/api/v1/auth/health'` — i.e. it IS under the /api/v1 base, like
# every other endpoint here (re-verified 2026-07-27 against the live page). Older Apollo docs used
# the pre-migration `https://api.apollo.io/v1/auth/health`, which some third-party guides still
# repeat; that legacy form is kept below purely as a fallback.
#
# This matters more than it looks: the preflight is what decides "is Apollo connected this run?",
# so a 404 here reports a perfectly valid key as a dead connector and silently drops Apollo out of
# the waterfall. Because the two forms are one path segment apart and the docs have carried both,
# we try the documented one and fall back rather than betting the preflight on a single reading.
APOLLO_AUTH_HEALTH_URL = os.getenv("APOLLO_AUTH_HEALTH_URL", f"{APOLLO_BASE_URL}/auth/health")
_APOLLO_AUTH_HEALTH_LEGACY_URL = "https://api.apollo.io/v1/auth/health"

# …and the reason the preflight no longer LEADS with auth/health: that path does not exist
# in Apollo's published OpenAPI spec at all (71 paths, zero auth/* or health/*). It is real
# — the authentication guide's curl uses it — but it is undocumented-by-spec, which makes it
# the weakest thing to hang "is Apollo connected?" on. `/users/api_profile` IS in the spec,
# costs no credits, needs no master key, and is the same endpoint Apollo's own hosted MCP
# exposes as its profile/credit preflight tool. So: profile first, health as the fallback.
_USER_PROFILE_PATH = "/users/api_profile"

# Free (0-credit) team rate-limit/usage report. POST, and documented as requiring a MASTER api
# key — a non-master key gets 401/403, which `_usage` tolerates rather than failing the preflight.
_USAGE_STATS_PATH = "/usage_stats/api_usage_stats"

# Apollo's documented cap: "You can enrich up to 10 people per request."
_BULK_MAX = 10

# Apollo search pages support up to 100 results/page (vs RocketReach's 25) — but we
# keep the same "keep pages compact, let the brain paginate" philosophy.
# People/company search cap out at a 50,000-record display limit — "100 records per page,
# up to 500 pages" (OpenAPI spec endpoint descriptions). Paging past 500 returns nothing, so
# a deep-paging loop is wasted effort — and on company search, which bills per page, wasted
# CREDITS. Clamped rather than merely documented for that reason.
_SEARCH_MAX_PAGE_SIZE = 100
_SEARCH_MAX_PAGE = 500
_DEFAULT_PAGE_SIZE = 25

# Job postings bill **1 credit per page regardless of page size**, and Apollo allows far
# larger pages here than on search (documented "up to 10,000 results per page"). Clamping
# this to the search limit of 100 would make fetching a big employer's postings cost up to
# 100x more credits for identical data. The default stays small for context economy — the
# caller raises per_page deliberately when it wants breadth on one credit.
_JOB_POSTINGS_MAX_PAGE_SIZE = 10_000

# Credit price: gtm_core/provider_costs.toml ONLY (an env default of 0 once billed every credit
# $0.00), so an unpriced provider refuses. APOLLO_KEY_SOURCE = byok | house, set by the backend.
_PRICING = Pricing("apollo", "credit", "APOLLO_KEY_SOURCE", "[apollo-error]")

# Monthly CREDIT allowance (the finite unit — see _meter). Apollo credits are a flat plan
# allocation, so the registry price is an estimate and the plan's real limit is a COUNT. This is
# the count-based guard: a hard stop once the month's logged `units.credits`
# would exceed the plan's allowance. Injected via Doppler, mirroring PROFILE.md
# §"Connector plans & entitlements" (settings.connectors[].monthly_allowance).
# Unset/unparseable ⇒ uncapped (backwards compatible).
_MONTHLY_CREDIT_CAP_ENV = "APOLLO_MONTHLY_CREDIT_CAP"
