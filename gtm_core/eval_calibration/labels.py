"""Label records: schema, JSONL I/O, the filled-sheet parser, and intra-rater agreement.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (label I/O,
filled-sheet parser and intra-rater agreement sections).
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ..judge_calibration import kappa_from_pairs
from .golden import (
    _MERGED_LABEL_FIELDS,
    _MERGED_SURVIVORS,
    _RETIRED_LABEL_FIELDS,
    LABEL_FIELDS,
)

__all__ = [
    "Label",
    "_parse_bool",
    "intra_rater_agreement",
    "label_from_dict",
    "labels_matching_fingerprint",
    "parse_filled_sheet",
    "read_labels",
    "validate_label_dict",
    "write_labels",
]


# --------------------------------------------------------------------------- label I/O


@dataclass(frozen=True)
class Label:
    row_id: str
    spec_sha256: str
    csv_sha256: str
    send_it: bool
    touch: int = 1
    #: Does the opening fact earn its place — would this email be worse without THIS fact,
    #: or would the sentence after it read the same under a different one? Merges what were
    #: three separate fields through 2026-09-01 (`fact_creates_problem`, `fact_supports_pitch`,
    #: `bridge_depends_on_fact`) — see LABEL_FIELDS and `_MERGED_LABEL_FIELDS`. A record
    #: carrying only the old keys derives this at load time in `label_from_dict`; it is
    #: never written back into a file that didn't already have it.
    fact_earns_its_place: bool | None = None
    frame_fits_seat: bool | None = None
    right_person: bool | None = None
    #: Does the email stay inside what the sender can stand behind — no capability claimed
    #: beyond its registry `status`, no figure without a `measured` proof? Added 2026-09-24
    #: with the fact registry, and migration-safe for the same reason `account_fit` was:
    #: every label file written before it loads as None, which is "not answered".
    claim_within_status: bool | None = None
    #: The one ACCOUNT-scoped judgment on the label. True = the company is a fine
    #: prospect and whatever is wrong here is wrong with the *email*; False = do not
    #: contact this company regardless of what the copy says; None = not answered.
    #:
    #: `None` never disqualifies, which is what makes adding this field migration-safe:
    #: every label file written before 2026-08-23 loads as "no account-level evidence"
    #: rather than as an accusation. Re-collection happens on the next sheet.
    account_fit: bool | None = None
    note: str = ""
    prefilled: bool = False
    #: This body was re-composed by the repair loop, not authored cold. Excluded from the
    #: holdout for the same reason `prefilled` is, one step downstream: validating the
    #: judge on copy the judge shaped is circular. Still labeled, and reported as its own
    #: stratum, so the repair loop's effect on quality stays measurable.
    repaired: bool = False
    injected: bool = False
    injected_rule: str | None = None
    labeled_at: str = ""

    def to_dict(self) -> dict:
        # Sub-checks come from LABEL_FIELDS, not spelled out here — a field added to that
        # tuple reaches every writer without a second edit. Note the consequence: reading a
        # legacy file (old fact_* keys) and writing it back emits the survivor key only,
        # forward-migrating the file in place. Fine for a working labels file; never do
        # this to a sealed holdout — see the test that pins that.
        return {
            "row_id": self.row_id,
            "spec_sha256": self.spec_sha256,
            "csv_sha256": self.csv_sha256,
            "touch": self.touch,
            **{f: getattr(self, f) for f in LABEL_FIELDS},
            "send_it": self.send_it,
            "note": self.note,
            "prefilled": self.prefilled,
            "repaired": self.repaired,
            "injected": self.injected,
            "injected_rule": self.injected_rule,
            "labeled_at": self.labeled_at,
        }


_REQUIRED_LABEL_FIELDS = ("row_id", "spec_sha256", "csv_sha256", "send_it")


def validate_label_dict(d: dict) -> list[str]:
    """Hand-rolled schema check (no jsonschema dependency — stdlib-only, matching every
    sibling ledger module). Returns problem strings; empty means valid."""
    problems = []
    for f in _REQUIRED_LABEL_FIELDS:
        if f not in d:
            problems.append(f"missing required field {f!r}")
    if "send_it" in d and not isinstance(d["send_it"], bool):
        problems.append(f"send_it must be boolean, got {type(d['send_it']).__name__}")
    for f in (*LABEL_FIELDS, *_MERGED_LABEL_FIELDS):
        if f in d and d[f] is not None and not isinstance(d[f], bool):
            problems.append(f"{f} must be boolean or null, got {type(d[f]).__name__}")
    # A retired field is a hard error, never ignored. `label_from_dict` reads with `.get`,
    # so a pre-rename record would otherwise load as "not answered" — and its value means
    # the OPPOSITE of the field that replaced it, which is worse than missing.
    for old, new in _RETIRED_LABEL_FIELDS.items():
        if old in d:
            problems.append(
                f"{old!r} was renamed to {new!r} on 2026-08-21 and its polarity INVERTED "
                f"(Y now means the pitch survives the fact, not that it is refuted). "
                f"Migrate the record — do not rename the key alone."
            )
    # A merged field is NOT an error to carry — that is the whole point of the forward
    # map. It IS an error to carry an answered old field AND an answered survivor at once:
    # two answers to one question cannot be silently reconciled, and picking one over the
    # other would hide which answer actually came from the operator.
    survivors_answered = {
        new for old, new in _MERGED_LABEL_FIELDS.items() if old in d and d[old] is not None
    }
    for survivor in survivors_answered:
        if survivor in d and d[survivor] is not None:
            old_keys = ", ".join(
                repr(old) for old, new in _MERGED_LABEL_FIELDS.items() if new == survivor
            )
            problems.append(
                f"{survivor!r} was merged from {old_keys} and this record carries an "
                f"answered value for both. Two answers to one question cannot be "
                f"reconciled automatically — keep one and drop the other."
            )
    return problems


def _merged_value(d: dict, survivor: str) -> bool | None:
    """The survivor's value: itself if present, else derived from whichever of its
    retired predecessors were answered. False if ANY answered predecessor is False (the
    fact failed that reading), True if every answered predecessor is True, None if none
    were answered — NOT `all([])`, which is vacuously True and would score a wholly
    unanswered row as a pass.
    """
    if survivor in d and d[survivor] is not None:
        return d[survivor]
    answered = [
        d[old]
        for old, new in _MERGED_LABEL_FIELDS.items()
        if new == survivor and old in d and d[old] is not None
    ]
    if not answered:
        return None
    return all(answered)


def label_from_dict(d: dict) -> Label:
    problems = validate_label_dict(d)
    if problems:
        raise ValueError(f"invalid label record: {'; '.join(problems)}")
    subchecks = {
        f: _merged_value(d, f) if f in _MERGED_SURVIVORS else d.get(f) for f in LABEL_FIELDS
    }
    return Label(
        row_id=d["row_id"],
        spec_sha256=d["spec_sha256"],
        csv_sha256=d["csv_sha256"],
        touch=d.get("touch", 1),
        **subchecks,
        send_it=d["send_it"],
        note=d.get("note", ""),
        prefilled=d.get("prefilled", False),
        repaired=d.get("repaired", False),
        injected=d.get("injected", False),
        injected_rule=d.get("injected_rule"),
        labeled_at=d.get("labeled_at", ""),
    )


def read_labels(path: Path) -> list[Label]:
    """Read a labels-<date>.jsonl file. Skips blank lines; raises on a malformed record
    rather than silently dropping it — a bad label file is worth stopping on, not on."""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        out.append(label_from_dict(json.loads(line)))
    return out


def write_labels(labels: Sequence[Label], path: Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "\n".join(json.dumps(label_.to_dict()) for label_ in labels) + "\n", encoding="utf-8"
    )
    return out


def labels_matching_fingerprint(
    labels: Sequence[Label], *, spec_sha256: str, csv_sha256: str
) -> list[Label]:
    """Labels whose fingerprint still matches the given spec/csv bytes — the same
    invalidate-on-edit contract ``merge_render_linter``'s QA record uses. A label whose
    fingerprint has gone stale is excluded, never silently treated as still valid."""
    return [
        label_
        for label_ in labels
        if label_.spec_sha256 == spec_sha256 and label_.csv_sha256 == csv_sha256
    ]


# --------------------------------------------------------------------------- filled-sheet parser

#: `#{2,3}` accepts both the pre-B1 flat sheet (`## Row N — \`id\``) and the spec-major
#: sheet (`### Row N — \`id\`` nested under a `## Body` group) — sheets already on disk
#: use the flat form, so both must keep parsing.
_ROW_HEADER_RE = re.compile(r"^#{2,3} Row\s+(\d+)\s+—\s+`([0-9a-f]{16})`", re.M)
#: Ends a row's block at whichever comes first: the NEXT row header, or the next `## Body`
#: group header. Slicing only at row headers would fold a following group's shared
#: prose into the last row's block, and `dict(_FIELD_RE.findall(...))` keeps the LAST
#: match for a repeated key — a backticked-looking phrase in shared prose could then
#: silently overwrite a real answer.
_SECTION_HEADER_RE = re.compile(r"^#{2,3} (?:Row|Body)\s+\d+\s+—", re.M)
_FIELD_RE = re.compile(r"`(\w+):`\s*([^\s`]*)")
_NOTE_RE = re.compile(r"`note:`[ \t]*(.*)")

_TRUE = {"y", "yes", "true", "1"}
_FALSE = {"n", "no", "false", "0"}
_SKIP = {"-", "--", "na", "n/a", "skip", ""}


def _parse_bool(raw: str, *, field: str, row: str) -> bool | None:
    v = (raw or "").strip().lower().strip("_")
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    if v in _SKIP:
        return None
    raise ValueError(f"row {row}: cannot read {field}={raw!r} — use Y, N, or -")


def parse_filled_sheet(
    text: str, *, spec_sha256: str = "", csv_sha256: str = "", prefilled_ids: Sequence[str] = ()
) -> list[Label]:
    """Read a filled-in labeling sheet back into :class:`Label` records.

    **Fails loudly, never silently.** An unreadable answer raises rather than being dropped
    or coerced — a label file that quietly lost rows would corrupt every statistic computed
    from it while looking complete, which is the failure mode this whole program exists to
    stop. A row whose ``send_it`` is still blank is skipped as *not yet labeled* (that is a
    legitimate half-finished session), but any row with a malformed value is an error.

    ``prefilled_ids`` marks which rows were rendered with a suggestion, so each label
    records whether it was authored cold or corrected — the two are not interchangeable
    evidence and downstream analysis must be able to tell them apart.
    """
    prefilled = set(prefilled_ids)
    out: list[Label] = []
    headers = list(_ROW_HEADER_RE.finditer(text))
    # Every section boundary — row AND group headers — so a row's block ends at whichever
    # comes first, never bleeding into a following group's shared prose.
    section_starts = sorted(m.start() for m in _SECTION_HEADER_RE.finditer(text))
    for m in headers:
        row_id = m.group(2)
        next_section = next((s for s in section_starts if s > m.start()), len(text))
        block = text[m.end() : next_section]
        fields = dict(_FIELD_RE.findall(block))
        if "send_it" not in fields:
            raise ValueError(f"row {row_id}: no `send_it:` field found in its block")
        send_raw = fields.get("send_it", "")
        send = _parse_bool(send_raw, field="send_it", row=row_id)
        if send is None:
            continue  # not yet labeled — a partial session is allowed
        note_m = _NOTE_RE.search(block)
        # Loop over LABEL_FIELDS rather than one hardcoded kwarg per field — a field added
        # to that tuple reaches this parser without a second edit here (the defect that
        # cost `bridge_depends_on_fact` its export-handler answer on 2026-09-01, see
        # tests/test_labeler_build_guards.py). A sheet still using a pre-merge field name
        # (e.g. `fact_creates_problem:`) is simply not asked for by this loop and its
        # value is dropped, not merged — merging belongs to `label_from_dict`, which reads
        # a *record*; a markdown sheet has no way to express which of three retired
        # questions produced which answer, so re-rendering is the correct fix, not a
        # markdown-layer merge.
        subchecks = {f: _parse_bool(fields.get(f, ""), field=f, row=row_id) for f in LABEL_FIELDS}
        label = Label(
            row_id=row_id,
            spec_sha256=spec_sha256,
            csv_sha256=csv_sha256,
            send_it=send,
            note=(note_m.group(1).strip() if note_m else ""),
            prefilled=row_id in prefilled,
        )
        # LABEL_FIELDS is computed at runtime, so the sub-check keys are dynamic; replace()
        # applies them to the frozen record exactly as construction-time kwargs would.
        out.append(replace(label, **subchecks))
    return out


# --------------------------------------------------------------------------- intra-rater agreement


def intra_rater_agreement(labels: Sequence[Label]) -> dict:
    """Agreement of the labeler with THEMSELVES, from duplicated rows.

    The sheet can carry the same email twice (unmarked). Because a duplicate shares its
    ``row_id``, a repeat shows up here as two labels with one id.

    **This number is the ceiling on the whole program.** A judge cannot meaningfully score
    better against the operator than the operator scores against themselves: at 80%
    self-agreement, a judge at 85% is already at the noise floor, and the PRD's κ ≥ 0.6 bar
    is measuring the target's inconsistency rather than the judge's skill. Without it, a
    disappointing validation run is unattributable — weak judge or noisy target, no way to
    tell.
    """
    by_id: dict[str, list[Label]] = defaultdict(list)
    for label_ in labels:
        by_id[label_.row_id].append(label_)
    repeats = {rid: ls for rid, ls in by_id.items() if len(ls) > 1}
    # The control that separates "changed their mind" from "the email changed": a repeat whose
    # labels were made against different spec/csv bytes is not a repeat. Excluded and counted
    # — silently pooling them lifted the 2026-09-01 self-κ from −0.50 to −0.32.
    mismatch = {
        rid
        for rid, ls in repeats.items()
        if len({(label_.spec_sha256, label_.csv_sha256) for label_ in ls}) > 1
    }
    repeats = {rid: ls for rid, ls in repeats.items() if rid not in mismatch}
    empty = {
        "duplicate_rows": 0,
        "agreements": 0,
        "agreement": None,
        "disagreed_rows": [],
        "fingerprint_mismatch": len(mismatch),
        "n": 0,
        "kappa": None,
        "yes_to_no": 0,
        "no_to_yes": 0,
    }
    if not repeats:
        return empty
    agree = [rid for rid, ls in repeats.items() if len({label_.send_it for label_ in ls}) == 1]
    disagree = sorted(set(repeats) - set(agree))
    pairs: list[tuple[bool, bool]] = []
    yes_to_no = no_to_yes = 0
    for ls in repeats.values():
        first, second = sorted(ls, key=lambda label_: label_.labeled_at or "")[:2]
        pairs.append((bool(first.send_it), bool(second.send_it)))
        if first.send_it and not second.send_it:
            yes_to_no += 1
        elif second.send_it and not first.send_it:
            no_to_yes += 1
    return {
        **empty,
        "duplicate_rows": len(repeats),
        "agreements": len(agree),
        "agreement": len(agree) / len(repeats),
        "disagreed_rows": disagree,
        "n": len(repeats),
        "kappa": kappa_from_pairs(pairs),
        "yes_to_no": yes_to_no,
        "no_to_yes": no_to_yes,
    }
