"""Signal-record schema: agent kinds, category relations, verdicts and the column contracts.

Split from signal_record.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

__all__ = [
    "AgentKind",
    "CategoryRelation",
    "Verdict",
    "SIGNAL_RECORD_COLUMNS",
    "VERDICT_COLUMNS",
    "HOOK_CELL_COLUMN",
    "SIGNAL_COLUMN",
    "SIGNAL_FIT_COLUMN",
    "SIGNAL_VIRALITY_COLUMN",
    "JUDGE_COLUMNS",
    "RECORD_COLUMNS",
    "has_record_columns",
    "missing_record_columns",
]


class AgentKind:
    """What the word "agent" denotes in this row's clause."""

    AI = "ai"
    #: Insurance agents, travel agents, real-estate agents, recruiters. People.
    HUMAN = "human"
    #: The clause does not use the word at all — the common, correct case for a
    #: funding round or a leadership hire.
    NONE = "none"
    UNCLEAR = "unclear"


class CategoryRelation:
    """What this account is to us. Decided during research, not at send time."""

    PROSPECT = "prospect"
    COMPETITOR = "competitor"
    PARTNER = "partner"
    #: Ships something neighbouring — not a competitor, not a partner, and a cold
    #: pitch that ignores the overlap reads as not having looked.
    ADJACENT = "adjacent"
    #: A supervisory or standards body — it WRITES the rules the pitch appeals to.
    #: Added 2026-08-21 after the Monetary Authority of Singapore was researched, recorded
    #: ``prospect``, given ``verdict: send``, and staged into the exec list on a clause
    #: describing MAS's *own* published agentic-AI safeguards. The body then argued that
    #: governance unlocks an enterprise deal. Nothing objected: the vocabulary had no word
    #: for "this account is the regulator", so the only available answer was ``prospect``,
    #: and a fail-closed field cannot fail closed on a value it cannot represent.
    #: This is the same fix as :class:`Verdict` itself — a defect becomes detectable only
    #: once the record can say it.
    REGULATOR = "regulator"
    UNCLEAR = "unclear"


class Verdict:
    SEND = "send"
    #: The account is real and the seat is right, but this clause cannot carry the
    #: pitch. Goes back to research, not to the sequencer.
    REANGLE = "re-angle"
    DROP = "drop"


SIGNAL_RECORD_COLUMNS = (
    "signal_source_url",
    "signal_observed",
    "signal_evidence",
    "signal_subject",
    "signal_agent_kind",
    "category_relation",
)

VERDICT_COLUMNS = ("verdict", "verdict_reason")

#: The matrix cell this row's own segment + observed signal put it in, recorded at RESEARCH
#: time by the `prospect` skill rather than asserted at drafting time by the spec.
#:
#: Deliberately NOT in :data:`RECORD_COLUMNS`. That tuple defines "this list carries the
#: record at all", and a list missing any of it produces one file-level ERROR — so folding
#: this in would retroactively invalidate every list written before 2026-08-21 for a field
#: none of them could have had. It is checked where it is present and reported as absent
#: where it is not, which is the same migration shape `premise:` takes on the spec side.
#:
#: Why it exists: `hook_coverage`'s `cell-segment-fit` / `cell-signal-fit` are heuristics
#: precisely because only ONE side of the comparison is declared. The spec says which cell it
#: implements; nothing says which cell the ROW belongs to, so the check has to infer the
#: row's side from free text. Recording it upstream turns both checks into an equality test —
#: and, more importantly, moves the defect to where it is born. `prospect` already picks an
#: opening hook per account from the matrix and then throws away which cell it picked.
HOOK_CELL_COLUMN = "hook_cell"

#: The matrix SIGNAL column (only) this row's own observed why-now attests, written verbatim
#: in the matrix's own label for the row's segment grid — e.g. ``"Compliance event (audit,
#: breach)"``. Same tier as :data:`HOOK_CELL_COLUMN` and deliberately NOT in
#: :data:`RECORD_COLUMNS`, for the identical reason: folding it in would retroactively
#: invalidate every list written before this column existed.
#:
#: Why this is recorded instead of ``hook_cell`` directly: the PERSONA half of a cell is
#: already derivable from the row's own `title` (``outreach_pack_linter.persona_of``) and its
#: SEGMENT is already an enumerated column, so a row that also hand-writes `hook_cell` is
#: stating two independent facts (persona, signal) as one hand-typed string that can drift
#: from the title that names the persona. Measured 2026-08-23: of the profile's eval drafts,
#: the ones written with a hand-filled `hook_cell` already regressed to leaving it blank one
#: day later. Recording only the non-derivable atom — which signal was observed — and letting
#: `gtm_core.hook_coverage.derive_row_cell` compute the cell from
#: ``persona_of(title) x segment x signal_column`` removes that drift class by construction:
#: there is no second copy of the persona to disagree with the title.
SIGNAL_COLUMN = "signal_column"

#: Three-dimensional signal quality scoring columns (R2.1).
#: Deliberately NOT in :data:`RECORD_COLUMNS` to avoid breaking raw historical lists.
SIGNAL_FIT_COLUMN = "signal_fit"

SIGNAL_VIRALITY_COLUMN = "signal_virality"

#: The MACHINE's opinion of a row, kept in its own columns so it can never be mistaken
#: for the researcher's.
#:
#: ``verdict`` above is research-owned: written once by `prospect`, from evidence, and
#: never machine-overwritten. Until 2026-08-27 the judge wrote into that same column, so
#: a judge ``send`` silently erased a research ``re-angle`` or ``drop`` and the enrollment
#: gate then admitted the row. Three documents asserted "the judge ranks and never
#: blocks"; the artifact did the opposite, because one column had two writers and the
#: later one won.
#:
#: ``judge_calibrated`` is deliberately tri-state — ``"true"`` / ``"false"`` / ``""`` for
#: never-checked — preserving the None-vs-False distinction on disk. "Nobody asked whether
#: this judge has been measured" and "we asked, and it has not been" are different facts,
#: and only the second is evidence of anything.
#:
#: Deliberately NOT in :data:`RECORD_COLUMNS`, on the same reasoning as
#: :data:`SIGNAL_COLUMN`: that tuple defines "this list carries the research record at
#: all", so folding these in would retroactively fail every list written before a judge
#: existed, for fields none of them could have had.
#:
#: ``judge_defect_class`` (added 2026-09-03) is the NORMALISED class — the routing key.
#: ``judge_verdict_reason`` prefers the evidence phrase, so on real lists it is mostly
#: email-body text and cannot say whether a drop meant "wrong argument" or "wrong company".
JUDGE_COLUMNS = ("judge_verdict", "judge_verdict_reason", "judge_calibrated", "judge_defect_class")

RECORD_COLUMNS = SIGNAL_RECORD_COLUMNS + VERDICT_COLUMNS


def has_record_columns(fieldnames: list[str] | tuple[str, ...] | None) -> bool:
    """Whether a CSV header carries the record at all (vs. predating it)."""
    return bool(fieldnames) and all(c in set(fieldnames or ()) for c in RECORD_COLUMNS)


def missing_record_columns(fieldnames: list[str] | tuple[str, ...] | None) -> list[str]:
    present = set(fieldnames or ())
    return [c for c in RECORD_COLUMNS if c not in present]
