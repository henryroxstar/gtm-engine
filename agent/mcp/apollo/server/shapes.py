"""Response shapers for the Apollo worker: person/company, search vs enrichment.

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1); the shapers and the
placeholder-email guard are unchanged.
"""

from __future__ import annotations

__all__ = [
    "_PLACEHOLDER_EMAIL_MARKERS",
    "_is_placeholder_email",
    "_real_email",
    "_shape_company",
    "_shape_company_search",
    "_shape_person",
    "_shape_person_search",
]

# Apollo does not always return a real address in the `email` field. When a person's email
# is not unlocked/revealed for your team, it returns the literal placeholder
# `email_not_unlocked@domain.com` (documented in Apollo's support material and reproduced
# widely by API users; it does NOT appear anywhere in the OpenAPI spec, which is exactly why
# it is easy to miss). Treating that string as a resolved address is the worst failure mode
# in this integration — every other bug here costs a MISSING contact that falls through to
# the web path, but this one manufactures a WRONG contact: a syntactically valid,
# undeliverable address that would pass the consolidator, land in ready-to-load.csv, and be
# enrollable in a sequence. Matched on the local part so any domain variant is caught.
_PLACEHOLDER_EMAIL_MARKERS = ("email_not_unlocked", "not_unlocked@", "email_not_found")


def _is_placeholder_email(email: str | None) -> bool:
    """True when Apollo returned a locked/placeholder token instead of a real address."""
    if not email:
        return False
    return any(marker in email.lower() for marker in _PLACEHOLDER_EMAIL_MARKERS)


def _real_email(person: dict) -> str | None:
    """The person's email, or ``None`` when absent or a locked placeholder."""
    email = person.get("email")
    if not isinstance(email, str) or not email.strip():
        return None
    return None if _is_placeholder_email(email) else email.strip()


def _shape_person(person: dict) -> dict:
    """Reduce an Apollo person object to the fields the brain actually uses.

    Defensive by construction (``.get()`` throughout) — Apollo's field names here
    are best-effort per its commonly-documented schema; the live smoke test in the
    integration's verification phase is the source of truth if a field comes back
    empty that shouldn't.
    """
    org = person.get("organization") or {}
    phones = person.get("phone_numbers") or []
    clean_phones = [
        (p.get("sanitized_number") or p.get("raw_number")) for p in phones if isinstance(p, dict)
    ]
    # `/people/bulk_match` matches carry `organization_id` + `employment_history` but NO nested
    # `organization` object (unlike `/people/match`, which does). Without this fallback every
    # bulk-enriched contact came back with organization_name: null — i.e. a resolved contact the
    # prospect skill could not attribute to an account. Verified 2026-07-27 against the documented
    # bulk-people-enrichment response example.
    current_job = next(
        (
            j
            for j in (person.get("employment_history") or [])
            if isinstance(j, dict) and j.get("current")
        ),
        {},
    )
    return {
        "id": person.get("id"),
        "name": person.get("name")
        or " ".join(p for p in (person.get("first_name"), person.get("last_name")) if p),
        "title": person.get("title") or current_job.get("title"),
        # Never surface a locked placeholder as if it were a real address.
        "email": _real_email(person),
        "email_status": person.get("email_status"),
        # Apollo's own signal for whether this record is actually unlocked for the team.
        "revealed_for_current_team": person.get("revealed_for_current_team"),
        "linkedin_url": person.get("linkedin_url"),
        "organization_name": (
            org.get("name")
            or person.get("organization_name")
            or current_job.get("organization_name")
        ),
        "organization_domain": org.get("primary_domain") or org.get("website_url"),
        # Present only if a prior waterfall already resolved one — this worker never
        # requests phone reveal itself (see module docstring).
        "phones": [p for p in clean_phones if p],
    }


def _shape_person_search(person: dict) -> dict:
    """Reduce a *search* hit to what Apollo actually returns there.

    Deliberately a DIFFERENT shape from :func:`_shape_person` (which handles
    enrichment payloads). Apollo's People API Search response is privacy-obfuscated
    and much thinner than an enriched person: it carries ``first_name`` +
    ``last_name_obfuscated`` (e.g. ``"Do***e"`` — the real surname is NOT returned),
    ``title``, ``has_email``/``has_direct_phone`` availability booleans, and an
    ``organization`` with only ``name`` + ``has_*`` flags — **no** ``name``,
    ``email``, ``linkedin_url``, or ``primary_domain``. Verified 2026-07-27 against
    the documented response example.

    The practical consequence, which the prospect skill relies on: search gives you
    an ``id`` and enough to judge fit, and you resolve the actual person by passing
    that ``id`` to :func:`apollo_person_enrich`.
    """
    org = person.get("organization") or {}
    return {
        "id": person.get("id"),
        "first_name": person.get("first_name"),
        # Apollo masks the surname in search results; surfaced under its real key so
        # nothing downstream mistakes it for a usable last name.
        "last_name_obfuscated": person.get("last_name_obfuscated"),
        "title": person.get("title"),
        "organization_name": org.get("name") or person.get("organization_name"),
        # Availability flags, not the values themselves — useful for prioritizing
        # which finalists are worth spending an enrich credit on. NOTE the asymmetry
        # in Apollo's own payload: `has_email` is a real boolean, but
        # `has_direct_phone` is the STRING "Yes"/"No". Passed through verbatim rather
        # than coerced, so a downstream truthiness test can't be fooled by "No" — but
        # anything comparing it must compare to the string.
        "has_email": person.get("has_email"),
        "has_direct_phone": person.get("has_direct_phone"),
    }


def _shape_company_search(company: dict) -> dict:
    """Reduce a company *search* hit to what Apollo actually returns there.

    A DIFFERENT shape from :func:`_shape_company` (enrichment), for the same reason
    :func:`_shape_person_search` differs from :func:`_shape_person`: Apollo's
    Organization Search response carries only identity/social/firmographic-lite
    fields — ``id``, ``name``, ``primary_domain``, ``website_url``, ``linkedin_url``,
    ``founded_year``, ``phone``, ``alexa_ranking`` — and **no** ``industry``,
    ``estimated_num_employees``, or ``city``/``state``/``country``. Those appear only
    on the *enrichment* endpoints. Verified 2026-07-27 against the documented
    organization-search response example.

    Critically, search results DO carry the buying-intent fields — ``intent_strength``
    and ``show_intent`` — which is the entire reason this integration calls company
    search at all (the third intent feed, alongside Vibe/Bombora and
    RocketReach/Intentsify). Dropping them would make the feed structurally incapable
    of reporting intent.
    """
    return {
        "id": company.get("id"),
        "name": company.get("name"),
        "domain": company.get("primary_domain") or company.get("website_url"),
        "linkedin_url": company.get("linkedin_url"),
        "founded_year": company.get("founded_year"),
        "phone": company.get("sanitized_phone") or company.get("phone"),
        # The intent payload. `intent_strength` is null unless the team has tracked
        # buying-intent topics configured in Apollo's web UI (Settings → Buying
        # Intent) — an unconfigured account yields nulls, which means "feed absent",
        # NOT "account is cold". `show_intent` reports whether intent is exposed for
        # this org at all.
        "intent_strength": company.get("intent_strength"),
        "show_intent": company.get("show_intent"),
        "has_intent_signal_account": company.get("has_intent_signal_account"),
        # Deliberately absent here (enrichment-only, would always be null):
        # industry, employees, location.
    }


def _shape_company(company: dict) -> dict:
    """Reduce an Apollo organization *enrichment* object to the fields the prospect
    skill records. Enrichment (unlike search) does return ``industry``,
    ``estimated_num_employees`` and the address fields — see
    :func:`_shape_company_search`."""
    location = (
        ", ".join(
            p for p in (company.get("city"), company.get("state"), company.get("country")) if p
        )
        or None
    )
    return {
        "id": company.get("id"),
        "name": company.get("name"),
        "domain": company.get("primary_domain") or company.get("website_url"),
        "industry": company.get("industry"),
        "employees": company.get("estimated_num_employees"),
        "location": location,
        "linkedin_url": company.get("linkedin_url"),
        "founded_year": company.get("founded_year"),
    }
