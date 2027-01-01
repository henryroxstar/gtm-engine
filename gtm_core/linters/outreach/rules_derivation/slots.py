"""Slot attribution, derivation and proof-spent lints.

Split from rules_derivation.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..model import Violation

if TYPE_CHECKING:  # pragma: no cover - typing only
    from gtm_core.messaging.registry import Angle, Registry


from .angles import _SLOT_RE, SLOT_IDS, Copy, lint_angle
from .claims import lint_claim_status, lint_proof_status

__all__ = [
    "lint_slot_attribution",
    "lint_derivation",
    "_PROOF_TOKEN_RE",
    "lint_proof_spent",
]


def lint_slot_attribution(spec_text: str, angle: Angle | None) -> list[Violation]:
    """``slot-attribution`` (ERROR) — a body slot whose source cannot be named.

    Five slots, five source ids, declared in the spec's front block as ``slot_<id>:``. A slot
    with no source is copy nobody can stand behind: it is the state every pre-registry spec was
    in, where "where did this sentence come from" had no answer and the reviewer had to guess.

    Presence alone would be a declaration nothing checks — the failure this repo keeps
    re-learning — so the three slots the angle DERIVES are cross-checked against it. ``signal``
    and ``hedge`` are presence-only by construction: the signal's source is the row (which
    varies per recipient) and the hedge's is the tenant's own cue table, and neither is a
    registry id.

    Silent when no angle resolved: the whole slot contract is the migrated shape, and the
    absent, unknown or untrustworthy declaration is :func:`lint_angle`'s finding to make, not
    this rule's to make five times over.

    Reads the declaration surface and nothing else, so this rule is identical on the render and
    the pack paths — a pack's rendered body carries row text and none of it is on this surface.
    """
    from gtm_core.hook_coverage.declared import declaration_surface

    if angle is None:
        return []

    surface = declaration_surface(spec_text or "")
    declared: dict[str, str] = {}
    out: list[Violation] = []
    for slot in SLOT_IDS:
        m = _SLOT_RE[slot].search(surface)
        value = m.group("value").strip() if m else ""
        declared[slot] = value
        if not value:
            out.append(
                Violation(
                    "ERROR",
                    "SPEC",
                    "slot-attribution",
                    f"slot {slot!r} names no source id — every slot of a body says where it "
                    f"came from, or the body cannot be checked against the registry at all. "
                    f"Add `slot_{slot}:` to the front block.",
                )
            )

    # The derivable three. `none` is the sanctioned value for `slot_proof` on the no-anchor
    # offer shape (four markets are recorded as having no anchor), so it is accepted there and
    # nowhere else.
    for slot, want in (("claim", angle.claim), ("pain", angle.seat), ("proof", angle.proof)):
        said = declared[slot].lower()
        if not said:
            continue
        if slot == "proof" and said == "none":
            continue
        if said != want.lower():
            out.append(
                Violation(
                    "ERROR",
                    "SPEC",
                    "slot-attribution",
                    f"slot {slot!r} cites {declared[slot]!r} but angle {angle.id!r} derives "
                    f"{want!r} — one declared id, everything else derived. Fix the slot or "
                    f"declare the angle the copy actually argues.",
                )
            )
    return out


def lint_derivation(
    spec_text: str,
    copy_pairs: list[Copy],
    rows: list[dict],
    registry: Registry | None,
) -> list[Violation]:
    """Every derivation rule, or nothing when no registry was supplied.

    The one entry point, called from BOTH ``driver.lint_merge_render`` (the render path, where
    ``copy_pairs`` are touch templates and ``rows`` are the enrolment list) and
    ``rules_batch.lint_pack`` / ``lint_formatted_pack`` (the pack path, where they are rendered
    email blocks and ``rows`` is empty). Having two callers is the point: before 2026-09-24 the
    pack path reached none of these rules at all, while the card documented ``claim-status`` as
    "authoritative there" — a surface claiming a check nothing ran.

    ``spec_text`` is the whole document, and only its declaration surface is read from it.
    """
    if registry is None:
        return []
    angle, out = lint_angle(spec_text, registry)
    return (
        out
        + lint_claim_status(copy_pairs, angle, registry)
        + lint_proof_status(copy_pairs, rows, angle, registry)
        + lint_slot_attribution(spec_text, angle)
        + lint_proof_spent(spec_text, copy_pairs, registry)
    )


#: A token of a proof statement that a body would have to carry to be "spending" it: a figure
#: with its unit, an all-caps acronym (OWASP, IMDA, ASI03), or a section mark.
_PROOF_TOKEN_RE = re.compile(
    r"\d[\d,.]*\s?(?:%|x|k|m|bn|hours?|days?|minutes?)|\b[A-Z]{3,}\d*\b|§\s?[\d.]+"
)


def lint_proof_spent(spec_text: str, copy_pairs: list[Copy], registry: Registry) -> list[Violation]:
    """``proof-declared-unused`` (WARN) — a `slot_proof` no touch renders.

    Every Step-2 spec of the 2026-10-06 wave declared a proof and none of their twelve touches
    carried it: the slot was filled to pass `slot-attribution`, and the registry's one measured
    figure per market reached nobody. `proof-status` polices a figure with nothing behind it;
    this is the other direction — a proof with no figure in front of it. A statement is "spent"
    when any touch carries one of its distinctive tokens (a figure with its unit, an acronym, a
    section mark); an anchor or stat whose statement has none is not judged, because there is
    nothing mechanical to look for. WARN: the offer may carry the argument on purpose, and the
    skill says when. The `proof.toml` "spend this in touch 1" flag the assessment proposed is NOT
    added — this rule asks the question the flag would have answered.
    """
    from gtm_core.hook_coverage.declared import declaration_surface

    m = _SLOT_RE["proof"].search(declaration_surface(spec_text or ""))
    said = m.group("value").strip() if m else ""
    if not said or said.lower() == "none":
        return []
    proof = registry.proof.get(said) or registry.proof.get(said.lower())
    if proof is None:
        return []
    tokens = {t.strip().lower() for t in _PROOF_TOKEN_RE.findall(proof.statement or "")}
    if not tokens:
        return []
    copy = " ".join(f"{s} {b}" for s, b in copy_pairs).lower()
    if any(t in copy for t in tokens):
        return []
    return [
        Violation(
            "WARN",
            "SPEC",
            "proof-declared-unused",
            f"slot_proof {said!r} is declared and no touch carries it (looked for "
            f"{', '.join(sorted(tokens)[:4])}) — spend it, or declare `slot_proof: none` and let "
            f"the offer carry the argument",
        )
    ]
