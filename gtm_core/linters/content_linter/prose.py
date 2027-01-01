"""Content linter — the advisory prose-quality (human-voice) pass.

WARN-only: never changes the CLI exit code or blocks review. Full judgment reference:
docs/playbooks/prose-craft.md.
"""

from __future__ import annotations

import re

from .common import (
    _AI_TELLS,
    _ANTITHESIS_RES,
    _EM_DASH_RE,
    _GENERIC_OPENERS,
    Violation,
    _mask_quoted,
)

_ABSTRACT_OPEN_RE = re.compile(
    r"(\bis becoming\b|^\s*the (future|rise|power|age|era|dawn|world) of\b|^\s*in a world\b)",
    re.IGNORECASE,
)

# Flattery-pivot opener: praise the post/person, then pivot on a dash (docs/playbooks/prose-craft.md #9).
# e.g. "Great point, X —", "Strong list — and Y's take is right". Anchored to the very start and
# bounded to one clause (no sentence-ending punctuation before the dash) so it only catches the
# compliment-then-pivot shape, not an ordinary sentence that happens to open with "great"/"strong".
_FLATTERY_OPEN_RE = re.compile(
    r"^\s*(great|strong|solid|excellent|nice|good|love (this|that))\b[^.!?]{0,60}?(—| - )",
    re.IGNORECASE,
)

# Listicle-in-a-sentence: 2+ semicolons in one paragraph stitching parallel clauses together and
# dressing them as prose (docs/playbooks/prose-craft.md #10). Checked per-paragraph so a long-form piece with
# scattered, ordinary semicolon use elsewhere doesn't get flagged.
_LISTICLE_SEMICOLON_MIN = 2

# Acronyms assumed universally readable without a spelled-out first use — extend as needed.
_ACRONYM_ALLOWLIST: frozenset[str] = frozenset(
    {
        "AI",
        "API",
        "APIs",
        "CEO",
        "CTO",
        "CFO",
        "COO",
        "UI",
        "UX",
        "US",
        "USA",
        "UK",
        "EU",
        "FAQ",
        "PDF",
        "CSV",
        "URL",
        "URLs",
        "ROI",
        "B2B",
        "B2C",
        "SAAS",
        "CRM",
        "ID",
        "OK",
        "DIY",
        "FYI",
        "ASAP",
        "PS",
        "DM",
        "DMs",
    }
)
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,6}s?\b")


# "Full Name (ACRONYM)" or "ACRONYM (Full Name)" — either order counts as an expansion.
def _acronym_expanded(acr: str, text: str) -> bool:
    return bool(
        re.search(r"[A-Za-z][\w\s&/-]{2,60}\(\s*" + re.escape(acr) + r"\s*\)", text)
        or re.search(re.escape(acr) + r"\s*\(([^)]{3,80})\)", text)
    )


def _check_ai_stylometry(unquoted: str, v: list[Violation]) -> None:
    # 1. Vocabulary Density Scoring
    ai_markers = [
        "significant",
        "crucial",
        "notably",
        "comprehensive",
        "insights",
        "robust",
        "leverage",
        "foster",
        "landscape",
        "nuanced",
        "streamline",
        "elevate",
    ]
    paragraphs = unquoted.split("\n\n")
    for p in paragraphs:
        count = sum(
            1 for w in ai_markers if re.search(r"(?<!\w)" + w + r"(?!\w)", p, re.IGNORECASE)
        )
        if count >= 3:
            v.append(
                Violation(
                    "warn", "ai-vocabulary-density", f"Paragraph has 3+ AI markers. Found: {count}"
                )
            )
            break

    # 2. Reveal Bridges
    reveal_bridges = [
        r"The result\?",
        r"It's not .*?, it's .*?",
        r"Stop .*?, start .*?",
        r"Here's what",
        r"Here's how",
    ]
    for rb in reveal_bridges:
        if re.search(rb, unquoted, re.IGNORECASE):
            v.append(Violation("warn", "reveal-bridge", f"Found manufactured AI transition: {rb}"))

    # 3. Performed Sincerity
    sincerity = [r"Let me be honest", r"To be vulnerable for a second"]
    for s in sincerity:
        if re.search(s, unquoted, re.IGNORECASE):
            v.append(Violation("warn", "performed-sincerity", f"Found confessional framing: {s}"))

    # 4. Staccato Runs
    # Split on sentence-ending periods and look for 3+ consecutive segments of ≤3 words.
    _staccato_segments = [seg.strip() for seg in re.split(r"\.\s+", unquoted) if seg.strip()]
    _run = 0
    for seg in _staccato_segments:
        if len(seg.split()) <= 3:
            _run += 1
        else:
            _run = 0
        if _run >= 3:
            v.append(
                Violation(
                    "warn",
                    "staccato-run",
                    "Found manufactured staccato run (e.g. 'Short. Punchy. Done.')",
                )
            )
            break


def _check_acronyms(text: str, v: list[Violation]) -> None:
    seen_acronyms: set[str] = set()
    for m in _ACRONYM_RE.finditer(text):
        acr = m.group(0)
        base = acr[:-1] if acr.endswith("s") and acr[:-1] in _ACRONYM_ALLOWLIST else acr
        if base in _ACRONYM_ALLOWLIST or acr in seen_acronyms:
            continue
        seen_acronyms.add(acr)
        if not _acronym_expanded(acr, text):
            v.append(
                Violation(
                    "warn",
                    "prose.acronym_unexpanded",
                    f"{acr!r} never spelled out — give the full form once, e.g. "
                    f"'Full Name ({acr})'",
                )
            )


def _check_banned_words(unquoted: str, extra_bans: tuple[str, ...], v: list[Violation]) -> None:
    seen: set[str] = set()
    for term in tuple(_AI_TELLS) + tuple(extra_bans):
        key = term.lower()
        if key in seen:
            continue
        if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", unquoted, re.IGNORECASE):
            seen.add(key)
            v.append(
                Violation(
                    "warn",
                    "prose.banned_word",
                    f"banned / AI-tell phrase {term!r} — use a plain word",
                )
            )


def _check_parallelism(text: str, unquoted: str, v: list[Violation]) -> None:
    # Same normalisation as gtm_core/antithesis.py (this file runs standalone and cannot import it).
    flat = re.sub(r"\s+", " ", text.translate(str.maketrans("‘’ʼ", "'''")))
    for pat in _ANTITHESIS_RES:
        if pat.search(flat):
            v.append(
                Violation(
                    "warn",
                    "prose.antithesis",
                    "antithetical parallelism ('not X, it's Y') — state it positively, once",
                )
            )
            break
    # Anaphora: 3+ consecutive sentence-like lines opening with the same word.
    run_word: str | None = None
    run = 0
    flagged = False
    for ln in (s.strip() for s in text.splitlines()):
        if len(ln) <= 30:
            continue
        first = re.split(r"\W+", ln.lower(), maxsplit=1)[0]
        if first and first == run_word:
            run += 1
            if run >= 3 and not flagged:
                v.append(
                    Violation(
                        "warn",
                        "prose.anaphora",
                        f"3+ lines opening with {first!r} — vary the openings",
                    )
                )
                flagged = True
        else:
            run_word, run = first, 1
    for para in re.split(r"\n\s*\n+", unquoted):
        if para.count(";") >= _LISTICLE_SEMICOLON_MIN:
            v.append(
                Violation(
                    "warn",
                    "prose.listicle_sentence",
                    "2+ semicolons stitch parallel clauses into one paragraph — that's a list "
                    "wearing a sentence's clothes; break it into an actual list or cut to the "
                    "single strongest point",
                )
            )
            break


def lint_prose_quality(text: str, extra_bans: tuple[str, ...] = ()) -> list[Violation]:
    """Advisory (WARN-only) human-voice checks — catch the AI 'tells' the structural lints miss.

    Never emits an ERROR, so it never changes the CLI exit code or blocks review; every finding is
    a revise-or-justify item. Full reference: docs/playbooks/prose-craft.md. ``extra_bans`` is the active
    profile's knowledge/voice-bans.txt (passed via --ban-file).
    """
    text = text or ""
    # Verbatim quotes are exempt from the word/char-level rules (ban list, em dash) — mask them so
    # a banned word or em dash *inside a source quote* doesn't get flagged (docs/playbooks/prose-craft.md).
    unquoted = _mask_quoted(text)
    v: list[Violation] = []

    # 2026 Stylometry & Anti-Slop
    _check_ai_stylometry(unquoted, v)

    if _EM_DASH_RE.search(unquoted):
        v.append(
            Violation(
                "warn",
                "prose.em_dash",
                "em dash reads as AI — recast as two sentences, a comma, or a colon",
            )
        )
    _first = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0] if text.strip() else ""
    if _ABSTRACT_OPEN_RE.search(_first):
        v.append(
            Violation(
                "warn",
                "prose.abstract_open",
                "opens on a category abstraction ('X is becoming Y' / 'the future of…') — "
                "lead with a number, name, quote, or shipped artifact",
            )
        )
    _check_acronyms(text, v)
    stripped_low = text.lstrip().lower()
    for opener in _GENERIC_OPENERS:
        if stripped_low.startswith(opener):
            v.append(
                Violation(
                    "warn",
                    "prose.generic_opener",
                    f"generic opener {opener!r} — open on the concrete thing",
                )
            )
            break
    if _FLATTERY_OPEN_RE.search(unquoted):
        v.append(
            Violation(
                "warn",
                "prose.flattery_open",
                "opens with a compliment then pivots — skip the flattery, lead with the point",
            )
        )
    _check_banned_words(unquoted, extra_bans, v)
    _check_parallelism(text, unquoted, v)
    return v
