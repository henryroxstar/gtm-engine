"""Angle declaration lint: slot ids, copy/phrase regexes and lint_angle.

Split from rules_derivation.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..model import Violation

__all__ = [
    "Angle",
    "Registry",
    "Copy",
    "SLOT_IDS",
    "_SLOT_RE",
    "_NUM",
    "_UNIT_ALT",
    "_FIGURE_RE",
    "_PERCENT_UNITS",
    "_POINT_UNITS",
    "_TIME_ABBREV",
    "_SCALE_ABBREV",
    "_MERGE_TAG_RE",
    "_copy_under_test",
    "_phrase_re",
    "lint_angle",
]


if TYPE_CHECKING:  # pragma: no cover - typing only
    from gtm_core.messaging.registry import Angle, Registry

#: One piece of copy under test, as ``(subject, body)``. Deliberately neither ``Touch`` nor
#: ``EmailBlock``: the render path carries copy in the first and the pack path in the second,
#: and this module judges neither container — it judges the words in it. A signature naming one
#: of the two would have made the other entry point look like the odd one out, which is part of
#: why the pack path went unwired for a day and lost fourteen ERROR rules.
Copy = tuple[str, str]

#: The five body slots, in the order ``voice-rules.toml``'s ``[[slot]]`` table declares them.
#: Written down once, here, because the linter must not depend on a tenant file to know how
#: many slots a body has — a tenant that deleted a slot from its own copy of the table would
#: otherwise silently switch this rule off for itself.
SLOT_IDS: tuple[str, ...] = ("signal", "claim", "pain", "hedge", "proof")

#: ``slot_claim: audit-signed`` in a spec's front block. One line per slot, read over
#: :func:`gtm_core.hook_coverage.declared.declaration_surface` so a ``slot_claim:`` line quoted
#: inside a touch body is not a declaration — in the bolded ``**slot_claim:**`` form as much as
#: the bare one, which is the half that had to be closed on 2026-09-24 — the spec-side form of
#: the property ``agent/publish.py`` holds by reading every field outside the ``⟦POST⟧`` span.
_SLOT_RE = {
    slot: re.compile(rf"^\**slot[_ ]{slot}\**:\**\s*(?P<value>.+?)\s*$", re.MULTILINE | re.I)
    for slot in SLOT_IDS
}

#: A number, with thousands separators and an optional decimal. Never a figure on its own.
_NUM = r"\d[\d,]*(?:\.\d+)?"

#: The units and comparatives that turn a number into a magnitude. Longest alternative first,
#: so ``percentage points`` is not read as ``percent`` with a stray word behind it.
_UNIT_ALT = (
    r"percentage\s+points?|percent|pct|%|pp"
    r"|seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|quarters?|years?"
)

#: A FIGURE: a number that carries a unit or a comparative — ``90%``, ``40 percent``, ``1.5x``,
#: ``$40k``, ``3 hours``, ``2 days``. Three alternatives: currency-prefixed, number-then-unit,
#: number-then-multiplier. Deliberately NOT extended to spelled-out numbers: "five-to-fifteen
#: days to minutes" is the one flagship figure this tenant can actually support, and it carries
#: no digit — so a rule that also caught word-numerals would have to carry an exemption for the
#: only clean case, which is a rule fitted to its own fixture.
#:
#: **What this replaces, and why (2026-09-24, §R18 review).** It shipped that morning as
#: ``\d[\d,.]*`` — any digit run — under a docstring that said "every digit in a body is a
#: magnitude claim". Measured on the live packs the same day: `proof-status` was 49 of 66
#: warnings (74.2%), past the line the finding budget draws for "a property of this list, not a
#: finding about its members", with `1`, `1.5` and `110` as its exemplars; and it convicted a
#: live pack at ERROR for "a 90-second demo recording?" because the numeral `90` matched the
#: retracted `90%` proof. A numeral is not a magnitude. A magnitude has a unit, and two numbers
#: under different units are different claims — which is why the comparison in :func:`_figures`
#: carries the unit through rather than stripping it.
#:
#: The **adjacency** rule is what separates the two halves: a unit counts when it touches the
#: number or sits one space from it. A hyphen does not join them, so ``90-second demo`` and
#: ``29-point gap`` are attributive compounds describing a thing, not quantities being claimed —
#: the form the false positive was written in. Two deliberate non-units: a bare scale word
#: (``35 million dollars`` — the second live false positive, a prospect's funding round pasted
#: into a 1:1 body) needs a noun to mean anything, and a plain plural noun (``8 agents per
#: user``, ``12 markets``) is a count, not a measurement.
_FIGURE_RE = re.compile(
    rf"(?P<cur>[$€£])\s?(?P<curnum>{_NUM})(?P<scale>k|m|bn|thousand|million|billion)?(?!\w)"
    rf"|(?<![\w.])(?P<num>{_NUM})\s?(?P<unit>{_UNIT_ALT})(?!\w)"
    rf"|(?<![\w.])(?P<xnum>{_NUM})(?P<mult>x|×)(?!\w)",
    re.IGNORECASE,
)

#: Unit spellings that mean the same magnitude, so a body's "40 percent" and a proof's "40%"
#: are one figure and not two. Everything else is singularised and lowercased.
_PERCENT_UNITS = frozenset({"%", "percent", "pct"})

_POINT_UNITS = frozenset({"pp", "percentage point", "percentage points"})

_TIME_ABBREV = {"sec": "second", "min": "minute", "hr": "hour"}

_SCALE_ABBREV = {"thousand": "k", "million": "m", "billion": "bn"}

#: Merge tags and the rendered artefacts around them are stripped before figures are counted:
#: ``{{Why Now}}`` is the ROW's text, and §R5 keeps the row out of this rule entirely.
_MERGE_TAG_RE = re.compile(r"\{\{[^}]*\}\}")


def _copy_under_test(copy: list[Copy]) -> str:
    """Every subject and body under test, merge tags removed.

    On the render path these are TEMPLATES — the author's own words — and stripping the merge
    tags is what keeps the row out of the rule entirely. On the pack path they are rendered
    bodies with no tags left to strip, and the module docstring's one-directional argument is
    what holds instead. Do not add a branch that reads a finding as *cleared* from what it
    finds here without first reading that argument.
    """
    joined = "\n".join(f"{subject}\n{body}" for subject, body in copy)
    return _MERGE_TAG_RE.sub(" ", joined)


def _phrase_re(phrase: str) -> re.Pattern[str]:
    """Word-bounded, whitespace-tolerant match for a registry phrase.

    Whitespace-tolerant because a spec hard-wraps its bodies at ~90 chars and that wrap does
    not survive staging, so a banned phrase must not be findable or missable according to where
    the author happened to break the line — the same normalisation `lint_email`'s hedge check
    learned on 2026-08-29, and `lint_stakes` used before it retired.
    """
    parts = [re.escape(tok) for tok in phrase.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)", re.IGNORECASE)


def lint_angle(spec_text: str, registry: Registry) -> tuple[Angle | None, list[Violation]]:
    """The angle this spec declares, VALIDATED — plus the refusal when it does not resolve.

    ``angle-missing`` (WARN), ``angle-unknown`` (ERROR), ``angle-conflict`` (ERROR). Returns
    the resolved :class:`~gtm_core.messaging.registry.Angle` so the three rules below do not
    each re-derive it; a ``None`` angle means they fall back to their unmigrated branch, and
    the caller has already been told why in a finding.

    **The bug this function exists to close (2026-09-24 review, finding 1).** Until it did,
    the angle was resolved through ``declared_angle(spec)`` — the PURE read, with no registry
    — and ``registry.angles.get(<typo>)`` then returned ``None``. All three rules took the
    unmigrated branch: ``claim-status`` returned before the status check, ``proof-status``
    dropped its figure branch to WARN, ``slot-attribution`` returned ``[]``. Nothing reported
    the id. One mistyped word in a front block switched the registry gate off and the run went
    green. ``declared_angle``'s validating form already existed; nothing in production called
    it, so its three refusal types were unreachable.

    **Why the severities differ, and why that is a measurement.** On 2026-09-24 zero of the 47
    live specs with touches declare an ``angle:`` at all, so refusing *absence* hard would fail
    the whole fleet for a re-draft the drafting skills cannot yet produce — the "a gate nobody
    can ship through" failure. Absence is therefore a WARN that names what it switched off, so
    the silence is visible rather than invisible. An *unknown* id is the opposite case: a spec
    that claims to be registry-derived and names an argument nobody wrote. That is a defect in
    this spec, and it is an ERROR. Promote ``angle-missing`` when the fleet has migrated.

    **Why ``angle-conflict`` is its own id rather than folded into ``angle-unknown``.** It is a
    different operator action — a stale legacy line to delete, not an id to correct — and
    catching the exception family while dropping one member on the floor would re-create the
    finding-1 bypass one level down. The declared ``angle:`` stays authoritative (one declared
    id, everything else derived), so the angle is re-read and the three rules still run: a
    reported-and-then-skipped rule is the same silence in a louder shirt.
    """
    from gtm_core.hook_coverage.declared import (
        DerivedFieldConflict,
        UndeclaredAngle,
        UnknownAngle,
        declared_angle,
    )

    try:
        angle_id = declared_angle(spec_text or "", registry)
    except UndeclaredAngle:
        return None, [
            Violation(
                "WARN",
                "SPEC",
                "angle-missing",
                "no `angle:` in the declaration surface, so this spec is not registry-derived "
                "and `slot-attribution` did not run, `claim-status` checked only the "
                "`do_not_say` phrasings, and `proof-status` reported unbacked figures as WARN "
                f"rather than ERROR. The registry holds {len(registry.angles)} angles; "
                "`python -m gtm_core.messaging unused` lists them.",
            )
        ]
    except UnknownAngle as exc:
        return None, [Violation("ERROR", "SPEC", "angle-unknown", str(exc))]
    except DerivedFieldConflict as exc:
        # The id itself resolved — only a legacy copy of a derived field disagrees — so it is
        # read back with the pure form and the rules below still run against it.
        angle_id = declared_angle(spec_text or "")
        return registry.angles.get(angle_id), [
            Violation("ERROR", "SPEC", "angle-conflict", str(exc).replace("\n", "; "))
        ]
    return registry.angles.get(angle_id), []
