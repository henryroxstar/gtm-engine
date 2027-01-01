"""Customer-artifact hygiene (D11), active-profile claims enforcement (D12), and link checks (D13).

These rules catch the defects surfaced across multi-product and `.pptx` customer deck reviews:
  - D11: Internal file paths (`profiles/...`, `PRODUCT.md:117`, `claims.toml`), raw YAML config
    keys (`default_effect: deny`, `input.source_auth`), or seller-only markers (`SAY, don't print:`,
    `⛔`, `⚠️`, `PRECEDENT:`) leaking into customer-visible slide bodies or `.pptx` speaker notes.
  - D12: Phrases banned in the active profile's `knowledge/claims.toml` (`do_not_say`), retired
    acronyms, or release-stage badges (`Public Beta`, `Closed Beta`, `Early Access`) on core slide
    headers.
  - D13: Unverified URLs/links printed on slides that do not match known domains/paths in the
    active profile or the account `--inputs` corpus.
"""

from __future__ import annotations

import re
import tomllib

from ..paths import resolve_knowledge_file, resolve_profiles_root
from .model import ERROR, WARN, Finding, Slide
from .text import _full_slide_text

_INTERNAL_PATH_RE = re.compile(
    r"(?:\b(?:profiles|content|plugin|gtm_core)/[A-Za-z0-9_./-]+"
    r"|\bPRODUCT\.md(?::\d+)?\b"
    r"|\b(?:claims|proof|angles|regulators|competitors)\.toml(?::\d+)?\b"
    r"|\bdossier-spec[A-Za-z0-9_.-]*\.json\b)",
)
_INTERNAL_CONFIG_RE = re.compile(
    r"(?:\bdefault_effect\s*:\s*(?:allow|deny)\b"
    r"|\binput\.source_auth\b"
    r"|\bbyte-for-byte identical\b)",
    re.IGNORECASE,
)
_SELLER_NOTE_MARKER_RE = re.compile(
    r"(?:\bSAY,\s*don't\s*print\s*:|⛔|⚠️|\bPRECEDENT\s*:)",
    re.IGNORECASE,
)
_RELEASE_HEADER_RE = re.compile(
    r"\b(?:public\s+beta|closed\s+beta|early\s+access\s+beta|roadmap\s+phase\s+\d)\b",
    re.IGNORECASE,
)
_APPENDIX_TAG_RE = re.compile(r"\b(?:appendix|where to go next|resources)\b", re.IGNORECASE)
_SLIDE_URL_RE = re.compile(
    r"(?:https?://[^\s<>\"')]+|\b(?:docs|portal|github|www)\.[a-z0-9.-]+\.[a-z]{2,}/[^\s<>\"')]*)",
    re.IGNORECASE,
)
_ELIDED_URL_RE = re.compile(r"(?:\.\.\./|…/)[A-Za-z0-9_./-]+")


def _d11(slides: list[Slide], *, is_pptx: bool = False) -> list[Finding]:
    """D11 — Customer-artifact hygiene on slide bodies and `.pptx` speaker notes."""
    out: list[Finding] = []
    for slide in slides:
        if "D11" in slide.suppressed:
            continue
        body_to_check = slide.body
        full_text = _full_slide_text(slide)
        path_hit = _INTERNAL_PATH_RE.search(body_to_check) or _INTERNAL_PATH_RE.search(full_text)
        if path_hit:
            out.append(
                Finding(
                    "D11",
                    "internal path leak",
                    ERROR,
                    slide.index,
                    path_hit.group(0),
                    "remove internal repo/file paths from slide text and source footers — "
                    "cite only public sources and public URLs on slides",
                )
            )
        cfg_hit = _INTERNAL_CONFIG_RE.search(body_to_check) or _INTERNAL_CONFIG_RE.search(full_text)
        if cfg_hit:
            out.append(
                Finding(
                    "D11",
                    "internal config leak",
                    ERROR,
                    slide.index,
                    cfg_hit.group(0),
                    "translate code-level config caveats into plain buyer prose (e.g. 'evaluates "
                    "attached OPA policies') instead of printing raw YAML keys on slides",
                )
            )
        marker_hit = _SELLER_NOTE_MARKER_RE.search(body_to_check)
        if marker_hit:
            out.append(
                Finding(
                    "D11",
                    "seller marker in slide body",
                    ERROR,
                    slide.index,
                    marker_hit.group(0),
                    "seller coaching notes (SAY/⛔/⚠️/PRECEDENT) leaked into slide body — "
                    "keep them inside <!-- SPEAKER NOTES: --> (Slidev) or deck-prep-notes.md",
                )
            )
        if "-->" in body_to_check:
            out.append(
                Finding(
                    "D11",
                    "dangling comment terminator in slide body",
                    ERROR,
                    slide.index,
                    "-->",
                    "found dangling '-->' in slide body — an HTML comment opened with <!-- "
                    "closed early (often due to an unescaped or nested comment)",
                )
            )
        if is_pptx and slide.notes:
            marker_hit = _SELLER_NOTE_MARKER_RE.search(slide.notes)
            if marker_hit:
                out.append(
                    Finding(
                        "D11",
                        "seller marker in pptx notes",
                        ERROR,
                        slide.index,
                        marker_hit.group(0),
                        "PowerPoint speaker notes are customer-visible when shared — move "
                        "SAY/⛔/⚠️/PRECEDENT lines to deck-prep-notes-[company]-[date].md",
                    )
                )
    return out


def _load_profile_claims_bans(profile: str) -> list[tuple[str, str, str]]:
    """Return ``(claim_id, banned_phrase, fix_message)`` from ``profiles/<profile>/knowledge/claims.toml``."""
    claims_path = resolve_knowledge_file(resolve_profiles_root(), profile, "claims.toml")
    if not claims_path or not claims_path.is_file():
        return []
    try:
        data = tomllib.loads(claims_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    bans: list[tuple[str, str, str]] = []
    for entry in data.get("claim", []):
        cid = str(entry.get("id", "claim"))
        stmt = str(entry.get("statement", "")).strip()
        for phrase in entry.get("do_not_say", []) or []:
            p_str = str(phrase).strip()
            if len(p_str) >= 3:
                fix = f"claims.toml [{cid}] forbids {p_str!r}"
                if stmt:
                    fix += f" — use verified claim: {stmt[:110]}"
                bans.append((cid, p_str, fix))
    return bans


def _d12(slides: list[Slide], profile: str | None) -> list[Finding]:
    """D12 — Active-profile `claims.toml` `do_not_say` bans and release-stage header checks."""
    if not profile:
        return []
    out: list[Finding] = []
    bans = _load_profile_claims_bans(profile)
    for slide in slides:
        if "D12" in slide.suppressed:
            continue
        full_text = _full_slide_text(slide)
        check_targets = [(full_text, "slide body", "")]
        if slide.notes:
            check_targets.append((slide.notes, "speaker notes", " in notes"))
        for text_to_check, _loc_name, suffix in check_targets:
            for _cid, phrase, fix in bans:
                # Match phrase case-insensitively with word boundaries on alphanumeric edges
                pat = re.escape(phrase)
                if phrase[0].isalnum():
                    pat = r"\b" + pat
                if phrase[-1].isalnum():
                    pat = pat + r"\b"
                hit = re.search(pat, text_to_check, re.IGNORECASE)
                if hit:
                    out.append(
                        Finding(
                            "D12",
                            f"claims.toml do_not_say{suffix}",
                            ERROR,
                            slide.index,
                            hit.group(0),
                            fix,
                        )
                    )
        is_appendix = bool(
            _APPENDIX_TAG_RE.search(slide.tag) or _APPENDIX_TAG_RE.search(full_text[:140])
        )
        if not is_appendix:
            rel_hit = _RELEASE_HEADER_RE.search(f"{slide.tag} {full_text[:220]}")
            if rel_hit:
                out.append(
                    Finding(
                        "D12",
                        "release label on core slide",
                        WARN,
                        slide.index,
                        rel_hit.group(0),
                        "use clean product names on core slide headers and cards — keep "
                        "release-stage labels in speaker notes or Product Appendix bottom pills",
                    )
                )
    return out


def _known_url_tokens(profile: str | None, corpus: str | None) -> set[str]:
    known: set[str] = set()
    texts: list[str] = []
    if corpus:
        texts.append(corpus)
    if profile:
        p_root = resolve_profiles_root() / profile
        if p_root.is_dir():
            for p in p_root.rglob("*.md"):
                try:
                    texts.append(p.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    continue
            for p in p_root.rglob("*.toml"):
                try:
                    texts.append(p.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    continue
    for t in texts:
        for m in _SLIDE_URL_RE.findall(t):
            norm = m.lower().replace("https://", "").replace("http://", "").rstrip(".,;)/")
            if norm:
                known.add(norm)
                # Also index the host
                host = norm.split("/", 1)[0]
                known.add(host)
    return known


def _d13(slides: list[Slide], corpus: str | None, profile: str | None) -> list[Finding]:
    """D13 — Verify URLs printed on slides match known domains/paths in profile or inputs."""
    if not profile and not corpus:
        return []
    out: list[Finding] = []
    for slide in slides:
        if "D13" in slide.suppressed:
            continue
        for elided in _ELIDED_URL_RE.finditer(slide.body):
            out.append(
                Finding(
                    "D13",
                    "elided URL fragment",
                    ERROR,
                    slide.index,
                    elided.group(0),
                    "print the full navigable URL rather than a truncated elided fragment",
                )
            )
    known = _known_url_tokens(profile, corpus)
    if not known:
        return out
    for slide in slides:
        if "D13" in slide.suppressed:
            continue
        for raw_url in _SLIDE_URL_RE.findall(slide.body):
            norm = raw_url.lower().replace("https://", "").replace("http://", "").rstrip(".,;)/")
            host = norm.split("/", 1)[0]
            is_first_party = (
                any(host.startswith(p) for p in ("docs.", "portal.", "api.", "app."))
                or "github.com" in host
            )
            if is_first_party:
                matched = norm in known or any(
                    norm.startswith(k) or k.startswith(norm) for k in known if "/" in k
                )
                if not matched:
                    out.append(
                        Finding(
                            "D13",
                            "unverified link",
                            WARN,
                            slide.index,
                            raw_url.rstrip(".,;)"),
                            "first-party docs and repo paths must exist in PROFILE.md or products/*/PRODUCT.md",
                        )
                    )
            elif norm not in known and host not in known:
                out.append(
                    Finding(
                        "D13",
                        "unverified link",
                        WARN,
                        slide.index,
                        raw_url.rstrip(".,;)"),
                        "every URL on a slide must come from PROFILE.md, company.md, "
                        "products/<product>/PRODUCT.md, or verified account inputs",
                    )
                )
    return out
