"""The RocketReach worker MCP server (FastMCP, stdio).

A thin wrapper over the RocketReach REST API for the ``prospect`` skill: person
lookup (resolve a named buyer into a verified email + direct phone — the metered
unit) plus credit-free person/company **search** (intent, news, job-posting, and
job-change signal facets — the skill's signal pre-flag pass and new-in-role check).
See the package docstring (:mod:`agent.mcp.rocketreach`) for the boundary + quota
model.

Cost metering at the code boundary (NIST AU-12; budget integrity): the worker writes
its OWN cost record to ``content/<profile>/costs.jsonl`` after each resolving call —
the component that spends the finite unit records the spend. The owning profile is
passed in at spawn via ``GTM_PROFILE``; if it is absent or the ledger write fails,
metering is skipped silently — it must never break a lookup.

Robustness contract: every tool returns a string. On any failure it returns a
``[rocketreach-error] …`` string rather than raising — so the brain gets a tool
result it can react to (fall back to Vibe / public web), and the SDK ↔ MCP
connection never breaks.
"""

from __future__ import annotations

import asyncio
import json
import os

import httpx
from mcp.server.fastmcp import FastMCP

from agent.mcp.rocketreach import resilience
from gtm_core.provider_registry import Pricing

# --- RocketReach wiring ------------------------------------------------------- #
# Endpoints confirmed against the RocketReach API docs (docs.rocketreach.co):
#   GET  {base}/person/lookup        — synchronous single-person resolve
#   GET  {base}/person/checkStatus   — poll while a lookup is still "searching"
#   POST {base}/person/search        — people search (facets incl. signal filters)
#   POST {base}/searchCompany        — company search (facets incl. signal filters)
# Auth is the ``Api-Key`` header. Base URL is overridable for tests, but defaults to
# the documented v2 host — no secret in this module (the key is read at call time).
ROCKETREACH_BASE_URL = os.getenv(
    "ROCKETREACH_BASE_URL", "https://api.rocketreach.co/api/v2"
).rstrip("/")
_API_KEY_ENV = "ROCKETREACH_API_KEY"
_HTTP_TIMEOUT_S = 30.0

# --- Universal search endpoint indirection (EXPERIMENTAL — off by default) ----- #
# RocketReach also exposes a "Universal" search API (POST /v1/search/person,
# POST /v1/search/company) with order_by=score ranking and page_size up to 100.
# Classic v2 remains the default (verified billing-clean); verify against a live
# Universal-enabled account before setting ROCKETREACH_SEARCH_API=universal.
_SEARCH_API_MODE = os.getenv("ROCKETREACH_SEARCH_API", "classic").strip().lower()
_UNIVERSAL_BASE_URL = os.getenv(
    "ROCKETREACH_UNIVERSAL_BASE_URL", "https://api.rocketreach.co/v1"
).rstrip("/")
_UNIVERSAL_SEARCH_PATH = {"person": "/search/person", "company": "/search/company"}
_CLASSIC_SEARCH_PATH = {"person": "/person/search", "company": "/searchCompany"}


def _search_url(kind: str) -> str:
    """Resolve the search endpoint URL for ``kind`` ('person' | 'company')."""
    if _SEARCH_API_MODE == "universal":
        return f"{_UNIVERSAL_BASE_URL}{_UNIVERSAL_SEARCH_PATH[kind]}"
    return f"{ROCKETREACH_BASE_URL}{_CLASSIC_SEARCH_PATH[kind]}"


# Provider-load policy (poll budget, fan-out cap, pacing, 429 + breaker) lives in
# `resilience.py` — one home for "how hard may we hit this provider".
_MAX_POLLS = resilience.MAX_POLLS
_POLL_INTERVAL_S = resilience.POLL_INTERVAL_S
_BULK_MAX = resilience.BULK_MAX

# Search page cap AND default: credit-free but rate-limited per hour, so one full page beats
# ten small ones; still capped because the brain reads every row. Paginate with ``start``.
_SEARCH_MAX_PAGE_SIZE = 25
# RocketReach serves no search result past this position.
_SEARCH_MAX_RESULTS = 10_000

# Lookup price: gtm_core/provider_costs.toml ONLY (an env default of 0 once billed every lookup
# $0.00), so an unpriced provider refuses. ROCKETREACH_KEY_SOURCE = byok | house, set by the backend.
_PRICING = Pricing("rocketreach", "lookup", "ROCKETREACH_KEY_SOURCE", "[rocketreach-error]")

# Monthly LOOKUP allowance (the finite unit — see _meter). RocketReach is a flat subscription, so
# the registry price is an estimate and the plan's real limit is a COUNT. This is the count-based
# guard: a hard stop once the month's logged `units.lookups` would exceed the
# plan's allowance. Injected via Doppler, mirroring PROFILE.md §"Connector plans & entitlements"
# (settings.connectors[].monthly_allowance). Unset/unparseable ⇒ uncapped (backwards compatible).
_MONTHLY_LOOKUP_CAP_ENV = "ROCKETREACH_MONTHLY_LOOKUP_CAP"


def _monthly_lookup_cap() -> int | None:
    """The configured monthly lookup allowance, or ``None`` when uncapped/misconfigured."""
    raw = (os.getenv(_MONTHLY_LOOKUP_CAP_ENV) or "").strip()
    if not raw:
        return None
    try:
        cap = int(raw)
    except ValueError:
        return None
    return cap if cap > 0 else None


def _allowance_remaining() -> int | None:
    """Lookups remaining under this month's allowance, or ``None`` when uncapped.

    The VPS / a tenant's own account keep the legacy reading (unset ⇒ uncapped; a ledger read error
    fails OPEN, the ``_BULK_MAX`` cap and the flat plan bounding the blast radius). A tenant on the
    pooled house key (``ROCKETREACH_KEY_SOURCE=house``) is the opposite: the cap is its workspace's
    allocated share, and no share / no usable cap / an unreadable ledger leaves NOTHING remaining
    (MM4) — see :meth:`gtm_core.provider_registry.Pricing.allowance_remaining`. A value ``<= 0`` is
    a refusal.
    """
    return _PRICING.allowance_remaining(
        cap_env=_MONTHLY_LOOKUP_CAP_ENV, tool="rocketreach", unit_key="lookups"
    )


mcp = FastMCP("rocketreach")


def _headers(key: str) -> dict[str, str]:
    return {"Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"}


def _shape(person: dict) -> dict:
    """Reduce a RocketReach person object to the fields the brain actually uses.

    Defensive by construction — RocketReach's payload shape varies by plan and match
    quality, so every field is pulled with ``.get`` and tolerated absent.
    """
    emails = person.get("emails") or []
    # Each email is typically {email, smtp_valid, grade, type}; keep the useful bits.
    clean_emails = [
        {
            "email": e.get("email"),
            "type": e.get("type"),
            "grade": e.get("grade"),
            "smtp_valid": e.get("smtp_valid"),
        }
        for e in emails
        if isinstance(e, dict) and e.get("email")
    ]
    phones = person.get("phones") or []
    clean_phones = [(p.get("number") if isinstance(p, dict) else p) for p in phones]
    clean_phones = [p for p in clean_phones if p]
    return {
        "id": person.get("id"),
        "name": person.get("name"),
        "current_title": person.get("current_title"),
        "current_employer": person.get("current_employer"),
        "linkedin_url": person.get("linkedin_url"),
        "location": person.get("location"),
        "recommended_email": person.get("recommended_email") or person.get("current_work_email"),
        "emails": clean_emails,
        "phones": clean_phones,
        "status": person.get("status"),
    }


def _meter(resolved: int) -> None:
    """Append a cost record for ``resolved`` lookups to the owning profile's ledger.

    Always records the LOOKUP COUNT (the finite unit); the dollars are the registry price x count, or 0
    on a tenant's own key. A failure to record never breaks a lookup or the MCP connection — but on the
    POOLED house key it stops every further paid call (:meth:`Pricing.record_meter_failure`): an
    unrecorded lookup is neither billed nor counted against the workspace's share. The VPS and a tenant
    on their own account keep the plain swallow.
    """
    if resolved <= 0:
        return
    try:
        profile = (os.getenv("GTM_PROFILE") or "").strip()
        if not profile:
            raise RuntimeError("no GTM_PROFILE: nowhere to record the lookup")
        from agent.config import Config
        from agent.ledgers import Ledgers

        Ledgers(Config.from_env(), profile).append_cost(
            {
                "tool": "rocketreach",
                "op": "person_lookup",
                "units": {"lookups": resolved},
                "cost_usd": round(resolved * _PRICING.usd_per_unit(), 6),
            }
        )
    except Exception:  # noqa: BLE001 — a failed record never breaks a lookup; see the docstring
        _PRICING.record_meter_failure("rocketreach_meter")


async def _lookup_one(client: httpx.AsyncClient, key: str, query: dict) -> dict:
    """Resolve one person. Returns a shaped dict, or a dict with an ``error`` key.

    Never raises: HTTP/parse failures map to ``{"error": "…", "query": …}`` so the
    caller can aggregate and the brain still gets a usable result.
    """
    # Only forward the identifying params RocketReach accepts; drop blanks.
    params = {
        k: str(v).strip()
        for k, v in {
            "name": query.get("name"),
            "current_employer": query.get("current_employer") or query.get("company"),
            "title": query.get("title"),
            "linkedin_url": query.get("linkedin_url"),
            "email": query.get("email"),
            "id": query.get("id"),
        }.items()
        if v and str(v).strip()
    }
    if not params:
        return {"error": "no identifying fields (need name+company, linkedin_url, email, or id)"}

    try:
        url = f"{ROCKETREACH_BASE_URL}/person/lookup"
        resp = await resilience.request(client, "GET", url, params=params, headers=_headers(key))
        resp.raise_for_status()
        body = resp.json()
    except resilience.ProviderUnavailable as exc:
        return {"error": str(exc), "query": params}  # rate-limited / circuit-open, said plainly
    except httpx.HTTPStatusError as exc:
        return {"error": f"HTTP {exc.response.status_code}", "query": params}
    except httpx.HTTPError as exc:
        return {"error": f"request failed: {type(exc).__name__}", "query": params}
    except ValueError:
        return {"error": "non-JSON response", "query": params}

    status = (body.get("status") or "").lower()
    pid = body.get("id")
    # Poll while the record is still resolving.
    polls = 0
    while status in ("searching", "progress", "waiting") and pid and polls < _MAX_POLLS:
        await asyncio.sleep(_POLL_INTERVAL_S)
        polls += 1
        try:
            # GET /person/checkStatus, query param `ids` is documented as array-of-int
            # (verified against RocketReach's OpenAPI spec) — pass a list so httpx emits
            # the standard repeated-key array form (`?ids=<id>`) rather than a bare
            # scalar, matching the documented contract exactly even though a single
            # scalar happens to work on most REST frameworks' lenient parsers.
            cs_url = f"{ROCKETREACH_BASE_URL}/person/checkStatus"
            cs = await resilience.request(
                client, "GET", cs_url, params={"ids": [pid]}, headers=_headers(key)
            )
            cs.raise_for_status()
            rows = cs.json()
        except (httpx.HTTPError, ValueError):
            break
        # checkStatus returns a list of person objects.
        match = next(
            (r for r in rows if isinstance(r, dict) and r.get("id") == pid),
            rows[0] if isinstance(rows, list) and rows else None,
        )
        if isinstance(match, dict):
            body = match
            status = (body.get("status") or "").lower()

    if status in ("searching", "progress", "waiting"):
        return {"error": "still resolving after poll budget", "query": params}
    return _shape(body)


async def _lookup(query: dict) -> str:
    key = os.environ.get(_API_KEY_ENV)
    if not key:
        return f"[rocketreach-error] {_API_KEY_ENV} is not set — worker cannot resolve contacts."
    if refusal := _PRICING.guard("rocketreach_lookup"):
        return refusal
    remaining = _allowance_remaining()
    if remaining is not None and remaining <= 0:
        cap = _monthly_lookup_cap()
        _PRICING.record_quota_denial("rocketreach_lookup", cap)
        return (
            f"[rocketreach-cap] monthly lookup allowance exhausted (~{cap} this month; used ≥{cap}). "
            "Person/company SEARCH remains free — do NOT retry lookups; report to the operator."
        )
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
        result = await _lookup_one(client, key, query)
    if "error" in result:
        return f"[rocketreach-error] {result['error']}"
    _meter(1 if result.get("emails") or result.get("phones") else 0)
    return json.dumps(result, ensure_ascii=False)


async def _bulk(people: list[dict]) -> str:
    key = os.environ.get(_API_KEY_ENV)
    if not key:
        return f"[rocketreach-error] {_API_KEY_ENV} is not set — worker cannot resolve contacts."
    if not isinstance(people, list) or not people:
        return "[rocketreach-error] `people` must be a non-empty list of {name, current_employer|linkedin_url}."
    if len(people) > _BULK_MAX:
        return f"[rocketreach-error] {len(people)} queries exceeds the {_BULK_MAX} finalist cap for one call."
    if refusal := _PRICING.guard("rocketreach_bulk_lookup"):
        return refusal
    remaining = _allowance_remaining()
    if remaining is not None and len(people) > remaining:
        # Reject rather than clamp: the brain must re-prioritize which finalists to spend the
        # remaining allowance on — a silent clamp would misreport which people were resolved.
        if remaining <= 0:
            _PRICING.record_quota_denial("rocketreach_bulk_lookup", _monthly_lookup_cap())
            return (
                "[rocketreach-cap] monthly lookup allowance exhausted — resolve no more this month. "
                "Person/company SEARCH remains free; report to the operator."
            )
        return (
            f"[rocketreach-cap] batch of {len(people)} exceeds remaining allowance ({remaining}); "
            f"resubmit ≤{remaining} highest-priority finalists."
        )

    if not resilience.available():
        return resilience.unavailable_message()
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
        # Bounded concurrency, paced starts, input order kept — see resilience.gather_paced.
        results: list[dict] = await resilience.gather_paced(
            people, lambda q: _lookup_one(client, key, q if isinstance(q, dict) else {})
        )
    # Meter only the records that actually returned contact info (a resolved lookup).
    resolved = sum(
        1 for r in results if not r.get("error") and (r.get("emails") or r.get("phones"))
    )
    _meter(resolved)
    return json.dumps(
        {"resolved": resolved, "count": len(results), "results": results}, ensure_ascii=False
    )


# --- Search (credit-free) ------------------------------------------------------ #
# Searches never consume lookups/exports (the finite unit — see _meter), so nothing
# in this section is metered: the prospect skill's signal pre-flag pass and
# new-in-role check must stay free to run on every candidate. Facet values are
# lists of strings; signal facets take "Value::window" strings
# (e.g. "Funding::three_months").


def _normalize_query(query: dict) -> dict:
    """Coerce a facet dict to RocketReach's search shape: list-of-string values.

    Scalars are wrapped, blanks and Nones dropped. Facet NAMES pass through
    untouched — the API owns the taxonomy, so a new facet works without a worker
    change.
    """
    clean: dict[str, list[str]] = {}
    for facet, value in (query or {}).items():
        values = value if isinstance(value, list) else [value]
        vals = [str(v).strip() for v in values if v is not None and str(v).strip()]
        if vals:
            clean[str(facet).strip()] = vals
    return clean


def _shape_search_person(person: dict) -> dict:
    """Reduce a search profile to identity fields. Deliberately NO contact fields —
    search returns none; resolving a finalist's contact is the metered lookup."""
    location = person.get("location")
    if not location:
        location = ", ".join(p for p in (person.get("city"), person.get("region")) if p) or None
    return {
        "id": person.get("id"),
        "name": person.get("name"),
        "current_title": person.get("current_title"),
        "current_employer": person.get("current_employer"),
        "location": location,
        "linkedin_url": person.get("linkedin_url"),
    }


def _shape_search_company(company: dict) -> dict:
    """Reduce a company search hit to the fields the prospect skill records.

    Classic search documents ``email_domain`` / ``industry_str`` / ``region`` /
    ``country_code`` and no headcount (#1005); the plainer names stay as fallbacks.
    """
    region = company.get("region") or company.get("state")
    country = company.get("country") or company.get("country_code")
    location = ", ".join(p for p in (company.get("city"), region, country) if p) or None
    return {
        "id": company.get("id"),
        "name": company.get("name"),
        "domain": company.get("domain") or company.get("email_domain"),
        "industry": company.get("industry")
        or company.get("primary_industry")
        or company.get("industry_str"),
        "employees": company.get("employees") or company.get("num_employees"),
        "location": location,
        "linkedin_url": company.get("linkedin_url"),
    }


async def _search(
    kind: str,
    items_key: str,
    shaper,
    query: dict,
    start: int,
    page_size: int,
    order_by: str | None = None,
) -> str:
    """Shared search runner. Returns a JSON string or ``[rocketreach-error] …``.

    ``kind`` is 'person' or 'company' — resolved to classic v2 or Universal via
    ``_search_url`` depending on ``ROCKETREACH_SEARCH_API`` (classic by default;
    see the module-level note). Credit-free by contract — deliberately no
    ``_meter`` call here.
    """
    key = os.environ.get(_API_KEY_ENV)
    if not key:
        return f"[rocketreach-error] {_API_KEY_ENV} is not set — worker cannot search."
    q = _normalize_query(query if isinstance(query, dict) else {})
    if not q:
        return (
            "[rocketreach-error] `query` must contain at least one search facet "
            "(e.g. current_title, current_employer, company_intent, news_signal)."
        )
    payload = {
        "query": q,
        "start": max(1, int(start or 1)),
        "page_size": max(1, min(int(page_size or _SEARCH_MAX_PAGE_SIZE), _SEARCH_MAX_PAGE_SIZE)),
    }
    # Only Universal documents order_by; omitted entirely in classic mode (or when
    # unset) so the classic-mode payload shape is byte-identical to before this flag
    # existed — no behavior change for the default path.
    if order_by and _SEARCH_API_MODE == "universal":
        payload["order_by"] = order_by

    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await resilience.request(
                client, "POST", _search_url(kind), json=payload, headers=_headers(key)
            )
            resp.raise_for_status()
            body = resp.json()
    except resilience.ProviderUnavailable as exc:
        return str(exc)  # already operator-readable; says rate-limited vs circuit-open
    except httpx.HTTPStatusError as exc:
        return f"[rocketreach-error] HTTP {exc.response.status_code}"
    except httpx.HTTPError as exc:
        return f"[rocketreach-error] request failed: {type(exc).__name__}"
    except ValueError:
        return "[rocketreach-error] non-JSON response"

    # Tolerate both shapes seen in the docs: keyed ({"profiles": […]}) and bare list.
    items = body.get(items_key) if isinstance(body, dict) else body
    items = items or []
    shaped = [shaper(i) for i in items if isinstance(i, dict)]
    pagination = (body.get("pagination") if isinstance(body, dict) else None) or {}
    next_start = pagination.get("next")
    after = payload["start"] + payload["page_size"]
    if not pagination and len(items) >= payload["page_size"] and after <= _SEARCH_MAX_RESULTS:
        next_start = after  # a bare list has no pagination block; a full page may have a next
    return json.dumps(
        {
            "count": len(shaped),
            "total": pagination.get("total"),
            "next_start": next_start,
            items_key: shaped,
        },
        ensure_ascii=False,
    )


@mcp.tool()
async def rocketreach_lookup(
    name: str = "",
    current_employer: str = "",
    linkedin_url: str = "",
    title: str = "",
    email: str = "",
) -> str:
    """Resolve ONE person's verified email + direct phone via RocketReach.

    Provide the strongest identifiers you have — ``linkedin_url`` alone is the most
    reliable; otherwise ``name`` + ``current_employer``. Spends one metered lookup
    ("export") when a contact is found; records it to the profile cost ledger.

    Args:
        name: Full name of the buyer.
        current_employer: Their company (pairs with ``name``).
        linkedin_url: Their LinkedIn profile URL (best single identifier).
        title: Optional job title to disambiguate.
        email: A known email to enrich from, if you have one.

    Returns a JSON string: ``{id, name, current_title, current_employer,
    linkedin_url, recommended_email, emails[], phones[], status}``. RocketReach
    intent is company-level only (see ``rocketreach_company_search``'s ``intent``
    facet) — a person lookup never carries a buyer-intent field. On any failure
    returns a ``[rocketreach-error] …`` string — fall back to Vibe
    ``enrich-prospects`` or public web (mark the email unverified).
    """
    return await _lookup(
        {
            "name": name,
            "current_employer": current_employer,
            "linkedin_url": linkedin_url,
            "title": title,
            "email": email,
        }
    )


@mcp.tool()
async def rocketreach_bulk_lookup(people: list[dict]) -> str:
    """Resolve verified contacts for a small list of FINALISTS in one call.

    Each item is a query dict, e.g. ``{"name": "...", "current_employer": "..."}`` or
    ``{"linkedin_url": "..."}``. Spend an export only on scored finalists — never on
    candidates. Capped at 25 per call; a resolving lookup is metered per resolved
    person to the profile cost ledger.

    Returns a JSON string ``{resolved, count, results[]}`` where each result is the
    same shape as :func:`rocketreach_lookup` (or ``{error, query}`` for a miss). If
    the key is unset, returns a ``[rocketreach-error] …`` string.
    """
    return await _bulk(people)


@mcp.tool()
async def rocketreach_person_search(
    query: dict, start: int = 1, page_size: int = 25, order_by: str | None = None
) -> str:
    """Search people by facets — credit-free (never spends a lookup/export).

    ``query`` maps facet → value or list of values. Plain facets: ``name``,
    ``current_title``, ``current_employer``, ``management_levels``, ``department``,
    ``location``, ``company_domain``, ``company_size``, ``keyword``. Signal facets
    (values are ``"Value::window"`` strings): ``job_change_signal`` ("Company
    Change" or "Promotion"; windows one_week|one_month|three_months — the
    new-in-role check), ``company_news_signal`` (e.g. "Executive
    Hire::three_months", "Funding::three_months", "Vulnerability::six_months"),
    ``company_job_posting_signal`` (e.g. "Engineering Roles::three_months"), and
    ``company_intent`` (tracked Intentsify topic names). Unknown facets pass
    through — the API owns the taxonomy.

    ``order_by`` (``relevance`` | ``popularity`` | ``score``) is honoured only
    when ``ROCKETREACH_SEARCH_API=universal`` is set. Returns a JSON string
    ``{count, total, next_start, profiles[]}``; each profile is ``{id, name,
    current_title, current_employer, location, linkedin_url}`` — NO contact info
    (resolving a finalist's email/phone is :func:`rocketreach_lookup`, which spends
    the metered unit). On failure returns a ``[rocketreach-error] …`` string.
    """
    return await _search(
        "person", "profiles", _shape_search_person, query, start, page_size, order_by
    )


@mcp.tool()
async def rocketreach_company_search(
    query: dict, start: int = 1, page_size: int = 25, order_by: str | None = None
) -> str:
    """Search companies by facets — credit-free (never spends a lookup/export).

    ``query`` maps facet → value or list of values. Plain facets: ``name``,
    ``domain``, ``industry``, ``employees`` (operators: "1000+", "<5000",
    "100-500"), ``revenue``, ``location``, ``techstack``, ``keyword``. Signal
    facets (values are ``"Value::window"`` strings; windows
    one_week|one_month|three_months|six_months|one_year): ``news_signal``,
    ``job_posting_signal``, and ``intent``. Unknown facets pass through.

    Returns a JSON string ``{count, total, next_start, companies[]}``; each
    company is ``{id, name, domain, industry, employees, location, linkedin_url}``.
    ``employees`` is usually null (search returns no headcount; the ``employees`` facet
    holds the size) and ``domain`` can be the company's email domain.
    On failure returns a ``[rocketreach-error] …`` string.
    """
    return await _search(
        "company", "companies", _shape_search_company, query, start, page_size, order_by
    )


_ACCOUNT_SAFE_KEYS = (
    "id",
    "lookup_credit_balance",
    "plan",
    "credit_usage",
    "rate_limits",
)


@mcp.tool()
async def rocketreach_account() -> str:
    """Confirm RocketReach connectivity and return plan, credit balance, and rate limits.
    FREE (never spends a lookup) — call this in preflight and pass the JSON to
    ``gtm_core.preflight --limits '{"rocketreach": <response>}'``."""
    key = (os.getenv(_API_KEY_ENV) or "").strip()
    if not key:
        return f"[rocketreach-error] {_API_KEY_ENV} is not set"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await resilience.request(
                client, "GET", f"{ROCKETREACH_BASE_URL}/account", headers=_headers(key)
            )
            resp.raise_for_status()
            body = resp.json()
    except resilience.ProviderUnavailable as exc:
        return str(exc)
    except httpx.HTTPStatusError as exc:
        return f"[rocketreach-error] HTTP {exc.response.status_code}"
    except httpx.HTTPError as exc:
        return f"[rocketreach-error] request failed: {type(exc).__name__}"
    except ValueError:
        return "[rocketreach-error] non-JSON response"
    if not isinstance(body, dict):
        return "[rocketreach-error] unexpected account payload"
    return json.dumps({k: body[k] for k in _ACCOUNT_SAFE_KEYS if k in body}, ensure_ascii=False)
