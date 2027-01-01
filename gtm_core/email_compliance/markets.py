"""Market aliasing/normalisation and the profile's bounded target_markets read.

PRD-101 PI-R4.1 Batch 6.6: split from the email_compliance.py monolith; bodies verbatim.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..paths import resolve_profiles_root

__all__ = [
    "_MARKET_ALIASES",
    "_REGION_NAMES",
    "_strip_quotes",
    "normalize_market",
    "read_target_markets",
]


# Market aliases → canonical name. Kept deliberately small: a market not listed here is compared
# on its normalized string, so an unknown-but-matching value still passes.
_MARKET_ALIASES = {
    "us": "united states",
    "usa": "united states",
    # NOTE 2026-09-23: `normalize_market` strips a TRAILING period before this lookup, so a key
    # written with one ("u.s.") can never match — "U.S." arrives here as "u.s". The dotless
    # variants below are the ones that actually fire; the dotted keys are kept only so a reader
    # grepping for "u.s." still finds this note. Same applies to u.k / g.b / u.a.e.
    "u.s.": "united states",
    "u.s": "united states",
    "u.s.a.": "united states",
    "u.s.a": "united states",
    "america": "united states",
    "united states of america": "united states",
    "sg": "singapore",
    "uk": "united kingdom",
    "u.k.": "united kingdom",
    "u.k": "united kingdom",
    "great britain": "united kingdom",
    # Added 2026-09-23 with the UK re-admission. `gb` is the ISO 3166 alpha-2 code and is what
    # several enrichment providers return; the constituent-country names show up in
    # hand-maintained sheets. Without these a row declaring "GB" or "England" normalises to a
    # string absent from target_markets and is dropped as OUT of market — the same silent,
    # lead-losing failure documented for "Hong Kong SAR" below.
    "gb": "united kingdom",
    "g.b.": "united kingdom",
    "g.b": "united kingdom",
    "britain": "united kingdom",
    "england": "united kingdom",
    "scotland": "united kingdom",
    "wales": "united kingdom",
    "northern ireland": "united kingdom",
    "united kingdom of great britain and northern ireland": "united kingdom",
    "uae": "united arab emirates",
    "ae": "united arab emirates",
    "u.a.e.": "united arab emirates",
    "u.a.e": "united arab emirates",
    "au": "australia",
    "ca": "canada",
    # Hong Kong (in-market since 2026-08-26). Enrichment providers return the SAR suffix far more
    # often than the bare name, and `normalize_market` only strips (parenthesised) annotations —
    # so without these a row declaring "Hong Kong SAR" normalises to a string that is absent from
    # target_markets and is dropped as OUT of market. That failure is silent and loses real leads.
    "hk": "hong kong",
    "hong kong sar": "hong kong",
    "hong kong s.a.r": "hong kong",
    "hong kong sar china": "hong kong",
    "hong kong sar, china": "hong kong",
    "hksar": "hong kong",
    # Mainland China is OUT of market and must canonicalise to one value, so the city↔country
    # cross-check reports a Shenzhen-on-a-Hong-Kong-row conflict against `china` rather than
    # against three different spellings of it.
    "cn": "china",
    "prc": "china",
    "mainland china": "china",
    "china mainland": "china",
    "people's republic of china": "china",
}

# Region/continent shorthand that is not a single jurisdiction. Email law differs per country
# within a region (see the Hong Kong/India additions above — each was its own operator decision,
# cleared with counsel), so a region name in `target_markets` must never be silently expanded
# into "every country in it": that would open several jurisdictions at once with none of the
# per-country review the gate exists to force. `read_target_markets` rejects these outright.
#
# Confirmed 2026-09-14: a tenant's PROFILE.md declared `target_markets: [..., Southeast Asia,
# ...]`, which this gate compared literally against each lead's `country` — so a real Singapore
# or Malaysia lead FAILED as "out of market" (silently narrowing, the opposite failure from the
# HK-SAR case above, but the same root cause: a value in `target_markets` that no lead's country
# column can ever literally equal). The profile's own knowledge docs glossed "Southeast Asia" as
# meaning one specific country — evidence that the fix is a wording correction to PROFILE.md,
# not a region-to-countries expansion in code.
_REGION_NAMES = {
    "southeast asia",
    "south east asia",
    "sea",
    "asia",
    "asia pacific",
    "apac",
    "europe",
    "emea",
    "north america",
    "south america",
    "latin america",
    "latam",
    "middle east",
    "gcc",
    "africa",
    "sub-saharan africa",
    "oceania",
    "anz",
    "nordics",
    "benelux",
    "dach",
}


def _strip_quotes(value: str) -> str:
    """Strip one layer of matching '...' or "..." quoting, e.g. from a YAML-flow-style list item."""
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1].strip()
    return v


def normalize_market(value: str) -> str:
    """Normalize a market/country string: lowercase, strip any ``(primary)``-style annotation."""
    v = re.sub(r"\(.*?\)", "", value or "").strip().lower().rstrip(".")
    v = re.sub(r"\s+", " ", v)
    return _MARKET_ALIASES.get(v, v)


# --------------------------------------------------------------------------- profile


def read_target_markets(profile: str, profiles_root: Path | None = None) -> list[str]:
    """Parse ``target_markets: [a, b]`` out of a profile's PROFILE.md.

    Raises FileNotFoundError if the profile has no PROFILE.md, ValueError if the key is absent
    or names a region rather than a country (see ``_REGION_NAMES``) — all three are hard stops:
    an unbounded or region-shaped market list is exactly the thing this guards against.
    """
    root = profiles_root or resolve_profiles_root()
    path = root / profile / "PROFILE.md"
    if not path.is_file():
        raise FileNotFoundError(f"no PROFILE.md for profile {profile!r} at {path}")
    text = path.read_text(encoding="utf-8")
    # Only the assignment line counts — prose mentioning the key (e.g. the reminder table) is
    # skipped by requiring the line to start with the key.
    for line in text.splitlines():
        if not line.startswith("target_markets:"):
            continue
        raw = line.split(":", 1)[1].split("#", 1)[0].strip()
        inner = raw[1:-1] if raw.startswith("[") and raw.endswith("]") else raw
        markets = [_strip_quotes(m.strip()) for m in inner.split(",") if m.strip()]
        markets = [m for m in markets if m]
        if markets:
            regions = [m for m in markets if normalize_market(m) in _REGION_NAMES]
            if regions:
                raise ValueError(
                    f"{path} `target_markets` names a region, not a country: {regions!r}. "
                    "Email law differs per country within a region, and a lead's `country` "
                    "column is never literally the region's name, so this gate would either "
                    "silently drop every real lead in it (compared literally, nothing matches) "
                    "or — if expanded in code — silently open several jurisdictions at once "
                    "with none of the per-country legal review the gate exists to force. List "
                    "the actual countries explicitly instead (operator decision, ideally "
                    "cleared with counsel — see an existing profile's PROFILE.md for the "
                    "pattern)."
                )
            return markets
    raise ValueError(f"{path} has no `target_markets:` assignment — cannot bound the send")
