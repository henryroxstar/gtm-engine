"""Premise render rules: saturation, dated openers, the premise lint and domain aliasing.

Split from rules_render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re

from ..model import Touch, Violation
from ..text import _sentences
from .register import _DATED_RE

__all__ = [
    "PREMISE_SATURATION",
    "_GREETING_RE",
    "lint_opener_dated",
    "lint_premise",
    "_domains_aliased",
]


#: Above this failing share, `premise-unsupported` reports one aggregate finding instead of
#: one per row. Same reasoning as `gtm_core.finding_budget`'s SATURATED band and the same
#: number: a class firing on more than half a population is describing the population.
PREMISE_SATURATION = 0.5

#: Strips the greeting so the recipient's first name is not read as the opener's referent.
_GREETING_RE = re.compile(r"^\s*(?:hi|hey|hello)\s+[^,]{0,40},\s*", re.IGNORECASE)


def lint_opener_dated(
    touches: list[Touch], *, require_dated_opener: bool = False
) -> list[Violation]:
    """``opener-undated`` (WARN) — touch 1's opener carries no year or month.

    **Off unless ``require_dated_opener`` is passed** (``--require-dated-opener``), matching how
    ``--hook-matrix`` and ``premise_vocab`` gate their checks. That is not timidity, it is the
    measurement: ZERO of 596 live touch-1 openers carried a dated referent on 2026-09-22, so
    switched on by default this fails every spec in the fleet on day one, and a WARN nobody can
    clear is a WARN everybody learns to skip.

    It is the gate half of what `--craft-report`'s `dated` column reports, and it is the
    survivable form of the EC5 change. The plan's version scored ANCHORS in the opener and was
    abandoned on measurement — it turned 1032 of 1783 live renders into ERRORs and split the
    two copy batches backwards, because `_anchors` cannot tell a rendered ``{{Company}}`` from a
    named external standard. A date can be told apart from a merge value by looking at it, which
    is why this proxy survives where that one did not. It is deliberately the WEAK half of
    "named, dated, external": nothing here can check that the referent is external or
    category-level — that is semantic, and the judge's.

    Turn it on for a profile once its specs have migrated to the referent shape
    (``email-sequence/body_template.md``); until then the column in ``--craft-report`` is the
    honest instrument. PENDING.md EC5.
    """
    if not require_dated_opener:
        return []
    t1 = next((t for t in touches if t.number == 1), None)
    if t1 is None:
        return []
    lines = [ln for ln in t1.body.split("\n") if ln.strip()]
    body = "\n".join(lines[:-1]) if len(lines) > 1 else t1.body
    opener = _GREETING_RE.sub("", " ".join(_sentences(body)[:2]))
    if _DATED_RE.search(opener):
        return []
    return [
        Violation(
            "WARN",
            "SPEC",
            "opener-undated",
            "touch 1's opener carries no year or month — the referent it opens on cannot be "
            "placed in time, which is half of the named/dated/external shape "
            "`email-sequence/body_template.md` asks for",
        )
    ]


def lint_premise(
    spec_text: str,
    rows: list[dict],
    premise_vocab: dict | None,
    source_ctx=None,
    profile: str | None = None,
) -> list[Violation]:
    """Can each row's own research carry the premise this spec's body requires?

    Three rules:

    * ``premise-missing`` (WARN) — the spec declares no ``premise:``. WARN and not ERROR
      because unlike ``hook_cell`` this field is new and every pre-2026-08-21 spec predates
      it; a hard failure would block copy that is otherwise fine. Promote once the fleet
      has migrated.
    * ``premise-unknown`` (ERROR) — a premise the profile's ``premise-vocab.toml`` does not
      define. Same reasoning as ``angle-unknown``: the vocabulary file IS the vocabulary,
      and a spec free to invent premise ids can declare conformance to nothing.
    * ``premise-unsupported`` (ERROR) — the row's recorded evidence carries fewer than
      ``min_distinct`` attesting terms. This is the rule the operator's six "doesn't establish
      the claim" rejections were reaching for and no gate had.

    ``source_ctx`` (signal-first R2.5) lets an agentic source list stand in for the premise's terms;
    omitted, nothing changes. ``profile`` is where a row's own recorded announcement is checked
    against its stored capture (the record route); without it that route refuses.

    Off unless ``premise_vocab`` is supplied, matching how ``--hook-matrix`` and
    ``--case-study-file`` gate their checks. That convention is exactly how
    ``cta-unstaged-artifact`` sat inert for months, so the CLI passes it whenever the profile
    ships the file, and ``email-sequence``'s gate step passes ``--profile``.

    Reports per row (not collapsed template-wide): unlike a copy defect, this genuinely IS
    per-row — the template is constant and the evidence is not. A run where it fires on every
    row is telling you the LIST is wrong for this argument, which is a different action than
    editing the copy, and the itemisation is what makes that visible.
    """
    if not premise_vocab:
        return []
    from gtm_core.hook_coverage import declared_premise, premise_unsupported

    key = declared_premise(spec_text or "")
    if not key:
        return [
            Violation(
                "WARN",
                "SPEC",
                "premise-missing",
                "no `premise:` in the spec front block — what this body needs the recipient's "
                "own facts to establish is undeclared, so no row can be checked against it",
            )
        ]
    premise = premise_vocab.get(key)
    if premise is None:
        return [
            Violation(
                "ERROR",
                "SPEC",
                "premise-unknown",
                f"declared premise {key!r} is not defined in the profile's premise-vocab.toml "
                f"({', '.join(sorted(premise_vocab)) or 'no premises defined'})",
            )
        ]
    from gtm_core.hook_coverage import premise_attestation

    out: list[Violation] = []
    # A PASS carried by one common word is worth reporting even when nothing fails, because
    # nothing else in the run contradicts it. `cross-org-agents` has `min_distinct = 1` and
    # lists `partner` among its terms; measured on the shipped enterprise-security list, all
    # 15 rows passed and 9 attested on a single term, 6 of those on the bare word "partner" —
    # describing a commercial relationship (an integrator joining a partner network, a
    # hospital selecting a vendor), not agents crossing an organisational boundary, which is
    # what the premise's own claim asserts. That is the "relevance is not entailment" error
    # this rule exists to catch, committed by the rule.
    #
    # WARN, and the fix is not here: `min_distinct` and the term list live in the tenant's
    # `premise-vocab.toml`, so tightening them is the operator's call about their own
    # messaging. Code's job is to stop the weak pass reading like a strong one.
    solo = premise_attestation(rows, premise)
    if rows and sum(solo.values()) > len(rows) / 2:
        top = ", ".join(f"{term} x{n}" for term, n in solo.most_common(3))
        out.append(
            Violation(
                "WARN",
                "SPEC",
                "premise-thin",
                f"{sum(solo.values())}/{len(rows)} rows attest premise {premise.key!r} on a "
                f"SINGLE term ({top}). With min_distinct={premise.min_distinct} this is a "
                f"word-presence check, not entailment — the claim is "
                f"{premise.claim or premise.key!r}. Tighten the terms or raise min_distinct "
                f"in premise-vocab.toml if these rows do not actually establish it.",
            )
        )

    failures = premise_unsupported(rows, premise, source_ctx=source_ctx, profile=profile)
    if not failures:
        return out

    # Saturation, handled the way `finding_budget` and `leadership-freshness` already handle
    # it. Measured 2026-08-21 on the four re-cut lists this rule was written for: it fails
    # 56/61 builder rows, 50/57 security, 54/71 exec, 17/18 architect. Those numbers are
    # CORRECT — one row's evidence is one protocol, another's is one product on one platform,
    # a third's is one assistant — and printing 184 identical-shaped ERRORs would bury that under
    # its own volume, which is the failure mode this repo keeps re-learning.
    #
    # Past the threshold this is not a finding about the rows. It is a finding about the
    # ARGUMENT: the spec is asking this list to establish something it was never selected to
    # establish. The remedy is to change the argument or change the list, and neither is
    # visible from a wall of per-row lines.
    share = len(failures) / len(rows) if rows else 0.0
    if share > PREMISE_SATURATION:
        exemplars = "; ".join(f.email for f in failures[:3])
        return out + [
            Violation(
                "ERROR",
                "SPEC",
                "premise-unsupported",
                f"{len(failures)}/{len(rows)} rows ({share:.0%}) cannot attest premise "
                f"{premise.key!r} — SATURATED: this is a property of the LIST against this "
                f"argument, not a defect in each row. The body claims "
                f"{premise.claim or premise.key!r}; re-aim the argument or re-cut the list. "
                f"Softening the body is the one repair that is always wrong. "
                f"e.g. {exemplars}",
            )
        ]
    return out + [Violation("ERROR", f.email, "premise-unsupported", f.detail) for f in failures]


def _domains_aliased(row: dict, aliases: set) -> bool:
    """Delegates to `account_integrity`'s predicate rather than re-deriving it — one
    definition of "these two domains are the same company", used by both gates."""
    from gtm_core.account_integrity import _domains_aliased as impl

    return impl(row, aliases)
