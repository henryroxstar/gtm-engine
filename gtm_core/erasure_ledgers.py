"""The erasure's chained ledgers: ``dispatch-intents.jsonl`` and ``history.jsonl`` (PRD-081 GE-R3 step 5).

Run by ``gtm_core.erasure``, whose docstring states the order. The two file shapes (the side file and
the erasure-log record) have one home, the ``gtm_core.ledger_redaction`` docstring; this module writes
them and restates no field list. One record per line: a line the log already records for another
erasure is refused (:class:`gtm_core.erasure_subject.ErasureEscalation`), never written.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from gtm_core.append_only import append
from gtm_core.erasure_subject import (
    LEDGER_ADDRESS_KEYS,
    ErasureEscalation,
    ErasureRefused,
    Receipt,
    Subject,
)
from gtm_core.fsio import atomic_write_text
from gtm_core.ledger_lock import locked_ledger
from gtm_core.ledger_redaction import (
    LIST_PII_FIELDS,
    REDACTED_PII_FIELDS,
    _load_erasure_records,
    is_redacted_value,
    kept_projection_sha256,
    ledger_key,
    legacy_ledger_key,
    redacted_side_path,
)
from gtm_core.ledger_verify import verify_chain
from gtm_core.ledgers import _cut_torn_tail, _line_sha256, jsonl_lines
from gtm_core.optout_sets import optout_key, optout_sets

_logger = logging.getLogger(__name__)

#: One home with the person search's own-address fields (``erasure_subject.ADDRESS_KEYS`` holds them).
_SCALAR_ADDRESS_KEYS = LEDGER_ADDRESS_KEYS
_TEXT_KEYS = ("subject", "snippet")


def _names_line(rec: dict, subject: Subject) -> bool:
    for key in REDACTED_PII_FIELDS & rec.keys():
        value = rec[key]
        if isinstance(value, list) and any(subject.is_address(v) for v in value):
            return True
        if key in _TEXT_KEYS and isinstance(value, str) and subject.in_text(value):
            return True
        if subject.is_address(value):
            return True
    return False


def _redact(rec: dict, subject: Subject, eid: str, line: int) -> tuple[dict, list[str]]:
    """The fixed redacted shape of one line: the person's addresses and the row's own text."""
    out, keys = dict(rec), []
    placeholder = f"erased:{eid}:{line}"
    for key in sorted(REDACTED_PII_FIELDS & rec.keys()):
        value = rec[key]
        if key in LIST_PII_FIELDS and isinstance(value, list):
            new = [placeholder if subject.is_address(v) else v for v in value]
        elif key in _SCALAR_ADDRESS_KEYS and subject.is_address(value):
            new = placeholder if key == "recipient_key" else "[REDACTED]"
        elif key in _TEXT_KEYS and isinstance(value, str) and value:
            new = "[REDACTED]"
        else:
            continue
        if new != value:
            out[key] = new
            keys.append(key)
    out["redacted"], out["erasure_id"] = True, eid
    return out, keys


def _history_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    if path.is_file():
        # "\n" only (verify finding C1): a row whose text holds U+2028 is still read, so its open
        # opt-out is seen and the mirror's only source is never redacted
        for line in jsonl_lines(path.read_text(encoding="utf-8")):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def open_optouts(company_dir: Path) -> set[str]:
    """This company's open opt-outs, keyed as the DNC dispatcher keys them. Moved here from
    ``gtm_core.erasure`` (2026-11-16, its file-length ceiling): it reads the chained history."""
    detected, unreadable, added, _ = optout_sets(_history_rows(company_dir / "history.jsonl"))
    return (detected | unreadable) - added


def _is_open_optout(rec: dict, open_set: set[str]) -> bool:
    event = str(rec.get("event") or "")
    return event.startswith(("optout", "dnc")) and optout_key(rec.get("email")) in open_set


@dataclass
class _Plan:
    lines: list[str]
    changes: dict[int, tuple[dict, list[str], str]]  # line -> (new row, keys, original sha)
    new_records: list[int]  # lines the log does not hold yet
    left_readable: int = 0
    #: Lines this erasure already redacted (a resume): their side-file entries, from the log's pins.
    finished: dict[int, dict] = field(default_factory=dict)
    #: Lines whose record is keyed by the bare file name (written before the A-F7 fix): their
    #: side-file entry keeps that key, so it binds to the record the log already holds.
    key_of: dict[int, str] = field(default_factory=dict)


def _pins_this_line(pins: tuple[str, str, str], rec: dict, raw: str) -> bool:
    """Whether a record keyed by the bare file name was written for THIS line, not for the same line
    number of another company's ledger that shared the key: its hashes match the line as it was
    written, or the line is redacted under its erasure id and keeps its kept projection."""
    eid = pins[0]
    if _line_sha256(raw) == pins[1]:
        return True
    keys = sorted(k for k in REDACTED_PII_FIELDS & rec.keys() if _holds_redaction(rec[k], eid))
    redacted = rec.get("redacted") is True and rec.get("erasure_id") == eid
    return redacted and kept_projection_sha256(rec, keys, eid) == pins[2]


def _records(log: Path) -> dict:
    """What the log pins for each line, read as the verifier reads it (a contradicted line pins the
    empty id, so it reads as recorded for another erasure). A log that exists and cannot be read in
    full refuses: a writer that cannot tell which lines are recorded must not write a line's second."""
    if not log.exists():
        return {}
    records, problems = _load_erasure_records(log)
    if problems:
        raise ErasureRefused(
            f"the erasure log cannot be read in full ({problems[0]}); nothing was written"
        )
    return records


def plan_ledger(
    path: Path, subject: Subject, eid: str, ws: str, log: Path, open_set: set[str]
) -> _Plan:
    """What the ledger needs, read-only. Raises :class:`ErasureEscalation` for an unrecordable line.
    Lines are split on ``"\\n"`` only (``jsonl_lines``), as the verifier reads them: a raw U+2028 inside
    a row's text is part of that row (verify finding C1)."""
    lines = jsonl_lines(path.read_text(encoding="utf-8")) if path.is_file() else []
    recorded = _records(log)
    ledger, legacy = ledger_key(path), legacy_ledger_key(path)
    plan = _Plan(lines, {}, [])
    for n, raw in enumerate(lines, start=1):
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        key, pins = ledger, recorded.get((ws, ledger, n))
        if pins is None and legacy is not None:
            old = recorded.get((ws, legacy, n))
            if old is not None and _pins_this_line(old, rec, raw):
                key, pins = legacy, old  # recorded before the A-F7 fix: read, never recorded twice
                plan.key_of[n] = key
        names = _names_line(rec, subject)
        if pins is not None and pins[0] != eid:
            if names:
                raise ErasureEscalation(
                    f"{ledger} line {n} names this person and is already recorded for another "
                    "erasure; one line cannot be recorded twice, so a person decides. Nothing was "
                    "written."
                )
            continue
        if pins is None and not names:
            continue
        if pins is None and rec.get("redacted") is True:
            raise ErasureEscalation(
                f"{ledger} line {n} is already redacted with no record; a person decides."
            )
        if pins is None and _is_open_optout(rec, open_set):
            plan.left_readable += 1
            continue
        if pins is not None and rec.get("redacted") is True and rec.get("erasure_id") == eid:
            # finished by an earlier run of this erasure; its side-file entry may still be missing
            keys = sorted(
                k for k in REDACTED_PII_FIELDS & rec.keys() if _holds_redaction(rec[k], eid)
            )
            plan.finished[n] = _entry(n, eid, ws, key, pins[1], pins[2], keys)
            continue
        new, keys = _redact(rec, subject, eid, n)
        orig = _line_sha256(raw)
        if pins is not None and (orig, kept_projection_sha256(new, keys, eid)) != pins[1:]:
            raise ErasureEscalation(
                f"{ledger} line {n} no longer matches its record; a person decides."
            )
        plan.changes[n] = (new, keys, orig)
        if pins is None:
            plan.new_records.append(n)
    return plan


def _holds_redaction(value: object, eid: str) -> bool:
    if isinstance(value, list):
        return any(is_redacted_value(v, eid) for v in value)
    return is_redacted_value(value, eid)


def _entry(n: int, eid: str, ws: str, ledger: str, orig: str, kept: str, keys: list[str]) -> dict:
    """One side-file entry (the shape ``gtm_core.ledger_redaction`` states; the log record is it
    without ``redacted_keys``)."""
    return {
        "line": n,
        "erasure_id": eid,
        "workspace_id": ws,
        "ledger": ledger,
        "original_sha256": orig,
        "kept_sha256": kept,
        "redacted_keys": keys,
    }


def _append_log(log: Path, records: list[dict]) -> None:
    if not records:
        return
    log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = "".join(json.dumps(r, sort_keys=True) + "\n" for r in records)
    append(log, data, torn="terminate", fsync=True, create_mode=0o600)
    os.chmod(log, 0o600)


def _verified(path: Path, log: Path, receipt: Receipt) -> None:
    """The chain verifier's result for one ledger this job rewrote, into the receipt (PRD §6, verify
    fix R16 2026-11-16), read under the same lock, so it is the chain this job left."""
    result = verify_chain(path, erasure_log=log)
    receipt.ledger_verification.append(
        {
            "ledger": ledger_key(path),
            "ok": result.ok,
            "redacted_lines": len(result.redacted),
            "breaks": [[n, why] for n, why in result.breaks[:20]],
        }
    )
    if not result.ok:
        _logger.error(
            "erasure %s: the chain of %s does not verify after the erasure (%d break(s)). Next: run "
            "python -m gtm_core.ledger_verify on it with this workspace's erasure log",
            receipt.erasure_id,
            ledger_key(path),
            len(result.breaks),
        )


def apply_ledger(
    path: Path, subject: Subject, eid: str, ws: str, log: Path, open_set: set[str], receipt: Receipt
) -> bool:
    """Step 5 for one ledger, under the appender's lock: log, ledger, then side file; then, on every
    real run, the chain verifier's result into the receipt (``GE-R16``) — whether or not this run
    changed the ledger, so a resumed run verifies what its stopped run rewrote (review of 9a7987ad,
    finding 2). Returns whether it wrote anything."""
    if not path.is_file():
        return False
    with locked_ledger(path, create=not receipt.dry_run):
        wrote = _apply_locked(path, subject, eid, ws, log, open_set, receipt)
        if not receipt.dry_run:
            _verified(path, log, receipt)
    return wrote


def _apply_locked(
    path: Path, subject: Subject, eid: str, ws: str, log: Path, open_set: set[str], receipt: Receipt
) -> bool:
    """:func:`apply_ledger`'s work, with the appender's lock held."""
    if not receipt.dry_run:
        _cut_torn_tail(path)  # a killed writer's fragment is never rewritten in as a line
    plan = plan_ledger(path, subject, eid, ws, log, open_set)
    receipt.optouts_left_readable += plan.left_readable
    receipt.add("ledger_lines", len(plan.changes))
    if receipt.dry_run or not (plan.changes or plan.finished):
        return False
    ledger, stamp = ledger_key(path), datetime.now(UTC).isoformat()
    entries = dict(plan.finished)
    for n, (new, keys, orig) in plan.changes.items():
        kept = kept_projection_sha256(new, keys, eid)
        entries[n] = _entry(n, eid, ws, plan.key_of.get(n, ledger), orig, kept, keys)
    _append_log(
        log,
        [
            {k: v for k, v in entries[n].items() if k != "redacted_keys"} | {"recorded_at": stamp}
            for n in plan.new_records
        ],
    )
    out = list(plan.lines)
    for n, (new, _keys, _orig) in plan.changes.items():
        text = json.dumps(new, ensure_ascii=False)
        short = len(plan.lines[n - 1].encode("utf-8")) - len(text.encode("utf-8"))
        out[n - 1] = text + " " * max(0, short)  # never shorter: the shrink watch stays quiet
    if len(plan.lines) in plan.changes:
        marker = {
            "kind" if path.name.startswith("dispatch") else "event": "gdpr_erasure_applied",
            "erasure": eid,
            "prev_sha256": _line_sha256(plan.lines[-1]),
            "ts": stamp,
        }
        out.append(json.dumps(marker, ensure_ascii=False))
    if plan.changes:
        atomic_write_text(path, "\n".join(out) + "\n", mode=0o600)
    side = redacted_side_path(path)
    held = json.loads(side.read_text(encoding="utf-8"))["redactions"] if side.is_file() else []
    lines_held = {e.get("line") for e in held}
    held += [e for n, e in sorted(entries.items()) if n not in lines_held]
    atomic_write_text(side, json.dumps({"redactions": held}, indent=2), mode=0o600)
    return True
