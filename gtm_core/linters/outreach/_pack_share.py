"""Cross-email pack checks: template-share ceiling and same-company divergence.

Extracted from ``rules_batch.lint_pack`` (PRD-101 PI-R4.1) to keep that entry point under
the complexity ceiling. Each helper returns its violations in the order the inline blocks
emitted them, so ``lint_pack`` can extend in place and finding ORDER is unchanged.
"""

from __future__ import annotations

from .model import EmailBlock, Violation
from .text import (
    JACCARD_MAX,
    MAX_NGRAM_EMAILS,
    NGRAM_N,
    _content_words,
    _hedge_ngram_whitelist,
    _ngrams,
    _norm_tokens,
)


def template_share_violations(blocks: list[EmailBlock]) -> list[Violation]:
    """Template-share ceiling (6-grams across emails)."""
    v: list[Violation] = []
    wl = _hedge_ngram_whitelist()
    ngram_emails: dict[tuple[str, ...], set[int]] = {}
    for b in blocks:
        toks = _norm_tokens(b.body)
        for g in _ngrams(toks, NGRAM_N):
            if g in wl:
                continue
            ngram_emails.setdefault(g, set()).add(b.index)
    flagged: set[tuple[str, ...]] = {
        g for g, e in ngram_emails.items() if len(e) > MAX_NGRAM_EMAILS
    }
    # Report the longest offenders only (merge overlapping grams by picking top few).
    # Tie-broken on the gram itself for the reason `lint_body_homogeneity` records: without
    # it, equal-count grams came out in set-iteration order and the report was not reproducible.
    if flagged:
        samples = sorted(flagged, key=lambda g: (-len(ngram_emails[g]), g))[:5]
        for g in samples:
            v.append(
                Violation(
                    "ERROR",
                    "PACK",
                    "template-share",
                    f'"{" ".join(g)}" appears in {len(ngram_emails[g])} emails (max {MAX_NGRAM_EMAILS})',
                )
            )
    return v


def same_company_violations(blocks: list[EmailBlock]) -> list[Violation]:
    """Same-company divergence: identical subjects or too much body overlap within a domain."""
    v: list[Violation] = []
    by_domain: dict[str, list[EmailBlock]] = {}
    for b in blocks:
        dom = b.to.split("@")[-1]
        by_domain.setdefault(dom, []).append(b)
    for _dom, group in by_domain.items():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, c = group[i], group[j]
                if a.subject.strip().lower() == c.subject.strip().lower():
                    v.append(
                        Violation(
                            "ERROR",
                            "PACK",
                            "same-company-subject",
                            f"{a.label} and {c.label} share subject {a.subject!r}",
                        )
                    )
                wa, wc_ = _content_words(a.body), _content_words(c.body)
                if wa and wc_:
                    jac = len(wa & wc_) / len(wa | wc_)
                    if jac > JACCARD_MAX:
                        v.append(
                            Violation(
                                "ERROR",
                                "PACK",
                                "same-company-overlap",
                                f"{a.label} vs {c.label}: Jaccard {jac:.2f} > {JACCARD_MAX} — diverge angle/signal",
                            )
                        )
    return v
