"""Merge-tag render rules: tag validity, possessives, article collisions, unused/empty signal columns.

Split from rules_render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re

from gtm_core.merge_hygiene import (
    ends_in_sibilant,
    signal_clause,
    starts_with_article,
)

from ..model import Touch, Violation
from ..parse import _MERGE_TAG_RE, TAG_TO_COLUMN

__all__ = [
    "lint_merge_tags",
    "_POSSESSIVE_RE",
    "lint_possessive",
    "_ARTICLE_BEFORE_TAG_RE",
    "lint_article_collision",
    "lint_unused_signal_columns",
    "lint_empty_merge_tags",
]


def lint_merge_tags(touches: list[Touch], field_labels: tuple[str, ...]) -> list[Violation]:
    """Every merge tag must be a label the provider exposes AND be resolvable from the CSV."""
    out: list[Violation] = []
    known = {f.lower() for f in field_labels}
    for t in touches:
        for tag in set(_MERGE_TAG_RE.findall(t.subject + "\n" + t.body)):
            tag = tag.strip()
            if tag.lower() not in known:
                out.append(
                    Violation(
                        "ERROR",
                        f"touch{t.number}",
                        "unknown-merge-tag",
                        f"{{{{{tag}}}}} is not a provider field label — the send 400s or "
                        f"renders literally",
                    )
                )
            elif tag not in TAG_TO_COLUMN:
                out.append(
                    Violation(
                        "WARN",
                        f"touch{t.number}",
                        "merge-tag-not-in-csv",
                        f"{{{{{tag}}}}} is a valid field but has no column in this CSV",
                    )
                )
    return out


_POSSESSIVE_RE = re.compile(r"\{\{\s*Company\s*\}\}['’]s")


def lint_possessive(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """Flag ``{{Company}}'s`` against companies that already end in s/x/z.

    Reported once per touch with a count, not once per row: the defect is in the
    *template*, and 66 identical row warnings bury the one line that needs changing.
    Rephrasing to "the stack at {{Company}}" reads correctly for every name in the list.
    """
    affected = [r for r in rows if ends_in_sibilant(r.get("company") or "")]
    if not affected:
        return []
    out: list[Violation] = []
    for t in touches:
        if _POSSESSIVE_RE.search(t.body) or _POSSESSIVE_RE.search(t.subject):
            examples = ", ".join(f"{(r.get('company') or '').strip()}'s" for r in affected[:3])
            out.append(
                Violation(
                    "WARN",
                    f"touch{t.number}",
                    "possessive-sibilant",
                    f"{{{{Company}}}}'s renders a double sibilant for {len(affected)}/{len(rows)} "
                    f"rows ({examples}) — rephrase to 'at {{{{Company}}}}'",
                )
            )
    return out


_ARTICLE_BEFORE_TAG_RE = re.compile(r"\b(the|a|an)\s+\{\{\s*Company\s*\}\}", re.IGNORECASE)


def lint_article_collision(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """Flag ``the {{Company}}`` against companies that carry their own leading article.

    Renders "the The Summitline Health stack" / "the A Fernway Capital stack". The article
    belongs to the brand, so the data is right and the template is wrong: "the stack at
    {{Company}}" is correct for every name, article or not.

    This rule exists because fixing the possessive (``{{Company}}'s`` -> ``the {{Company}}``)
    introduced exactly this bug. One collision class traded for another; both are caught here.
    """
    affected = [r for r in rows if starts_with_article(r.get("company") or "")]
    if not affected:
        return []
    out: list[Violation] = []
    for t in touches:
        if _ARTICLE_BEFORE_TAG_RE.search(t.body) or _ARTICLE_BEFORE_TAG_RE.search(t.subject):
            examples = ", ".join(f"the {(r.get('company') or '').strip()}" for r in affected[:3])
            out.append(
                Violation(
                    "WARN",
                    f"touch{t.number}",
                    "article-collision",
                    f"'the {{{{Company}}}}' doubles the article for {len(affected)}/{len(rows)} "
                    f"rows ({examples}) — rephrase to 'at {{{{Company}}}}'",
                )
            )
    return out


def lint_unused_signal_columns(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """Flag researched per-prospect signal the copy never renders.

    ``why_now`` is the dated, specific trigger the prospecting run worked to find, and the
    skill's own rule is that a touch opens on it. A merge template that ignores a populated
    ``why_now`` column sends generic copy to prospects we *have* a real reason to contact —
    the research is paid for and then discarded. Advisory: splitting a sequence by signal is
    a campaign decision, not something a linter should force.
    """
    all_copy = "\n".join(t.subject + "\n" + t.body for t in touches)
    if re.search(r"\{\{\s*Why Now\s*\}\}", all_copy, re.IGNORECASE):
        return []
    # Count only rows whose why_now actually REDUCES to a sendable clause. A populated
    # column is not the same as a usable signal — most of this pool's values are
    # intent-topic scores, and reporting those as wasted research overstates the gap and
    # points at work that cannot be done.
    usable = [r for r in rows if signal_clause(r.get("why_now") or "")]
    if not usable:
        return []
    return [
        Violation(
            "WARN",
            "SPEC",
            "unused-signal-column",
            f"{len(usable)}/{len(rows)} rows reduce to a sendable 'why_now' clause that no "
            f"touch renders — split with `prospects_consolidate split-by-signal`",
        )
    ]


def lint_empty_merge_tags(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """A rendered tag that is blank for some rows — the failure that forces the split.

    Saleshandy substitutes an empty string for a missing value, so ``Saw the news out of
    {{Company}}: {{Why Now}}.`` becomes ``Saw the news out of Acme: .`` for every row whose
    column is empty. Nothing else catches this: the copy linter sees a grammatical sentence
    with a word missing, and the merge-tag check only verifies the label *exists*.

    ERROR, because a blank tag ships broken copy to a real prospect. The fix is to split the
    list (``prospects_consolidate split-by-signal``) so each sequence gets rows that can
    fill every tag it renders — not to add a fallback, which just sends filler.
    """
    out: list[Violation] = []
    rendered = {
        tag
        for tag, col in TAG_TO_COLUMN.items()
        for t in touches
        if re.search(r"\{\{\s*" + re.escape(tag) + r"\s*\}\}", t.subject + "\n" + t.body)
    }
    for tag in sorted(rendered):
        column = TAG_TO_COLUMN[tag]
        blank = [r for r in rows if not (r.get(column) or "").strip()]
        if blank:
            who = ", ".join((r.get("email") or "?").strip() for r in blank[:3])
            out.append(
                Violation(
                    "ERROR",
                    "SPEC",
                    "empty-merge-tag",
                    f"{{{{{tag}}}}} renders blank for {len(blank)}/{len(rows)} rows "
                    f"(column '{column}': {who}) — split the list rather than send a gap",
                )
            )
    return out
