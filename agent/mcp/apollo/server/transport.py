"""HTTP transport for the Apollo worker: headers, query encoding, GET/POST helpers,
and the free connectivity preflight (``_usage``).

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1). ``_usage`` reads the cap
helpers through the ``metering`` module so a patch there intercepts the preflight too.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

from . import metering
from .wiring import (
    _API_KEY_ENV,
    _APOLLO_AUTH_HEALTH_LEGACY_URL,
    _HTTP_TIMEOUT_S,
    _USAGE_STATS_PATH,
    _USER_PROFILE_PATH,
    APOLLO_AUTH_HEALTH_URL,
    APOLLO_BASE_URL,
)

__all__ = [
    "_get",
    "_get_url",
    "_headers",
    "_person_enrich_params",
    "_post",
    "_query_params",
    "_require_key",
    "_usage",
]


def _headers(key: str) -> dict[str, str]:
    return {"X-Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"}


def _query_params(payload: dict) -> list[tuple[str, str]]:
    """Encode a filter dict into Apollo's documented QUERY-parameter form.

    Apollo's published OpenAPI spec (``docs.apollo.io/openapi/apollo-rest-api.json``,
    read 2026-07-27) declares the search and match endpoints' filters as
    ``in: "query"`` with **suffixed names** — literally ``person_titles[]``,
    ``organization_num_employees_ranges[]``, ``revenue_range[min]`` — and declares no
    request body at all for ``/mixed_people/api_search``, ``/people/match`` and
    ``/mixed_companies/search`` (only ``/people/bulk_match`` has one).

    This worker previously sent those filters as a JSON body with bare keys
    (``person_titles``). Apollo's Rails backend does merge body params, which is why the
    body form is widely used and appears to work — but betting the filters on undocumented
    merge behaviour is how a search silently returns the *unfiltered universe*: free but
    useless for people search, and **1 credit for garbage** on company search. So we now
    emit the documented query form as well, and keep the body (identical values, so the
    two can never disagree whichever one Apollo reads).

    The suffix matters, not just the placement: Rails parses ``a[]=1&a[]=2`` into a list,
    but ``a=1&a=2`` into the single value ``2``. Sending an un-suffixed repeated key would
    silently narrow a multi-value filter to its last element.

    Accepts caller keys with or without the suffix, so the skill's documented vocabulary
    (``person_titles``) and Apollo's literal spelling (``person_titles[]``) both work.
    """
    out: list[tuple[str, str]] = []
    for key, value in (payload or {}).items():
        name = str(key)
        base = name[:-2] if name.endswith("[]") else name
        if isinstance(value, (list, tuple, set)):
            for item in value:
                if item is not None:
                    out.append((f"{base}[]", str(item)))
        elif isinstance(value, dict):
            # Range-style filters: revenue_range[min] / [max].
            for sub, sub_value in value.items():
                if sub_value is not None:
                    out.append((f"{base}[{sub}]", str(sub_value)))
        elif isinstance(value, bool):
            out.append((base, "true" if value else "false"))
        elif value is not None:
            out.append((base, str(value)))
    return out


async def _get_url(url: str, params: dict, key: str) -> tuple[dict | None, str | None]:
    """GET an ABSOLUTE url. Returns ``(body, None)`` on success or ``(None, error)``."""
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await client.get(url, params=params, headers=_headers(key))
            resp.raise_for_status()
            return resp.json(), None
    except httpx.HTTPStatusError as exc:
        return None, f"HTTP {exc.response.status_code}"
    except httpx.HTTPError as exc:
        return None, f"request failed: {type(exc).__name__}"
    except ValueError:
        return None, "non-JSON response"


async def _get(path: str, params: dict, key: str) -> tuple[dict | None, str | None]:
    """GET a path under ``APOLLO_BASE_URL`` (/api/v1). Note the auth health-check is
    NOT under that base — see :data:`APOLLO_AUTH_HEALTH_URL`."""
    return await _get_url(f"{APOLLO_BASE_URL}{path}", params, key)


async def _post(
    path: str,
    payload: dict,
    key: str,
    # Any stands in for httpx's open PrimitiveData union: list is invariant, so a narrower
    # value type here would reject both the dict and the (str, str) pairs callers pass.
    params: dict | list[tuple[str, Any]] | None = None,
) -> tuple[dict | None, str | None]:
    """POST helper. Returns ``(body, None)`` on success or ``(None, error)``.

    ``params`` appends a query string — Apollo documents the enrichment reveal flags
    as query parameters even though the identifying fields go in the body."""
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await client.post(
                f"{APOLLO_BASE_URL}{path}", json=payload, params=params, headers=_headers(key)
            )
            resp.raise_for_status()
            return resp.json(), None
    except httpx.HTTPStatusError as exc:
        return None, f"HTTP {exc.response.status_code}"
    except httpx.HTTPError as exc:
        return None, f"request failed: {type(exc).__name__}"
    except ValueError:
        return None, "non-JSON response"


def _require_key() -> str | None:
    return os.environ.get(_API_KEY_ENV)


# --- apollo_usage (free — the connectivity + preflight tool) -------------------- #


async def _usage() -> str:
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot reach Apollo."
    # Primary check: the spec-documented, credit-free, non-master `/users/api_profile`.
    # Falls back to auth/health (documented base first, then the pre-migration path) only
    # on 404 — a 401/403 is a real auth answer about a real endpoint and must be reported,
    # not retried elsewhere, or a bad key would masquerade as a missing endpoint.
    body, err = await _get(_USER_PROFILE_PATH, {}, key)
    if err and err.startswith("HTTP 404"):
        for fallback in (APOLLO_AUTH_HEALTH_URL, _APOLLO_AUTH_HEALTH_LEGACY_URL):
            body, err = await _get_url(fallback, {}, key)
            if not err or not err.startswith("HTTP 404"):
                break
    if err:
        return f"[apollo-error] {err}"

    # Secondary, best-effort: the team's real per-endpoint rate limits. Free, but
    # master-key-only — a non-master key 401/403s here, which must NOT fail the
    # preflight (the key is demonstrably valid; it just lacks this one scope).
    rate_limits: dict | str
    stats_body, stats_err = await _post(_USAGE_STATS_PATH, {}, key)
    if stats_err:
        rate_limits = f"unavailable ({stats_err} — this endpoint needs a master API key)"
    else:
        rate_limits = (stats_body or {}).get("usage_stats") or stats_body or {}

    return json.dumps(
        {
            # `/users/api_profile` answers with account/team fields; auth/health answers
            # with `is_logged_in`. Reaching either at all is the connectivity signal.
            "is_logged_in": (body or {}).get(
                "is_logged_in", bool(body) if body is not None else None
            ),
            "monthly_credit_cap": metering._monthly_credit_cap(),
            "credits_remaining_this_month": metering._allowance_remaining(),
            "rate_limits": rate_limits,
            "note": (
                "Apollo's REST API exposes no CREDIT-balance endpoint, so "
                "credits_remaining_this_month is computed from this worker's own cost "
                "ledger against APOLLO_MONTHLY_CREDIT_CAP — a floor, not Apollo's own "
                "number; null means the cap is unset (uncapped). `rate_limits` IS live "
                "from Apollo (per-endpoint day/hour/minute limit + consumed + left_over) "
                "when the key is a master key, and reports why it's absent otherwise."
            ),
        },
        ensure_ascii=False,
    )


def _person_enrich_params(
    name: str = "",
    first_name: str = "",
    last_name: str = "",
    email: str = "",
    organization_name: str = "",
    domain: str = "",
    linkedin_url: str = "",
    id: str = "",  # noqa: A002
) -> dict:
    """Build a people/match (or bulk_match ``details[]``) entry from whatever
    identifiers are present. Blanks are dropped; ``reveal_phone_number`` is always
    present and always ``False``."""
    out: dict[str, str | bool] = {
        k: v
        for k, v in {
            "id": id,  # Apollo's own person id — the strongest identifier, and what
            #             apollo_person_search returns for chaining into enrichment.
            "name": name,
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "organization_name": organization_name,
            "domain": domain,
            "linkedin_url": linkedin_url,
        }.items()
        if v
    }
    # Hardcoded, never parameterized — see module docstring "Phone reveal is
    # deliberately unsupported". Never set true: it requires an inbound webhook_url
    # this deployment cannot receive, and costs 8 extra credits per match.
    out["reveal_phone_number"] = False
    return out
