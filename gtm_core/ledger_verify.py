"""Verify the tamper-evident hash-chain on a JSONL ledger (NIST AU-9).

Each chained ledger line carries ``prev_sha256`` = SHA-256 of the *previous* raw line (newline
stripped), or ``"GENESIS"`` for the first chained line. Editing any earlier line changes its hash
and breaks the following link, so a silent after-the-fact edit is detectable.

Backwards compatible: ledgers written before the chain existed have a leading run of lines with no
``prev_sha256``. The verifier skips that legacy prefix and enforces every link from the first
chained record onward (its ``prev_sha256`` must match the hash of the immediately preceding raw
line, or ``"GENESIS"`` when it is the very first line of the file).

Accepted gaps: a row that was appended unchained *after* the chain started (a hand-written append
that bypassed ``Ledgers``) is a break. When such a row is known and documented, it may be listed in
a sidecar ``<ledger>.accepted-gaps.json`` — ``{"accepted": [{"line": N, "sha256": "<hash of the
raw line>", "reason": "..."}]}``. An entry excuses exactly that row at exactly that line and only
the "missing prev_sha256" finding: an edited or moved row, an entry that matches nothing, or an
unreadable sidecar is itself a break. **Who writes that file: a person, by hand, outside any agent
session.** This repo holds no writer for it, and both permission layers refuse it to the brain —
``agent.protected_state`` by name on every run, ``agent.ledger_guard`` by name, glob and enclosing
folder on a confined one — so no hosted run can create one. That is the intended path and not an
obstacle to route around: documenting a gap is an operator's judgement, so the operator writes the
file in their own editor. (`agent.protected_state` folds case with ``str.casefold``, removes quotes
and escapes with ``shlex``, expands braces, replaces variables and substitutions with ``*``, and judges
every redirect target and write-program operand as pure text, enforced before any allow rule on
operator sessions by ``agent.operator_verdict``; writing a Python script into an allowed folder and
running it remains ``D-E``'s stated residual with the AU-9 control.)

Recorded redactions (GDPR erasure, PRD-081 ``GE-R3``) are the only other excuse, and this module
decides none of it: ``gtm_core.ledger_redaction`` owns that rule whole — both file shapes, the
binding to one line, the independent witness, and what still reports a break. The chain walk here
asks it about the one line a sidecar entry names, and follows the hash it returns.

Accepted rows and excused redactions are always reported, so neither excuse is ever silent. The
ledger itself is never rewritten.

Pure stdlib; reads raw lines only (no ``Ledgers`` dependency), so it verifies any JSONL file.

Usage::

    python -m gtm_core.ledger_verify content/<profile>/<ledger>.jsonl [--json] \
        [--workspace <workspace_id>]

``--workspace`` is the only way to name the witness: a workspace id, resolved through
:func:`gtm_core.paths.resolve_erasure_log`. There is deliberately no flag that spells the log's
path out — where the log lives is the whole reason it is out of a tenant's reach (``GE-R11``).

Exit codes: ``0`` chain intact · ``1`` chain break detected · ``2`` usage/IO error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from gtm_core.ledger_redaction import (
    NotRedactable,
    Redaction,
    Witness,
    build_witness,
    load_redacted,
    no_witness,
    refusal,
)
from gtm_core.ledgers import GENESIS_HASH, _line_sha256
from gtm_core.paths import resolve_erasure_log

MAX_HEAD_LAG_LINES = 100


@dataclass(frozen=True)
class ExpectedHead:
    """Anchored ledger head fetched from Postgres ``ledger_heads`` (PRD-097 DU-R2.4)."""

    ledger_name: str
    line_count: int
    head_sha256: str
    head_hmac: str
    key_id: str
    scope: str = "single-tenant"


@dataclass
class VerifyResult:
    """Outcome of verifying one ledger file."""

    path: str
    total_lines: int = 0
    chained_from: int | None = None  # 1-indexed line where the chain starts; None if unchained
    breaks: list[tuple[int, str]] = field(default_factory=list)  # (line_no, reason)
    accepted: list[tuple[int, str]] = field(default_factory=list)  # (line_no, documented reason)
    redacted: list[tuple[int, str]] = field(default_factory=list)  # (line_no, erasure_id)
    head_status: str = "unanchored"
    head_lag_lines: int = 0

    @property
    def ok(self) -> bool:
        return not self.breaks


def accepted_gaps_path(path: Path) -> Path:
    """The sidecar listing documented unchained rows for ``path``."""
    return path.with_name(path.name + ".accepted-gaps.json")


def _load_accepted(path: Path) -> dict[int, tuple[str, str]]:
    """``{line: (sha256, reason)}`` from the sidecar; ``{}`` when there is none. Raises on a bad one."""
    side = accepted_gaps_path(path)
    if not side.is_file():
        return {}
    data = json.loads(side.read_text(encoding="utf-8"))
    out: dict[int, tuple[str, str]] = {}
    for entry in data["accepted"]:
        line, sha, reason = entry["line"], entry["sha256"], entry["reason"]
        if not (isinstance(line, int) and isinstance(sha, str) and isinstance(reason, str)):
            raise ValueError("accepted entry needs int line, str sha256, str reason")
        out[line] = (sha, reason)
    return out


def _load_sidecars(
    path: Path, result: VerifyResult
) -> tuple[dict[int, tuple[str, str]], dict[int, Redaction]]:
    try:
        accepted = _load_accepted(path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result.breaks.append((0, f"accepted-gaps file unreadable ({type(exc).__name__})"))
        accepted = {}
    try:
        redactions = load_redacted(path)
    except NotRedactable as exc:  # the redactable-ledger rule, named: ``GE-R3`` redacts two ledgers
        result.breaks.append((0, str(exc)))
        redactions = {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result.breaks.append((0, f"redacted sidecar file unreadable ({type(exc).__name__})"))
        redactions = {}
    return dict(accepted), dict(redactions)


def _apply_redaction(
    result: VerifyResult,
    line_no: int,
    record: object,
    raw_sha: str,
    unmatched_redactions: dict[int, Redaction],
    witness: Witness,
) -> str:
    """Return the outgoing effective SHA-256 for ``line_no``, excusing a fully witnessed redaction.

    The hash returned is the entry's, which ``ledger_redaction.refusal`` has just proven equal to
    the one the erasure log records for this line — so the link the verifier follows is the
    witness's.
    """
    if line_no not in unmatched_redactions:
        return raw_sha
    entry = unmatched_redactions.pop(line_no)
    refused = refusal(entry, line_no, record, raw_sha, witness)
    if refused is not None:
        result.breaks.append((line_no, refused))
        return raw_sha
    result.redacted.append((line_no, entry.erasure_id))
    return entry.orig_sha


def _verify_expected_head(
    result: VerifyResult,
    line_hashes: dict[int, str],
    last_sha: str | None,
    expected_head: ExpectedHead | None,
) -> None:
    import hmac

    from .keyed_hash import KeyedHashUnavailable, keyed_hash

    if expected_head is None:
        result.head_status = "unanchored"
        return
    payload = f"{expected_head.ledger_name}:{expected_head.line_count}:{expected_head.head_sha256}"
    try:
        computed = keyed_hash("ledger-head", payload, scope=expected_head.scope)
    except KeyedHashUnavailable:
        result.breaks.append((0, "ledger_heads head_hmac unavailable (missing GTM_PII_HASH_KEY)"))
        result.head_status = "hmac_invalid"
        return
    if not hmac.compare_digest(computed, expected_head.head_hmac):
        result.breaks.append((0, "invalid ledger_heads head_hmac"))
        result.head_status = "hmac_invalid"
        return
    if result.total_lines < expected_head.line_count:
        result.breaks.append(
            (
                result.total_lines,
                f"tail truncated: file has {result.total_lines} lines, expected >= {expected_head.line_count}",
            )
        )
        result.head_status = "truncated"
        return
    if result.total_lines == expected_head.line_count:
        if last_sha != expected_head.head_sha256:
            result.breaks.append(
                (result.total_lines, "head_sha256 mismatch at expected line_count")
            )
            result.head_status = "mismatch"
            return
        result.head_status = "ok"
        return
    lag = result.total_lines - expected_head.line_count
    anchor_sha = line_hashes.get(expected_head.line_count)
    if anchor_sha != expected_head.head_sha256:
        result.breaks.append(
            (expected_head.line_count, "anchored head_sha256 mismatch at prior line")
        )
        result.head_status = "mismatch"
        return
    if lag > MAX_HEAD_LAG_LINES:
        result.breaks.append(
            (
                result.total_lines,
                f"head lag {lag} exceeds MAX_HEAD_LAG_LINES ({MAX_HEAD_LAG_LINES})",
            )
        )
        result.head_status = "lag_exceeded"
        return
    result.head_lag_lines = lag
    result.head_status = "ok_with_lag"


def verify_chain(
    path: Path,
    *,
    erasure_log: Path | None = None,
    expected_head: ExpectedHead | None = None,
) -> VerifyResult:
    """Verify the hash-chain of ``path``. Never raises for content issues — reports them as breaks.

    ``erasure_log`` is the ``GE-R11`` witness log, which the caller resolves through
    :func:`gtm_core.paths.resolve_erasure_log`. Without it, a redaction sidecar excuses nothing.
    """
    result = VerifyResult(path=str(path))
    if not path.is_file():
        result.breaks.append((0, "file not found"))
        return result
    unmatched, unmatched_redactions = _load_sidecars(path, result)
    witness = no_witness()
    if unmatched_redactions:
        witness, problems = build_witness(path, erasure_log)
        result.breaks += [(0, problem) for problem in problems]

    prev_effective_sha: str | None = None
    last_raw_sha: str | None = None
    line_hashes: dict[int, str] = {}
    started = False  # have we reached the first chained record yet?
    with path.open("r", encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            raw = raw.rstrip("\n")
            if not raw.strip():
                # A blank interior line alters the "previous raw line" seen by the next record.
                # The appender never emits one, so treat it as a break once the chain has started.
                if started:
                    result.breaks.append((line_no, "unexpected blank line inside chain"))
                continue
            result.total_lines += 1
            last_raw_sha = _line_sha256(raw)
            line_hashes[result.total_lines] = last_raw_sha
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                if started:
                    result.breaks.append((line_no, "unparseable JSON inside chain"))
                prev_effective_sha = _line_sha256(raw)
                continue

            declared = record.get("prev_sha256") if isinstance(record, dict) else None
            if declared is None:
                pinned = unmatched.get(line_no)
                if started and pinned and pinned[0] == _line_sha256(raw):
                    del unmatched[line_no]
                    result.accepted.append((line_no, pinned[1]))
                elif started:
                    # A chained region must not regress to unchained records.
                    result.breaks.append((line_no, "missing prev_sha256 after chain started"))
                prev_effective_sha = _line_sha256(raw)
                continue

            if not started:
                started = True
                result.chained_from = line_no

            expected = GENESIS_HASH if prev_effective_sha is None else prev_effective_sha
            if declared != expected:
                result.breaks.append(
                    (
                        line_no,
                        f"prev_sha256 mismatch (declared {declared[:12]}…, expected {expected[:12]}…)",
                    )
                )
            prev_effective_sha = _apply_redaction(
                result, line_no, record, _line_sha256(raw), unmatched_redactions, witness
            )

    for line_no in sorted(unmatched):
        result.breaks.append((line_no, "accepted gap no longer matches this line"))
    for line_no in sorted(unmatched_redactions):
        result.breaks.append((line_no, "redaction sidecar entry no longer matches this line"))
    _verify_expected_head(result, line_hashes, last_raw_sha, expected_head)
    return result


def _ok_line(result: VerifyResult, path: Path) -> str:
    """The OK report. Every excuse the run granted is named here, so neither kind is ever silent."""
    span = (
        f"from line {result.chained_from}"
        if result.chained_from
        else "no chained records (legacy file)"
    )
    notes = ""
    if result.accepted:
        notes += f"; {len(result.accepted)} accepted gap(s) listed in {accepted_gaps_path(path)}"
    if result.redacted:
        rows = ", ".join(f"line {line_no} ({_shown(eid)})" for line_no, eid in result.redacted)
        notes += f"; {len(result.redacted)} redaction(s) excused: {rows}"
    return f"OK — {result.total_lines} lines, chain intact ({span}{notes})."


def _shown(erasure_id: str) -> str:
    """An ``erasure_id`` as it may appear in the operator-facing report: bounded, one line.

    The id is unbounded text the side file chose, so interpolating it raw let a newline inside it
    forge a whole report line. ``--json`` escapes it itself, so only this branch needs it.
    """
    bounded = "".join(ch if ch.isalnum() or ch in "-_.:" else "?" for ch in erasure_id[:64])
    return bounded + "…" if len(erasure_id) > 64 else bounded


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gtm_core.ledger_verify", description=__doc__)
    parser.add_argument("path", help="Path to the JSONL ledger to verify")
    parser.add_argument("--json", action="store_true", help="Emit the result as JSON")
    parser.add_argument(
        "--workspace",
        help="Workspace id whose erasure log witnesses any recorded redaction; the log path is "
        "resolved through gtm_core.paths.resolve_erasure_log, and there is deliberately no flag "
        "that names it. Without a witness a redaction sidecar excuses nothing",
    )
    parser.add_argument(
        "--check-head",
        action="store_true",
        help="Include head_status / head_lag_lines verification when expected_head is provided",
    )
    args = parser.parse_args(argv)

    path = Path(args.path)
    try:
        # §R13: a workspace id, never a path. The log's home is the whole reason it is out of a
        # tenant's reach, so it is resolved here from this process's repo root — a flag that spelt
        # the path out was compared against a resolver seeded from that path's own prefix, which
        # accepted any `<anywhere>/data/erasure/<segment>/erasure-log.jsonl`.
        erasure_log = resolve_erasure_log(args.workspace) if args.workspace else None
    except ValueError as exc:
        print(f"ledger-verify: {exc}", file=sys.stderr)
        return 2
    result = verify_chain(path, erasure_log=erasure_log)

    if args.json:
        payload = asdict(result)
        payload["ok"] = result.ok
        print(json.dumps(payload, ensure_ascii=False))
    elif not path.is_file():
        print(f"ledger-verify: {args.path}: file not found", file=sys.stderr)
        return 2
    elif result.ok:
        print(_ok_line(result, path))
    else:
        print(f"BREAK — {len(result.breaks)} issue(s) in {args.path}:", file=sys.stderr)
        for line_no, reason in result.breaks:
            print(f"  line {line_no}: {reason}", file=sys.stderr)

    return 0 if result.ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
