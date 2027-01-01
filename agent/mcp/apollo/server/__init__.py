"""The Apollo worker MCP server (FastMCP, stdio).

A thin wrapper over the Apollo.io REST API for the ``prospect`` skill: person
search + enrichment (email), company search (incl. buying-intent filters) +
enrichment, and job-posting hiring signals. See the package docstring
(:mod:`agent.mcp.apollo`) for the boundary + quota model, and the
phone-reveal-is-unsupported rationale.

Cost metering at the code boundary (NIST AU-12; budget integrity): the worker writes
its OWN cost record to ``content/<profile>/costs.jsonl`` after each metered call —
the component that spends the finite unit records the spend. The owning profile is
passed in at spawn via ``GTM_PROFILE``; if it is absent or the ledger write fails,
metering is skipped silently — it must never break a call.

Robustness contract: every tool returns a string. On any failure it returns an
``[apollo-error] …`` string rather than raising — so the brain gets a tool result it
can react to (fall back to Vibe / public web), and the SDK ↔ MCP connection never
breaks.

PRD-101 PI-R4.1: the pre-split ``server.py`` monolith became this package; every
name it exposed is re-exported here, so ``from agent.mcp.apollo.server import X``
and ``python -m agent.mcp.apollo`` are unchanged.
"""

from __future__ import annotations

import httpx as httpx

from .metering import (
    _allowance_remaining as _allowance_remaining,
)
from .metering import (
    _cap_guard as _cap_guard,
)
from .metering import (
    _meter as _meter,
)
from .metering import (
    _monthly_credit_cap as _monthly_credit_cap,
)
from .shapes import (
    _PLACEHOLDER_EMAIL_MARKERS as _PLACEHOLDER_EMAIL_MARKERS,
)
from .shapes import (
    _is_placeholder_email as _is_placeholder_email,
)
from .shapes import (
    _real_email as _real_email,
)
from .shapes import (
    _shape_company as _shape_company,
)
from .shapes import (
    _shape_company_search as _shape_company_search,
)
from .shapes import (
    _shape_person as _shape_person,
)
from .shapes import (
    _shape_person_search as _shape_person_search,
)
from .tools import (
    _clamp_page as _clamp_page,
)
from .tools import (
    _clamp_page_size as _clamp_page_size,
)
from .tools import (
    apollo_bulk_person_enrich as apollo_bulk_person_enrich,
)
from .tools import (
    apollo_company_enrich as apollo_company_enrich,
)
from .tools import (
    apollo_company_search as apollo_company_search,
)
from .tools import (
    apollo_job_postings as apollo_job_postings,
)
from .tools import (
    apollo_person_enrich as apollo_person_enrich,
)
from .tools import (
    apollo_person_search as apollo_person_search,
)
from .tools import (
    apollo_usage as apollo_usage,
)
from .tools import (
    mcp as mcp,
)
from .transport import (
    _get as _get,
)
from .transport import (
    _get_url as _get_url,
)
from .transport import (
    _headers as _headers,
)
from .transport import (
    _person_enrich_params as _person_enrich_params,
)
from .transport import (
    _post as _post,
)
from .transport import (
    _query_params as _query_params,
)
from .transport import (
    _require_key as _require_key,
)
from .transport import (
    _usage as _usage,
)
from .wiring import (
    _API_KEY_ENV as _API_KEY_ENV,
)
from .wiring import (
    _APOLLO_AUTH_HEALTH_LEGACY_URL as _APOLLO_AUTH_HEALTH_LEGACY_URL,
)
from .wiring import (
    _BULK_MAX as _BULK_MAX,
)
from .wiring import (
    _DEFAULT_PAGE_SIZE as _DEFAULT_PAGE_SIZE,
)
from .wiring import (
    _HTTP_TIMEOUT_S as _HTTP_TIMEOUT_S,
)
from .wiring import (
    _JOB_POSTINGS_MAX_PAGE_SIZE as _JOB_POSTINGS_MAX_PAGE_SIZE,
)
from .wiring import (
    _MONTHLY_CREDIT_CAP_ENV as _MONTHLY_CREDIT_CAP_ENV,
)
from .wiring import (
    _PRICING as _PRICING,
)
from .wiring import (
    _SEARCH_MAX_PAGE as _SEARCH_MAX_PAGE,
)
from .wiring import (
    _SEARCH_MAX_PAGE_SIZE as _SEARCH_MAX_PAGE_SIZE,
)
from .wiring import (
    _USAGE_STATS_PATH as _USAGE_STATS_PATH,
)
from .wiring import (
    _USER_PROFILE_PATH as _USER_PROFILE_PATH,
)
from .wiring import (
    APOLLO_AUTH_HEALTH_URL as APOLLO_AUTH_HEALTH_URL,
)
from .wiring import (
    APOLLO_BASE_URL as APOLLO_BASE_URL,
)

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
    "_PLACEHOLDER_EMAIL_MARKERS",
    "_PRICING",
    "_SEARCH_MAX_PAGE",
    "_SEARCH_MAX_PAGE_SIZE",
    "_USAGE_STATS_PATH",
    "_USER_PROFILE_PATH",
    "_allowance_remaining",
    "_cap_guard",
    "_clamp_page",
    "_clamp_page_size",
    "_get",
    "_get_url",
    "_headers",
    "_is_placeholder_email",
    "_meter",
    "_monthly_credit_cap",
    "_person_enrich_params",
    "_post",
    "_query_params",
    "_real_email",
    "_require_key",
    "_shape_company",
    "_shape_company_search",
    "_shape_person",
    "_shape_person_search",
    "_usage",
    "apollo_bulk_person_enrich",
    "apollo_company_enrich",
    "apollo_company_search",
    "apollo_job_postings",
    "apollo_person_enrich",
    "apollo_person_search",
    "apollo_usage",
    "httpx",
    "mcp",
]
