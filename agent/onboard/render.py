from __future__ import annotations

import json
import re
import tomllib
from datetime import date
from pathlib import Path

from gtm_core.brandkit import render_tokens_css

from .errors import OnboardingExtractError
from .knowledge import _ensure_knowledge_frontmatter, _supplement_from_template
from .render_icp import (
    _render_buyer_journey_md,
    _render_competitors_md,
    _render_competitors_toml,
    _render_icp_md,
    _render_pillars_md,
)
from .render_product import (
    _render_audience_psych_stub,
    _render_case_studies_stub,
    _render_gift_artifacts_txt,
    _render_per_product_md,
    _render_product_md,
    _render_voice_bans_txt,
)
from .render_profile import (
    _render_brand_notes_md,
    _render_brand_toml,
    _render_company_md,
    _render_market_scan_config_md,
    _render_profile_md,
    _render_voice_md,
    is_small_band,
)
from .slug import slugify


def _model_slug(value: str, path: str) -> str:
    """``slugify`` for a value the model wrote. Its message quotes the value and this is logged."""
    try:
        return slugify(value)
    except ValueError:
        raise OnboardingExtractError(f"{path}: yields no slug") from None


def render(
    draft: dict,
    *,
    today: date | None = None,
    template_knowledge_dir: Path | None = None,
    workspace_mode: bool = False,
) -> dict[str, str]:
    """Convert a validated ProfileDraft into a dict of relative path → file content.

    Does NOT write to disk. Returns a flat mapping for stage() and diff() to consume.
    File layout mirrors the live profiles/<slug>/ structure.

    Every managed knowledge topic is stamped with lifecycle frontmatter (source/refreshed/review)
    so the profile passes ``knowledge_meta_check`` without a manual ``knowledge_meta seed``.
    ``today`` is injectable for deterministic tests (defaults to today's date).

    When ``template_knowledge_dir`` is given (the CLI passes the live ``_template/knowledge``), the
    ``_template`` starter topics render() doesn't derive from the draft are added too, so skills
    that read them don't silently degrade on a new profile.
    """
    files: dict[str, str] = {}
    effective_today = today or date.today()

    company = draft["company"]
    voice = draft["voice"]
    icp = draft["icp"]
    competitors = draft.get("competitors", [])
    pillars = draft.get("pillars", [])
    products = draft.get("products", [])
    brand = draft.get("brand", {})

    effective_workspace_mode = bool(
        workspace_mode
        or draft.get("_workspace_mode")
        or (draft.get("settings") or {}).get("workspace_mode")
    )
    files["PROFILE.md"] = _render_profile_md(
        company,
        voice,
        icp,
        pillars,
        products,
        brand,
        draft.get("settings"),
        workspace_mode=effective_workspace_mode,
    )
    files["knowledge/voice.md"] = _render_voice_md(voice)
    files["knowledge/icp-personas.md"] = _render_icp_md(icp, draft.get("settings"))
    files["knowledge/icp-scoring.toml"] = _render_icp_scoring_toml(
        icp, company, draft.get("settings"), effective_today.isoformat(), draft=draft
    )
    files["knowledge/competitors.md"] = _render_competitors_md(competitors)
    files["knowledge/competitors.toml"] = _render_competitors_toml(
        competitors, effective_today.isoformat()
    )
    files["knowledge/buyer-journey.md"] = _render_buyer_journey_md(icp, draft.get("buyer_journey"))
    files["knowledge/pillars.md"] = _render_pillars_md(pillars)
    files["knowledge/company.md"] = _render_company_md(company, draft)
    files["knowledge/brand-notes.md"] = _render_brand_notes_md(brand)
    files["knowledge/BRAND.toml"] = _render_brand_toml(
        company, brand, products, effective_today.isoformat()
    )
    files["knowledge/brand/tokens.css"] = render_tokens_css(
        tomllib.loads(files["knowledge/BRAND.toml"])
    )
    files["knowledge/market-scan-config.md"] = _render_market_scan_config_md(products)
    files["knowledge/product.md"] = _render_product_md(products)
    extra_bans = None
    if draft.get("offer_ladder"):
        extra_bans = draft["offer_ladder"].get("internal_quota_bans")
    files["knowledge/voice-bans.txt"] = _render_voice_bans_txt(voice, extra_bans=extra_bans)
    files["knowledge/case-studies.md"] = _render_case_studies_stub(company)
    files["knowledge/audience-psychology.md"] = _render_audience_psych_stub(icp)
    gift_artifacts_content = _render_gift_artifacts_txt(draft.get("offer_ladder"))
    if gift_artifacts_content:
        files["knowledge/gift-artifacts.txt"] = gift_artifacts_content

    for product in products:
        # The brain returns this slug. It becomes a PATH SEGMENT below, so it is normalised
        # through the one canonical slugger (which ends in _safe_segment) rather than
        # interpolated raw — "../../etc" would otherwise walk out of the staging root.
        # slugify() is idempotent on an already-valid slug, so this does not move the files
        # of any product that was rendered before it landed (pinned by the characterisation
        # test in tests/agent/test_onboard_path_containment.py).
        slug = _model_slug(product["slug"], "$.products[].slug")
        files[f"products/{slug}/PRODUCT.md"] = _render_per_product_md(product)
        # A product copy of a company file is written only when its BODY differs (A1-R4, F1): the
        # resolver prefers a product copy, so an identical one would shadow every later edit of the
        # company file and a founder's ICP change would never reach a product run. Compared before
        # frontmatter is stamped, so a stamp cannot make two equal bodies look different.
        # Flat under products/<slug>/ — NOT products/<slug>/knowledge/. The flat level is the only
        # place gtm_core.paths.resolve_knowledge_file() looks for a product override, so a file one
        # directory deeper is written, frontmatter-stamped and indexed but never actually read:
        # every skill silently falls back to the profile-level knowledge/ copy. agent/wizard.py
        # writes (and probes) this same flat level; the renderer was the lone outlier.
        product_icp = _render_icp_md(icp, draft.get("settings"))
        if product_icp != files["knowledge/icp-personas.md"]:
            files[f"products/{slug}/icp-personas.md"] = product_icp
        product_scan = _render_market_scan_config_md([product])
        if product_scan != files["knowledge/market-scan-config.md"]:
            files[f"products/{slug}/market-scan-config.md"] = product_scan
        if gift_artifacts_content and gift_artifacts_content != files.get(
            "knowledge/gift-artifacts.txt"
        ):
            files[f"products/{slug}/gift-artifacts.txt"] = gift_artifacts_content

    # Bring in the _template starters this profile would otherwise be missing (skills-degrade gap),
    # then stamp lifecycle frontmatter on every managed topic still lacking it (gate-fail gap). Order
    # matters: supplement first (its files arrive pre-stamped), then ensure only fills the draft-
    # derived files, never clobbering a starter's own freshness date.
    if template_knowledge_dir is not None:
        _supplement_from_template(files, template_knowledge_dir, hosted=effective_workspace_mode)
    _ensure_knowledge_frontmatter(files, draft, effective_today)

    return files


# ── card sections (A1-R14) ────────────────────────────────────────────────────

#: The card sections a founder edits, in screen order: (key, label, rendered files). The label is
#: plain words, shown as written in ``skipped`` and in a section's "changed outside" notice.
CARD_SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("company", "Company", ("knowledge/company.md",)),
    ("voice", "Brand voice", ("knowledge/voice.md", "knowledge/voice-bans.txt")),
    (
        "icp",
        "Ideal buyers",
        (
            "knowledge/icp-personas.md",
            "knowledge/icp-scoring.toml",
            "knowledge/buyer-journey.md",
            "knowledge/audience-psychology.md",
        ),
    ),
    ("competitors", "Competitors", ("knowledge/competitors.md",)),
    ("pillars", "Content pillars", ("knowledge/pillars.md",)),
    ("brand", "Brand", ("knowledge/brand-notes.md", "knowledge/brand/tokens.css")),
    ("offer", "Offers", ("knowledge/gift-artifacts.txt",)),
    ("products", "Products", ("knowledge/product.md", "knowledge/market-scan-config.md")),
)

#: Rendered files a save edits key by key, never as a whole (``gtm_core.profile_keys``). Other
#: writers own other keys in them, so their bytes never match the manifest: they carry no section state.
KEY_SCOPED_FILES: frozenset[str] = frozenset({"PROFILE.md", "knowledge/BRAND.toml"})

#: Stubs the founder fills in by hand: written once at onboarding, never rewritten by a save.
#: ``competitors.toml`` is seeded from the draft's competitor list and then belongs to the
#: registry's own writers (``gtm_core.voc.registry`` adds rows, knowledge stage→promote edits it).
#: A card save that owned it would see those rows as "changed outside" and refuse the Competitors
#: card, and its replace option would erase them.
SEED_ONCE_FILES: frozenset[str] = frozenset(
    {
        "knowledge/case-studies.md",
        "knowledge/audience-psychology.md",
        "knowledge/competitors.toml",
    }
)

#: Where a change to a file came from, when only one editor writes it (the client app's own screens).
CHANGED_IN: dict[str, str] = {"knowledge/icp-scoring.toml": "How prospects are ranked"}

SECTION_LABELS: dict[str, str] = {key: label for key, label, _ in CARD_SECTIONS}
_SECTION_OF_FILE: dict[str, str] = {f: key for key, _, fs in CARD_SECTIONS for f in fs}


def section_of(path: str) -> str | None:
    """The card section a rendered file belongs to, or None (a starter, a stub, a key-scoped file)."""
    if path.startswith("products/"):
        return "products"
    return _SECTION_OF_FILE.get(path)


def _size_floors(company_size: str) -> tuple[int, int]:
    """Employee-count floors for the `[segment]` table from a free-text size like "50-500".

    The first number in the text is the mid-market floor; enterprise stays at 1000, the
    conventional cut. Unparsable text falls back to (200, 1000)."""
    m = re.search(r"\d+", (company_size or "").replace(",", ""))
    mid = int(m.group(0)) if m else 200
    return (mid if 0 < mid < 1000 else 200), 1000


_GENERIC_WORDS = frozenset(
    "and the for with provider providers service services company companies firm firms business "
    "businesses solution solutions industry industries sector sectors other general regional national global "
    "local large small midsize enterprise enterprises".split()
)


def _keywords(vertical: str) -> list[str]:
    """Cohort keywords from a free-text vertical: the phrase itself plus each distinctive word, suffix cut.

    The scorer matches `\\b<keyword>\\w*` against the account's INDUSTRY field only, so the whole phrase
    ("regional banks and credit unions") never matches an industry like "Banking" and the rubric would
    rank nothing. The words ("bank", "credit", "union") do.

    Words stay WHOLE (only a plural suffix goes): a cut stem matches unrelated industries, because the
    scorer matches `\\b<keyword>\\w*` ("Internet" cut to `intern` ranked "International Trade and
    Development" and "Internal Audit" at the full cohort weight). A false match ranks the wrong account
    high, while a miss only withholds a bonus, and this file is a draft meant to be reviewed, so precision
    wins. To catch a wider family, add a stem by hand and check its hits first with
    `python -m gtm_core.prospects icp keyword --phrase <stem>`.
    """
    phrase = _clean(vertical).lower()
    stems: list[str] = []
    for word in re.findall(r"[a-z]{4,}", phrase):
        if word in _GENERIC_WORDS:
            continue
        stems.append(_singular(word))
    return list(dict.fromkeys([phrase, *stems]))


def _singular(word: str) -> str:
    """Only a plural ending goes, and only when four letters remain: ``banks`` -> ``bank``,
    ``securities`` -> ``security``, ``businesses`` -> ``business``; ``marketing`` and ``lending`` stay whole,
    because ``market`` would match "Capital Markets" and "Market Research"."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for tail in ("sses", "xes", "zes", "ches", "shes"):
        if word.endswith(tail) and len(word) - 2 >= 4:
            return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) - 1 >= 4:
        return word[:-1]
    return word


def _clean(value: str) -> str:
    """Drop control characters (TOML rejects them raw, and JSON escaping leaves DEL unescaped)."""
    return re.sub(r"[\x00-\x1f\x7f]", "", value).strip()


def _toml_str(value: str) -> str:
    """A TOML basic string: JSON's escaping is TOML's for everything but control characters."""
    return json.dumps(_clean(value), ensure_ascii=False)


def _usable_keywords(text: str) -> list[str]:
    kws = _keywords(text)
    return [k for k in kws if len(k) > 1 and k.lower() not in _GENERIC_WORDS]


def _render_icp_scoring_toml(
    icp: dict,
    company: dict,
    settings: dict | None,
    today: str,
    draft: dict | None = None,
) -> str:
    """A STARTING rubric from the ICP the founder just confirmed — not a generic default.

    A made-up rubric scores every account the same and looks real; this one is derived from the
    verticals, company size and markets in the draft and says in its first line that it is a
    draft to review. Without it `prospects_backlog.load_rubric` raises and no run can add it,
    because `profiles/` is read-only at runtime (#415).
    Shape: gtm_core.prospects_backlog.load_rubric (cohort[] / segment / intent / geo_bonus).
    Markets come from the same field PROFILE.md prints as `target_markets`, so every allowed
    market has a `[geo_bonus]` key (tests/lint/test_profile_targeting_invariants.py).
    """
    lines = [
        f"# DRAFT from onboarding on {today} — review the cohorts and weights before the first bulk run.",
        "# Keywords are whole words on purpose: a cut stem matches unrelated industries. To catch a wider",
        "# family, add the start of a word by hand, then check which companies it brings in before a big run.",
        f'rubric_version = "{today}-onboarding-draft"',
        "",
    ]
    seen_cohorts: set[str] = set()
    for vertical in icp.get("verticals") or []:
        if not isinstance(vertical, str):
            continue
        name = (
            _model_slug(_clean(vertical), "$.icp.verticals[]")
            if re.search(r"[A-Za-z0-9]", vertical)
            else ""
        )
        kws = _usable_keywords(vertical)
        if not name or not kws or name in seen_cohorts:  # nothing to key a cohort on, or a repeat
            continue
        seen_cohorts.add(name)
        lines += [
            "[[cohort]]",
            f'name = "{name}"',
            "weight = 30",
            f"keywords = [{', '.join(_toml_str(k) for k in kws)}]",
            "",
        ]
    if not seen_cohorts:
        # Fallback cohort derived from company category or product capabilities
        # guaranteed to pass rubric_usable (weight > 0 and non-empty keywords).
        fallback_source = company.get("category") or ""
        fallback_name = (
            _model_slug(fallback_source, "$.company.category")
            if re.search(r"[A-Za-z0-9]", fallback_source)
            else ""
        )
        fallback_kws = _usable_keywords(fallback_source) if fallback_source else []
        if not fallback_kws and draft:
            for prod in draft.get("products") or []:
                for cap in prod.get("capabilities") or []:
                    if isinstance(cap, str):
                        fallback_kws.extend(_usable_keywords(cap))
                if fallback_kws:
                    if not fallback_name and prod.get("name"):
                        fallback_name = _model_slug(prod["name"], "$.products[].name")
                    break
        if fallback_kws and fallback_name:
            fallback_kws = list(dict.fromkeys(fallback_kws))
            lines += [
                "[[cohort]]",
                f'name = "{fallback_name}"',
                "weight = 30",
                f"keywords = [{', '.join(_toml_str(k) for k in fallback_kws)}]",
                "",
            ]
        else:
            lines += ["[[cohort]]", 'name = "general"', "weight = 0", 'keywords = ["general"]', ""]
    mid, ent = _size_floors(icp.get("company_size", ""))
    # A target band that stops short of 1,000 gets no size bonus: the bonuses reward companies at or above
    # the floors, and a rubric must not prefer accounts larger than the company said it sells to. The
    # floors stay, since size is also a discovery filter (PRD 2026-10-30 R3).
    mid_bonus, ent_bonus = (0, 0) if is_small_band(icp.get("company_size", "")) else (5, 10)
    lines += [
        "[segment]",
        f"midmarket_floor = {mid}",
        f"midmarket_bonus = {mid_bonus}",
        f"enterprise_floor = {ent}",
        f"enterprise_bonus = {ent_bonus}",
        "",
    ]
    lines += [
        "[intent]",
        "high_score = 80",
        "high_bonus = 10",
        "elevated_score = 60",
        "elevated_bonus = 5",
        "",
    ]
    markets = (settings or {}).get("target_markets") or company.get("markets", [])
    unique = dict.fromkeys(_clean(m) for m in markets if isinstance(m, str) and _clean(m))
    lines += ["[geo_bonus]"] + [f"{_toml_str(m)} = 5" for m in unique]
    text = "\n".join(lines) + "\n"
    tomllib.loads(
        text
    )  # a rubric that does not parse would fail every scoring run; fail here, loudly
    return text
