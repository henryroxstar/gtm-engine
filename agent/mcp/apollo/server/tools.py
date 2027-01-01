"""The seven Apollo MCP tools (FastMCP registrations) and their request builders.

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1); tool bodies, docstrings and
refusal strings are unchanged. ``_meter`` is reached through the ``metering`` module so
a test patch on that module intercepts every metered call.
"""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from . import metering
from .metering import _cap_guard
from .shapes import (
    _is_placeholder_email,
    _shape_company,
    _shape_company_search,
    _shape_person,
    _shape_person_search,
)
from .transport import _get, _person_enrich_params, _post, _query_params, _require_key, _usage
from .wiring import (
    _API_KEY_ENV,
    _BULK_MAX,
    _DEFAULT_PAGE_SIZE,
    _JOB_POSTINGS_MAX_PAGE_SIZE,
    _PRICING,
    _SEARCH_MAX_PAGE,
    _SEARCH_MAX_PAGE_SIZE,
)

__all__ = [
    "_clamp_page",
    "_clamp_page_size",
    "apollo_bulk_person_enrich",
    "apollo_company_enrich",
    "apollo_company_search",
    "apollo_job_postings",
    "apollo_person_enrich",
    "apollo_person_search",
    "apollo_usage",
    "mcp",
]

mcp = FastMCP("apollo")


@mcp.tool()
async def apollo_usage() -> str:
    """Confirm Apollo connectivity and report the ledger-computed remaining credit
    allowance. FREE — call this first, every run, before any other Apollo tool.

    Unlike RocketReach's ``account`` tool, Apollo's REST API does not publish a
    live credit-balance endpoint — the "remaining credits" figure here is this
    worker's own count against ``APOLLO_MONTHLY_CREDIT_CAP``, not Apollo's own
    number. Treat it as a floor, not a live truth.

    Returns a JSON string ``{is_logged_in, monthly_credit_cap,
    credits_remaining_this_month, note}``. On failure (missing key, network error)
    returns an ``[apollo-error] …`` string — treat Apollo as disconnected this run.
    """
    return await _usage()


# --- apollo_person_search (free) ------------------------------------------------- #


def _clamp_page_size(per_page: int, maximum: int = _SEARCH_MAX_PAGE_SIZE) -> int:
    return max(1, min(int(per_page or _DEFAULT_PAGE_SIZE), maximum))


def _clamp_page(page: int) -> int:
    """Clamp to Apollo's 500-page display ceiling. Past it the API returns nothing —
    which on company search would still cost a credit per call."""
    return max(1, min(int(page or 1), _SEARCH_MAX_PAGE))


@mcp.tool()
async def apollo_person_search(query: dict, page: int = 1, per_page: int = 25) -> str:
    """Search Apollo's 240M-contact database by facets — FREE (never spends a credit).

    ``query`` maps Apollo's People API Search filter names → value or list of
    values, forwarded as-is (unknown keys pass through — the API owns the
    taxonomy). Common filters: ``person_titles`` (list), ``person_seniorities``
    (list), ``person_locations`` (list), ``q_keywords``, ``organization_locations``
    (list), ``q_organization_domains_list`` (list), ``organization_num_employees_ranges``
    (list of "min,max" strings), ``contact_email_status`` (list).

    **Apollo obfuscates search results** — you get ``first_name`` plus a masked
    ``last_name_obfuscated`` (e.g. ``"Do***e"``), the title, the org name, and
    availability flags: ``has_email`` (a boolean) and ``has_direct_phone`` (the
    STRING ``"Yes"``/``"No"``, not a boolean — compare it as a string). There is
    **no** real surname, email, phone, LinkedIn URL, or company domain here. The
    intended flow is: search to judge fit and collect the Apollo ``id``, then pass
    that ``id`` to :func:`apollo_person_enrich` (the metered call) to resolve the
    actual person. Use ``has_email`` to avoid spending a credit on someone Apollo
    has no email for.

    Apollo documents this endpoint as requiring a **master** API key; a non-master
    key may get a 403 even though other tools here work.

    Returns a JSON string ``{count, total, page, per_page, people[]}``; each person
    is ``{id, first_name, last_name_obfuscated, title, organization_name,
    has_email, has_direct_phone}``. On failure returns an ``[apollo-error] …``
    string — fall back to RocketReach search or Vibe events.
    """
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot search."
    if not isinstance(query, dict) or not query:
        return "[apollo-error] `query` must contain at least one Apollo People API Search filter."
    payload = {**query, "page": _clamp_page(page), "per_page": _clamp_page_size(per_page)}
    body, err = await _post("/mixed_people/api_search", payload, key, params=_query_params(payload))
    if err:
        return f"[apollo-error] {err}"
    body = body or {}
    people = body.get("people") or body.get("contacts") or []
    shaped = [_shape_person_search(p) for p in people if isinstance(p, dict)]
    # People search puts `total_entries` at the TOP LEVEL — unlike company search,
    # which nests it under `pagination`. Read both, top level first (verified
    # 2026-07-27 against the documented response examples for each endpoint).
    pagination = body.get("pagination") or {}
    return json.dumps(
        {
            "count": len(shaped),
            "total": body.get("total_entries", pagination.get("total_entries")),
            "page": pagination.get("page", page),
            "per_page": pagination.get("per_page", per_page),
            "people": shaped,
        },
        ensure_ascii=False,
    )


# --- apollo_person_enrich / apollo_bulk_person_enrich (metered) ----------------- #


@mcp.tool()
async def apollo_person_enrich(
    name: str = "",
    first_name: str = "",
    last_name: str = "",
    email: str = "",
    organization_name: str = "",
    domain: str = "",
    linkedin_url: str = "",
    id: str = "",  # noqa: A002 — Apollo's own field name; keep the API's vocabulary
) -> str:
    """Resolve ONE person's verified email via Apollo — the enrichment backstop
    used after both RocketReach and Vibe ``enrich-prospects`` have missed.

    Provide the strongest identifiers you have. ``id`` (an Apollo person id, as
    returned by :func:`apollo_person_search`) is the most reliable and is the
    intended way to chain search → enrich; otherwise ``linkedin_url`` alone, or
    ``name`` (or ``first_name``+``last_name``) + ``organization_name``/``domain``.
    Spends 1 credit ONLY when Apollo returns a match with an email (Apollo's own
    billing rule — a miss costs nothing). **Never reveals a phone number** — see the
    module docstring; the phone-reveal path needs an inbound webhook this deployment
    doesn't expose.

    Returns a JSON string: ``{id, name, title, email, email_status, linkedin_url,
    organization_name, organization_domain, phones}`` (``phones`` is always empty
    from this tool). On any failure, or when Apollo returns no email, returns an
    ``[apollo-error] …`` string — mark the contact **unverified** from public web;
    this is the last paid source in the waterfall.
    """
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot resolve contacts."
    params = _person_enrich_params(
        name, first_name, last_name, email, organization_name, domain, linkedin_url, id
    )
    if len(params) <= 1:  # only reveal_phone_number present ⇒ no real identifier given
        return (
            "[apollo-error] no identifying fields (need an Apollo id, linkedin_url, "
            "name/first+last name with organization_name or domain, or email)."
        )
    refusal = _PRICING.guard("apollo_person_enrich") or _cap_guard(1)
    if refusal:
        return refusal
    body, err = await _post(
        "/people/match",
        params,
        key,
        # The spec declares every identifier as a query param and no request body here.
        # The reveal flags ride along in the same encoding, so they cannot be dropped.
        params=_query_params(
            {**params, "reveal_personal_emails": False, "reveal_phone_number": False}
        ),
    )
    if err:
        return f"[apollo-error] {err}"
    person = (body or {}).get("person") or body or {}
    shaped = _shape_person(person)
    if not shaped.get("email"):
        if _is_placeholder_email(person.get("email")):
            # Distinguish "Apollo has no email" from "Apollo has one but it isn't unlocked
            # for this team" — same outcome for the waterfall, but very different fix.
            return (
                "[apollo-error] Apollo returned a locked placeholder instead of an email "
                "(the record is not unlocked for this team). Treat as unresolved and fall "
                "through to the web path — do NOT use the placeholder address."
            )
        return "[apollo-error] no email match found for this person"
    metering._meter(1, "person_enrich")
    return json.dumps(shaped, ensure_ascii=False)


@mcp.tool()
async def apollo_bulk_person_enrich(people: list[dict]) -> str:
    """Resolve verified emails for up to 10 FINALISTS in one call (Apollo's
    documented batch cap).

    Each item is a dict with the same fields as :func:`apollo_person_enrich`
    (``id`` — an Apollo person id from :func:`apollo_person_search`, the strongest
    identifier — or ``linkedin_url``, or ``name``/``first_name``+``last_name`` with
    ``organization_name``/``domain``, or ``email``). Spend this only on scored finalists both
    RocketReach and Vibe already missed — never on candidates. 1 credit per
    person Apollo actually matches with an email (misses are free). Phone reveal
    is never requested — see the module docstring.

    **Rate limit — much tighter than the other endpoints:** Apollo allows only
    **100 bulk_match calls/hour and 20/minute** (vs 600/hour for person search and
    single match). Batch finalists into one call rather than looping singles.

    Returns a JSON string ``{resolved, count, credits_consumed, requested,
    missing_records, query_mapping_reliable, results[]}``. Each result is the same
    shape as :func:`apollo_person_enrich`, or ``{error, query}`` for a miss.
    ``credits_consumed`` is **Apollo's own figure** (it can exceed ``resolved``: a
    record can consume a credit for demographics while returning no email). When
    ``query_mapping_reliable`` is false, Apollo returned a different number of
    matches than queries, so a miss's ``query`` is null rather than guessed. If the
    key is unset, over the batch cap, or over the remaining allowance, returns an
    ``[apollo-error]``/``[apollo-cap] …`` string.
    """
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot resolve contacts."
    if not isinstance(people, list) or not people:
        return "[apollo-error] `people` must be a non-empty list of identifier dicts."
    if len(people) > _BULK_MAX:
        return (
            f"[apollo-error] {len(people)} queries exceeds Apollo's {_BULK_MAX}-person batch cap."
        )
    refusal = _PRICING.guard("apollo_bulk_person_enrich") or _cap_guard(len(people))
    if refusal:
        return refusal

    details = []
    for p in people:
        p = p if isinstance(p, dict) else {}
        details.append(
            _person_enrich_params(
                p.get("name", ""),
                p.get("first_name", ""),
                p.get("last_name", ""),
                p.get("email", ""),
                p.get("organization_name", ""),
                p.get("domain", ""),
                p.get("linkedin_url", ""),
                p.get("id", ""),
            )
        )
    body, err = await _post(
        "/people/bulk_match",
        {"details": details, "reveal_phone_number": False},
        key,
        # Apollo's canonical curl passes the reveal flags as QUERY params, not body
        # fields. Sending both makes the never-reveal-a-phone guarantee explicit on
        # whichever one the API actually reads, rather than relying on its default.
        params={"reveal_personal_emails": "false", "reveal_phone_number": "false"},
    )
    if err:
        return f"[apollo-error] {err}"
    body = body or {}
    matches = body.get("matches") or []
    # Apollo returns `matches` positionally aligned with `details` ONLY when it echoes
    # an entry per request. When it drops unmatched records the lengths diverge and
    # index-mapping a match back to its query would mislabel contacts — so only claim
    # the mapping when the lengths agree.
    aligned = len(matches) == len(details)
    results = []
    resolved = 0
    for i, m in enumerate(matches):
        shaped = _shape_person(m if isinstance(m, dict) else {})
        if shaped.get("email"):
            resolved += 1
            results.append(shaped)
        else:
            results.append(
                {"error": "no email match found", "query": details[i] if aligned else None}
            )
    # Apollo reports exactly what it charged. Prefer it over our own count: a match
    # can consume a credit for demographics while returning no email, so counting
    # emails UNDER-meters real spend and lets the monthly cap drift silently.
    reported = body.get("credits_consumed")
    charged = reported if isinstance(reported, int) and reported >= 0 else resolved
    metering._meter(charged, "bulk_person_enrich")
    return json.dumps(
        {
            "resolved": resolved,
            "count": len(results),
            "credits_consumed": charged,
            # Apollo's own reconciliation counts — surfaced so the brain can tell
            # "Apollo dropped a record" apart from "Apollo matched but had no email".
            "requested": body.get("total_requested_enrichments"),
            "missing_records": body.get("missing_records"),
            "query_mapping_reliable": aligned,
            "results": results,
        },
        ensure_ascii=False,
    )


# --- apollo_company_search (metered — 1 credit/page, incl. buying-intent filters) #


@mcp.tool()
async def apollo_company_search(query: dict, page: int = 1, per_page: int = 25) -> str:
    """Search companies by facets, including Apollo's buying-intent filters — the
    third intent feed alongside Vibe/Bombora and RocketReach/Intentsify.

    ``query`` maps Apollo's Organization Search filter names → value or list of
    values, forwarded as-is (unknown keys pass through). Confirmed filters:
    ``organization_num_employees_ranges`` (list of "min,max"),
    ``organization_locations`` (list), ``q_organization_keyword_tags`` (list),
    ``q_organization_name``. **Buying-intent filter names are NOT publicly
    documented by Apollo** — this worker does not invent or validate them; pass
    whatever the operator has confirmed against a live account (Settings → Buying
    Intent → tracked topics must be configured first, or the filter is ignored
    and this returns the whole universe — the same footgun as RocketReach's
    `intent` facet before its tracked topics were set).

    **Metered: 1 credit per page/call, regardless of how many results come
    back** (Apollo bills this endpoint per call, not per match — unlike person
    enrichment). Gate this behind the Step 2 budget check; it is not free like
    ``apollo_person_search``.

    **Search returns thinner company records than enrichment does.** Each company is
    ``{id, name, domain, linkedin_url, founded_year, phone, intent_strength,
    show_intent, has_intent_signal_account}``. Apollo does **not** return
    ``industry``, employee count, or location on the search endpoint — those come
    only from :func:`apollo_company_enrich`. Don't call search expecting
    firmographics.

    ``intent_strength`` is the buying-intent payload and is ``null`` unless tracked
    topics are configured in Apollo's web UI — nulls mean **the feed is absent**, not
    that the accounts are cold.

    Returns a JSON string ``{count, total, page, per_page, companies[]}``. On failure
    returns an ``[apollo-error]``/``[apollo-cap] …`` string. Note this endpoint 403s
    on a free Apollo plan (paid-only) and is capped at 600 calls/hour.
    """
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot search."
    if not isinstance(query, dict) or not query:
        return "[apollo-error] `query` must contain at least one Organization Search filter."
    refusal = _PRICING.guard("apollo_company_search") or _cap_guard(1)
    if refusal:
        return refusal
    payload = {**query, "page": _clamp_page(page), "per_page": _clamp_page_size(per_page)}
    body, err = await _post("/mixed_companies/search", payload, key, params=_query_params(payload))
    if err:
        return f"[apollo-error] {err}"
    metering._meter(1, "company_search")  # billed per call per Apollo's docs, hit or miss
    companies = (body or {}).get("organizations") or (body or {}).get("accounts") or []
    shaped = [_shape_company_search(c) for c in companies if isinstance(c, dict)]
    pagination = (body or {}).get("pagination") or {}
    return json.dumps(
        {
            "count": len(shaped),
            "total": pagination.get("total_entries"),
            "page": pagination.get("page", page),
            "per_page": pagination.get("per_page", per_page),
            "companies": shaped,
        },
        ensure_ascii=False,
    )


# --- apollo_company_enrich (metered — 1 credit/successful call) ----------------- #


@mcp.tool()
async def apollo_company_enrich(
    domain: str = "", linkedin_url: str = "", name: str = "", website: str = ""
) -> str:
    """Enrich ONE company's firmographics via Apollo (industry, revenue, headcount,
    funding). Provide at least one of ``domain`` (preferred, no ``www.``/``@``),
    ``linkedin_url``, ``name``, or ``website`` — more improves match accuracy.

    Metered: 1 credit per successful call (Apollo's org-enrichment endpoint bills
    per call, same as company search — not conditional on match quality the way
    person enrichment is).

    Returns a JSON string ``{id, name, domain, industry, employees, location,
    linkedin_url, founded_year}``. On failure, or no match, returns an
    ``[apollo-error]``/``[apollo-cap] …`` string — fall back to Vibe
    ``enrich-business`` or public web.
    """
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot enrich companies."
    params = {"domain": domain, "linkedin_url": linkedin_url, "name": name, "website": website}
    params = {k: v for k, v in params.items() if v}
    if not params:
        return "[apollo-error] provide at least one of domain, linkedin_url, name, or website."
    refusal = _PRICING.guard("apollo_company_enrich") or _cap_guard(1)
    if refusal:
        return refusal
    body, err = await _get("/organizations/enrich", params, key)
    if err:
        return f"[apollo-error] {err}"
    org = (body or {}).get("organization") or body or {}
    if not org.get("id") and not org.get("name"):
        return "[apollo-error] no company match found"
    metering._meter(1, "company_enrich")
    return json.dumps(_shape_company(org), ensure_ascii=False)


# --- apollo_job_postings (metered — 1 credit/page) ------------------------------- #


@mcp.tool()
async def apollo_job_postings(organization_id: str, page: int = 1, per_page: int = 25) -> str:
    """List a company's open job postings — the hiring-signal trigger, alongside
    RocketReach's ``job_posting_signal`` facet.

    Requires ``organization_id`` (the Apollo org ID — from :func:`apollo_company_search`
    or :func:`apollo_company_enrich`'s ``id`` field, not a domain). Metered: 1
    credit per page/call, regardless of how many postings come back.

    **Because billing is per PAGE, raise ``per_page`` rather than paginating.** Apollo
    allows far bigger pages here than on search (documented up to 10,000 per page), so
    two pages of 25 cost twice what one page of 50 costs for the same postings. The
    default stays small to protect context; widen it deliberately when you need breadth.

    Returns a JSON string ``{count, page, per_page, job_postings[]}`` with
    whatever fields Apollo returns per posting (title, posted_at, url — pass
    through as-is, this tool does not reshape postings the way person/company
    results are shaped, since the schema here is less stable). On failure returns
    an ``[apollo-error]``/``[apollo-cap] …`` string.
    """
    key = _require_key()
    if not key:
        return f"[apollo-error] {_API_KEY_ENV} is not set — worker cannot fetch job postings."
    if not organization_id or not str(organization_id).strip():
        return "[apollo-error] `organization_id` is required (the Apollo org ID, not a domain)."
    refusal = _PRICING.guard("apollo_job_postings") or _cap_guard(1)
    if refusal:
        return refusal
    body, err = await _get(
        f"/organizations/{str(organization_id).strip()}/job_postings",
        {
            "page": max(1, int(page or 1)),
            "per_page": _clamp_page_size(per_page, _JOB_POSTINGS_MAX_PAGE_SIZE),
        },
        key,
    )
    if err:
        return f"[apollo-error] {err}"
    metering._meter(1, "job_postings")
    postings = (
        (body or {}).get("organization_job_postings") or (body or {}).get("job_postings") or []
    )
    pagination = (body or {}).get("pagination") or {}
    return json.dumps(
        {
            "count": len(postings),
            "page": pagination.get("page", page),
            "per_page": pagination.get("per_page", per_page),
            "job_postings": postings,
        },
        ensure_ascii=False,
    )
