"""Claim-status and proof-status lints with figure/magnitude parsing.

Split from rules_derivation.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..model import Violation

if TYPE_CHECKING:  # pragma: no cover - typing only
    from gtm_core.messaging.registry import Angle, Registry


from .angles import (
    _FIGURE_RE,
    _PERCENT_UNITS,
    _POINT_UNITS,
    _SCALE_ABBREV,
    _TIME_ABBREV,
    Copy,
    _copy_under_test,
    _phrase_re,
)

__all__ = [
    "lint_claim_status",
    "_magnitude",
    "_figures",
    "lint_proof_status",
]


def lint_claim_status(
    copy_pairs: list[Copy], angle: Angle | None, registry: Registry
) -> list[Violation]:
    """``claim-status`` (ERROR) — the body says something the registry has not verified.

    Two halves, and the first works on every spec whether or not it has migrated:

    * **A ``do_not_say`` phrase in the copy.** Each claim carries the wordings that overstate
      it — an append-only operator decision, made once, in the tenant's own file. "hash-chained"
      for a claim whose verified statement is "each audit entry is signed" is not a paraphrase,
      it is a different technical assertion, and the reason FR0 existed.
    * **Slot 2 resting on an unverified claim.** When the spec declares an angle, the claim
      underneath it must be ``verified``. ``conditional`` and ``design-target`` are legal to
      record and illegal to draft from — the same line ``resolve.angle_for`` refuses at, checked
      from the other side so the two levers cannot drift.

    ``angle`` is resolved once by :func:`lint_angle` and passed in, rather than re-derived here.
    A ``None`` angle means the spec named none, named one the registry does not hold, or could
    not be trusted to name one — all three already reported by that function, so the second
    half simply does not apply and the first half still does.
    """
    copy = _copy_under_test(copy_pairs)
    out: list[Violation] = []
    for claim_id, claim in sorted(registry.claims.items()):
        for phrase in claim.do_not_say:
            if _phrase_re(phrase).search(copy):
                out.append(
                    Violation(
                        "ERROR",
                        "SPEC",
                        "claim-status",
                        f"copy says {phrase!r}, which claim {claim_id!r} lists under "
                        f"`do_not_say` — the verified statement is {claim.statement!r}. "
                        f"Rephrase to what the claim actually holds, or change the claim.",
                    )
                )

    if angle is None:
        return out
    claim = registry.claims.get(angle.claim)
    if claim is not None and claim.status != "verified":
        out.append(
            Violation(
                "ERROR",
                "SPEC",
                "claim-status",
                f"angle {angle.id!r} rests on claim {claim.id!r}, which is {claim.status!r} — "
                f"only a `verified` claim may reach a body. Verify it (and record the "
                f"`source`), or route this seat to an angle that is.",
            )
        )
    return out


def _magnitude(unit: str) -> str:
    """One canonical spelling per unit — ``percent``/``pct``/``%`` all become ``%``."""
    u = re.sub(r"\s+", " ", unit.strip().lower())
    if u in _PERCENT_UNITS:
        return "%"
    if u in _POINT_UNITS:
        return "pp"
    u = u[:-1] if u.endswith("s") else u
    return _TIME_ABBREV.get(u, u)


def _figures(text: str) -> set[str]:
    """The magnitudes a piece of text quotes, each normalised as ``<number><unit>``.

    The UNIT is carried through, and that is the point rather than a detail. A number with no
    unit is not a magnitude claim at all and never enters this set; two numbers under different
    units are different claims, so ``90 day`` can never be matched against the retracted
    ``90%`` — the live ERROR this function was rewritten to stop.

    Spellings are folded so a body's "40 percent" and a proof's "40%" are one figure, and
    compared as WHOLE tokens rather than substrings: a first version asked ``figure in
    proof.statement`` and matched the body's "10" inside a proof's "100%" and its "3" inside
    "35%", so two live specs were told their numbers came from a disputed proof they had never
    quoted. A figure gate that convicts the wrong number is worse than none — the operator goes
    looking for a figure that is not there and stops believing the rule.

    No exemption list, deliberately. The line is drawn by the predicate in :data:`_FIGURE_RE`,
    which is one rule about what a magnitude IS; an exemption list is how a figure gate quietly
    stops gating, because every entry would have to be re-justified against a corpus nobody
    re-reads. Two known blind spots, recorded rather than patched: a range writes its unit once
    (``50–54%`` yields only ``54%``), and a currency written in words (``USD 40,000``) is not the
    same token as ``$40k``. Both under-report, which is the safe direction here — the rule may
    only ADD a refusal from copy it reads (see this module's docstring), never clear one.
    """
    out: set[str] = set()
    for m in _FIGURE_RE.finditer(text):
        if m.group("cur"):
            scale = (m.group("scale") or "").lower()
            number = m.group("curnum").replace(",", "")
            out.add(f"{m.group('cur')}{number}{_SCALE_ABBREV.get(scale, scale)}")
        elif m.group("mult"):
            out.add(f"{m.group('xnum').replace(',', '')}x")
        else:
            unit = _magnitude(m.group("unit"))
            joiner = "" if unit in ("%", "pp") else " "
            out.add(f"{m.group('num').replace(',', '')}{joiner}{unit}")
    return out


def lint_proof_status(
    copy_pairs: list[Copy], rows: list[dict], angle: Angle | None, registry: Registry
) -> list[Violation]:
    """``proof-status`` (ERROR) — a number with nothing behind it, or a foreign anchor.

    Three checks, all re-derived from the same ``registry.load`` ``resolve`` used:

    * **A figure with no ``measured`` proof.** A *figure* is a number that carries a unit or a
      comparative — ``90%``, ``1.5x``, ``$40k``, ``3 hours`` — and NOT every digit in a body: a
      bare numeral in prose ("a 90-second recording", "1 link", "8 agents per user") asserts no
      magnitude, and reading it as one is what made this rule 74% of the live warning volume and
      convicted a shipping pack for offering a demo video. See :data:`_FIGURE_RE` for the line
      and the measurement behind it. If no proof whose ``figure_kind`` is ``measured`` carries
      that figure in its statement, the copy is quoting a number the tenant cannot stand behind.
      This is the rule FR0's retraction of the 90% / 100% flagship figures was reaching for and
      nothing had.
    * **A ``disputed`` figure quoted anyway.** Matched WITH its unit, so a numeral shared with a
      retracted proof is not the retracted claim. Reported separately and first, because "we
      looked at this and could not confirm it" is a different operator action from "nobody has
      measured this yet".
    * **Another market's anchor.** An anchor is a statement about a jurisdiction. Where the
      registry HOLDS an anchor for the reader's market, pointing a different market's regulation
      at them is a data defect in the angle — the same split ``resolve._eligible_proof`` makes,
      and deliberately not a re-point: swapping the local anchor in would be this gate authoring
      messaging. Where it holds none, the absence was recorded on purpose and the offer ships
      without one, so nothing fires.

      The market comes from the ROWS, so on the pack path — where ``rows`` is empty because a
      1:1 pack carries no country column — this branch is silent by absence rather than by
      exemption. That is the honest answer: nothing in a pack document says which regulator
      the reader answers to, and inventing one would be this gate authoring messaging.
    """
    from gtm_core import email_compliance

    copy = _copy_under_test(copy_pairs)
    measured = {p.id: p for p in registry.proof.values() if p.figure_kind == "measured"}
    disputed = {p.id: p for p in registry.proof.values() if p.figure_kind == "disputed"}
    # The unmeasured-figure branch is graded by whether the spec has MIGRATED, and the grade
    # is a measurement rather than a preference: a rule that is rare is worth failing a send
    # over, and one that fires on half the fleet is describing the population rather than
    # screening it (`rule_lifecycle_report` draws that line at 0.40). Measured 2026-09-24 over
    # the live `sequences/spec-*.md` corpus — 37 specs with touches — BOTH ways, so the two
    # numbers are comparable to each other and not to the "47" an earlier draft of this comment
    # used: under the any-digit matcher it fired on 21 of 37 (57%), far over the line, which is
    # why it shipped as WARN until a spec declares an `angle:`, the same shape `premise-missing`
    # and the retired `signal-column-undeclared` settled on. Under the unit-bearing predicate
    # that replaced it the same day: 0 of 37. Nearly the whole rate was numerals — years, item
    # counts, a CFR section number — and the touch TEMPLATES quote no unbacked magnitude. The
    # severity
    # split is deliberately left alone here: it is now argued from a rate that would support
    # promoting the branch, and promoting it is a fleet decision, not a bug fix. The DISPUTED
    # branch stays ERROR on every spec regardless — it is precise, and it is the FR0 retraction
    # of the flagship figures made enforceable rather than written down again; it fires on 2 of
    # the 37 (5%), both quoting the retracted 100% audit figure. (Before the fix it "fired" on
    # 7, five of them on numerals that merely shared a digit with a disputed stat.) An earlier
    # draft of this comment typed "3 of 47 (6%)", which was wrong by 2.3x and mattered, because
    # the split is argued FROM the rate. Re-derive it rather than trusting this line.
    unmeasured_level = "ERROR" if angle is not None else "WARN"
    out: list[Violation] = []

    for figure in sorted(_figures(copy)):
        hit = next(
            (p for _, p in sorted(disputed.items()) if figure in _figures(p.statement)),
            None,
        )
        if hit is not None:
            out.append(
                Violation(
                    "ERROR",
                    "SPEC",
                    "proof-status",
                    f"copy quotes {figure!r}, which belongs to proof {hit.id!r} — recorded "
                    f"`disputed`. A disputed figure may be kept in the registry and may not be "
                    f"sent; cut it or replace it with a `measured` one.",
                )
            )
            continue
        if not any(figure in _figures(p.statement) for p in measured.values()):
            out.append(
                Violation(
                    unmeasured_level,
                    "SPEC",
                    "proof-status",
                    f"copy quotes {figure!r} and no `measured` proof in proof.toml carries it "
                    f"({len(measured)} measured of {len(registry.proof)}) — a figure with no "
                    f"measurement behind it is the overclaim this registry exists to stop."
                    + (
                        ""
                        if angle is not None
                        else " WARN because this spec declares no `angle:` and so predates the "
                        "registry; it is an ERROR on any spec that does."
                    ),
                )
            )

    if angle is None:
        return out
    proof = registry.proof.get(angle.proof)
    if proof is None or proof.kind != "anchor":
        return out
    anchor_market = email_compliance.normalize_market(proof.market)
    markets = {
        m
        for m in (email_compliance.normalize_market(str(r.get("country") or "")) for r in rows)
        if m
    }
    for market in sorted(markets - {anchor_market}):
        has_local = any(
            p.kind == "anchor" and email_compliance.normalize_market(p.market) == market
            for p in registry.proof.values()
        )
        if not has_local:
            continue  # recorded as having no anchor: the no-anchor offer shape, not a defect
        out.append(
            Violation(
                "ERROR",
                "SPEC",
                "proof-status",
                f"angle {angle.id!r} anchors on {proof.id!r} ({anchor_market or 'no market'}) "
                f"while this list carries {market} readers, and proof.toml HOLDS a {market} "
                f"anchor — point the angle at the reader's own regulator rather than borrowing "
                f"one.",
            )
        )
    return out
