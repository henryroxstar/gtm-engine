"""Archetype and segment-register render rules.

Split from rules_render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re

from ..model import EmailBlock, Touch, Violation
from ..text import ARCHETYPES, ENTERPRISE_NEVER_RE, STARTUP_MAX_WORDS

__all__ = [
    "_DATED_RE",
    "_ARCHETYPE_RE",
    "lint_archetype",
    "lint_segment_register",
]


#: A year or a month name — the cheap, checkable half of "named, dated, external referent".
#: Reported by `--craft-report`, deliberately never a rule: measured 2026-09-22, ZERO of 596
#: live touch-1 openers carry one, so a gate would fail the entire corpus on day one and a WARN
#: nobody can clear is a WARN everybody learns to skip (the same argument that kept
#: `signal-column-undeclared` at WARN until it was retired, one step further). It also does not
#: separate the two
#: batches — both are 100% — so it is not evidence about WHICH copy is better. It is the
#: distance from the shape `email-sequence/body_template.md` now asks for, and that is all.
_DATED_RE = re.compile(
    r"\b(?:19|20)\d{2}\b|\b(?:January|February|March|April|May|June|July|August|September"
    r"|October|November|December)\b",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------- 2026-10-09 register

#: ``archetype: problem, plan, breakup`` in the front block — one shape per touch, in touch
#: order. Read over the declaration surface like every other front-block line.
_ARCHETYPE_RE = re.compile(r"^\**archetype\**:\**\s*(?P<value>.+?)\s*$", re.MULTILINE | re.I)


def lint_archetype(spec_text: str, touches: list[Touch]) -> list[Violation]:
    """``archetype-missing`` / ``archetype-repeat`` (WARN) — the touch rotation, declared.

    `voice-rules.toml` `[archetype]` has said since 2026-10-09 that touch 1 is the problem (or the
    batch's philosophy variant), touch 2 the plan or the proof, the last a direct ask or a clean
    breakup — and that touch 2 never re-states touch 1. Nothing read it. A spec now declares the
    shape it used, one word per touch, and this rule checks the declaration against the
    rotation: missing or off-list is `archetype-missing`, the same shape per touch is
    `archetype-repeat`. WARN, with `angle-missing`'s precedent: the fleet's specs predate the
    field, and a WARN that names what it cannot check beats a silent pass.
    """
    from gtm_core.hook_coverage.declared import declaration_surface

    if not touches:
        return []
    m = _ARCHETYPE_RE.search(declaration_surface(spec_text or ""))
    if not m:
        return [
            Violation(
                "WARN",
                "SPEC",
                "archetype-missing",
                "no `archetype:` line — declare one shape per touch (voice-rules `[archetype]`: "
                + "; ".join(f"touch{n}={'/'.join(a)}" for n, a in ARCHETYPES.items())
                + "), so the rotation can be checked",
            )
        ]
    declared = [x.strip().lower() for x in re.split(r"[,\s]+", m.group("value")) if x.strip()]
    out: list[Violation] = []
    if len(declared) != len(touches):
        out.append(
            Violation(
                "WARN",
                "SPEC",
                "archetype-missing",
                f"`archetype:` names {len(declared)} shape(s) for {len(touches)} touch(es)",
            )
        )
    last_n = max(ARCHETYPES)
    for i, shape in enumerate(declared, start=1):
        allowed = ARCHETYPES.get(min(i, last_n), ())
        if shape not in allowed:
            out.append(
                Violation(
                    "WARN",
                    "SPEC",
                    "archetype-missing",
                    f"touch {i} declares {shape!r}; touch {min(i, last_n)} allows {'/'.join(allowed)}",
                )
            )
        if i > 1 and shape == declared[i - 2]:
            out.append(
                Violation(
                    "WARN",
                    "SPEC",
                    "archetype-repeat",
                    f"touch {i} repeats touch {i - 1}'s shape ({shape!r}) — the rotation is the "
                    f"point; touch 2 names what is in the artifact, it does not re-state the problem",
                )
            )
    return out


def lint_segment_register(b: EmailBlock, segment: str | None) -> list[Violation]:
    """``segment-register`` — the startup and enterprise registers, held apart.

    `voice-rules.toml` `[segment]`: a founder gets the seller's scene in the short shape and may
    be offered the free tier; an enterprise seat gets its region's anchor and never a price or a
    time-to-ship. The row's own `segment` column says which register it reads, so this is a
    render-path rule. ERROR for the enterprise leak (a vendor pitch in a reviewer's inbox), WARN
    for the long startup body (a length, not a lie).
    """
    seg = (segment or "").strip().lower()
    if seg == "enterprise":
        m = ENTERPRISE_NEVER_RE.search(b.body)
        if m:
            return [
                Violation(
                    "ERROR",
                    b.label,
                    "segment-register",
                    f"enterprise row, body says {m.group(0)!r} — price, free tier and time-to-ship "
                    f"belong to the startup register; the anchor sentence carries this one",
                )
            ]
        return []
    if seg == "startup":
        lines = [ln.strip() for ln in b.body.splitlines() if ln.strip()]
        inner = lines[1:-1] if len(lines) > 2 else lines
        wc = len(" ".join(inner).split())
        if wc > STARTUP_MAX_WORDS:
            return [
                Violation(
                    "WARN",
                    b.label,
                    "segment-register",
                    f"startup row, {wc} words (target <= {STARTUP_MAX_WORDS}) — the founder shape "
                    f"is signal, problem, help offer and nothing else",
                )
            ]
    return []
