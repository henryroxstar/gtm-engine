"""The antithesis detector shared by plan-time checks (stdlib only, public).

Antithetical parallelism ("it's not X, it's Y", "you're not X, you're just Y") reads as a stock
contrast instead of a concrete symptom. The publish-time prose linter and the plan-time checks (the
`craft.hook-antithesis` rule and the creator brief's hook architecture) must agree on what counts,
or a hook that passes planning is refused at publish time.

`gtm_core/linters/content_linter/` runs as a standalone subprocess and cannot import this package, so
it keeps its own copy of these patterns; `tests/contracts/test_antithesis_parity.py` asserts the two
sets are identical. Change both together.
"""

from __future__ import annotations

import re

__all__ = ["ANTITHESIS_RES", "has_antithesis"]

ANTITHESIS_RES: tuple[re.Pattern, ...] = (
    re.compile(r"\bit'?s not\b.{0,40}?\bit'?s\b", re.IGNORECASE),
    re.compile(r"\bnot just\b.{0,40}?\bbut\b", re.IGNORECASE),
    re.compile(r"\bisn'?t\b.{0,40}?\bit'?s\b", re.IGNORECASE),
    re.compile(r"\bdon'?t\b.{0,40}?\binstead\b", re.IGNORECASE),
    re.compile(
        r"\byou(?:'re|\s+are)\s+not\s+[^,.!?;]{2,40},\s*you(?:'re|\s+are|\s+just)\b",
        re.IGNORECASE,
    ),
)


_CURLY_APOSTROPHES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'"})
_WHITESPACE_RE = re.compile(r"\s+")


def _normalise(text: str) -> str:
    """Curly apostrophes to straight, every whitespace run to one space.

    Model output uses typographic quotes and line breaks routinely; the patterns are written for
    straight quotes and single spaces, so normalising here (not in the patterns, which the
    standalone linter copies verbatim) keeps one set of patterns and no bypass.
    """
    return _WHITESPACE_RE.sub(" ", text.translate(_CURLY_APOSTROPHES))


def has_antithesis(text: object) -> bool:
    """True when ``text`` contains any stock antithesis; non-strings and empty text are clean."""
    if not isinstance(text, str) or not text:
        return False
    text = _normalise(text)
    return any(pattern.search(text) for pattern in ANTITHESIS_RES)
