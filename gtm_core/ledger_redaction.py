"""The one excuse the ledger hash-chain accepts: a recorded GDPR redaction (PRD-081 ``GE-R3``).

A person may ask to be erased from a chained ledger, so one row can legitimately change after it was
written. That excuse is narrow by construction — a recorded erasure is never a licence to rewrite
the row around it. This module owns the whole rule: the two file shapes, what makes an entry bound
to one line, and what still reports a break. ``gtm_core.ledger_verify`` walks the chain and asks
:func:`refusal` about the one line an entry names; it decides nothing about redaction itself.

**The two file shapes, stated once here** (the erasure writer, ``GE-R3``/``GE-R11``, produces both;
nothing else may restate the field list):

* sidecar ``<ledger>.redacted.json`` — ``{"redactions": [{"line": N, "original_sha256": "<hash of
  the line as written>", "kept_sha256": "<hash of the ORIGINAL row minus exactly the redacted
  keys>", "erasure_id": "...", "workspace_id": "...", "ledger": "<path under content/>",
  "redacted_keys": ["email", ...]}, ...]}``. One entry per line; a repeated line is a break.
* erasure log — one JSON object per line, ``{"erasure_id": "...", "workspace_id": "...", "ledger":
  "<path under content/>", "line": N, "original_sha256": "...", "kept_sha256": "..."}`` (plus
  whatever else the receipt needs). **The two hashes live here, in the witness**, and the sidecar
  only restates them: a hash whose only home is the side file certifies itself, and an actor who
  could write the ledger and the side file could then rewrite ``cost_usd`` on an already-recorded
  line, recompute ``kept_sha256`` over the rewritten row, and be excused (§R11). **One record per
  line**: a second record for a ``(workspace_id, ledger, line)`` the log already holds is a
  contradiction whatever ``erasure_id`` it carries, and a contradicted witness excuses nothing. The
  id is NOT part of that key on purpose — it is dropped from the kept projection, so a fresh id
  costs a forger nothing, and keying on it left the append it would actually make uncontradicted.

**One record per line costs something real, and the erasure job (D8) is where it is paid: a SECOND
erasure of one ledger line cannot be recorded at all.** One ``history.jsonl`` row can legitimately
carry two data subjects — :data:`REDACTED_PII_FIELDS` holds both ``email`` and ``replied_from`` — so
a second person may ask to be erased from a line an earlier erasure already redacted. The log is
append-only and out of the writer's reach (``GE-R11``), so the existing record can never be updated;
a second record for that line is a contradiction (above); and :func:`load_redacted` refuses a second
sidecar entry for one line. The row must change, so recording it and leaving it unrecorded BOTH
report a break. **The way out is a person's, and it belongs to D8: a redaction of a line the log
already records is refused and escalated to a human, never written.** It is deliberately not
resolved here by a ``supersedes`` record or a "the pins agree" carve-out — a forger can read the
prior record, so either would reopen the fresh-id hole that keying on ``(workspace_id, ledger,
line)`` closed. If a carve-out is ever judged necessary it must be keyed on the 3-tuple of pins and
never on the record's bytes: :func:`_erasure_record` discards everything outside the pins, so a
retry's fresh ``recorded_at`` makes two identical records look different.

The stored original hash becomes the outgoing chain link only when ALL of these hold:

* the ledger is one of :data:`REDACTABLE_LEDGER_NAMES` — a ``.redacted.json`` beside the costs or
  denials ledger is itself a break, refused by :func:`load_redacted` (:class:`NotRedactable`),
  because ``GE-R3`` redacts neither;
* ``redacted_keys`` is non-empty and names only :data:`REDACTED_PII_FIELDS`;
* the current line carries ``redacted: true``, the same ``erasure_id``, a ``prev_sha256``, and every
  named key **present** and holding ``"[REDACTED]"`` or ``erased:<erasure_id>[:…]``. Deleting a key
  is not redacting it. A list-valued key (:data:`LIST_PII_FIELDS`, the enrolment ledger's batch of
  recipients, D8) holds strings, at least one of them redacted; its other elements are pinned by the
  kept projection (:func:`kept_projection_sha256`), so "the person's element changed" never covers
  "another recipient changed";
* the log holds exactly ONE record for this ``(workspace_id, ledger, line)``, and that record names
  the sidecar entry's ``erasure_id`` and carries the same two hashes, so one erasure never excuses a
  second row, another ledger, or another workspace, and neither hash is self-certified;
* :func:`kept_projection_sha256` over the **current** row equals that witnessed ``kept_sha256``, so
  ``prev_sha256``, ``event``, ``stage``, ``run_id``, ``cost_usd``, ``decided_by`` and every other
  field are pinned and only the named keys may differ. This is also what constrains the **final**
  line, which no neighbour link covers.

The erasure log is the independent witness, and it is never discovered: the caller passes it, and
the CLI resolves it from a workspace id through its one home
(:func:`gtm_core.paths.resolve_erasure_log` — per workspace, outside the restore set, ``GE-R11``).
It is refused when it resolves inside the content tree being verified — or, on a hosted layout,
inside the workspace tree a restore brings back whole. No environment variable names it. A missing,
unreadable or malformed log excuses nothing and is reported as a break.

A hash mismatch is excusable **only** on a line that passes every test above: a hand edit, or a hand
edit with a forged side-file entry, still reports a break. The ledger itself is never rewritten.

What this cannot reach, so nothing reads more into it: an actor who can APPEND to the log can
witness a redaction of a line the log holds no record for at all, and no check here can tell that
record from a real one — a log an actor can write is not a witness. ``GE-R11`` keeping the log out
of reach is what the excuse rests on; the contradiction rule only closes the case where the line
already has a record.

Pure stdlib, and it reads the side files only — never the ledger.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from gtm_core.paths import workspace_of

REDACTED_SIDE_SUFFIX = ".redacted.json"
#: The only chained ledgers ``GE-R3`` redacts. A ``.redacted.json`` beside any other ledger is a
#: break: the costs ledger backs the §R2 cap and the denials ledger is the permission audit, and
#: neither holds a field an erasure may touch.
REDACTABLE_LEDGER_NAMES = frozenset({"history.jsonl", "dispatch-intents.jsonl"})
#: The closed set of keys an erasure may redact (the ``GE-R3`` store table). Naming anything else —
#: ``cost_usd``, ``decided_by``, ``event`` — is refused, so "redacted" cannot hide an audit field.
#: ``recipients``/``sent`` are the enrolment ledger's batch spelling of ``recipient_key`` (below).
REDACTED_PII_FIELDS = frozenset(
    {"email", "replied_from", "subject", "snippet", "recipient_key", "recipients", "sent"}
)
#: The list-valued redactable keys (D8, 2026-11-15): a claim row in ``dispatch-intents.jsonl`` names a
#: batch of recipient keys (``removed`` and ``resolve`` rows too), so one person is one ELEMENT of a
#: list. Only the erased person's ELEMENTS change; every other element stays readable (the batch keeps
#: its duplicate-send guard) and PINNED: the kept projection keeps the list, each redacted element as
#: one canonical token, so rewriting another recipient on a recorded line changes ``kept_sha256``.
LIST_PII_FIELDS = frozenset({"recipients", "sent"})
_CANONICAL_REDACTED = "[REDACTED]"
#: The two keys the redaction writer ADDS. Excluded from the kept projection on both sides, so the
#: original row (which has neither) and the redacted row project to the same bytes.
_REDACTION_MARKERS = ("redacted", "erasure_id")
_ABSENT = object()
#: The binding half of one erasure-log record: which line of which ledger of which workspace. The
#: ``erasure_id`` is deliberately NOT in it — see the module docstring: keyed on the id, a second
#: record carrying a fresh one was a different key and contradicted nothing.
ErasureKey = tuple[str, str, int]
#: The pinned half: ``(erasure_id, original_sha256, kept_sha256)`` — the id this line's one erasure
#: is recorded under, and the two hashes the witness holds for it.
ErasurePins = tuple[str, str, str]
#: Stored for a line the log holds more than one record for. No real id or hash is empty, so it
#: matches no sidecar entry and the line is refused; the contradiction is reported where it is read.
_CONTRADICTED: ErasurePins = ("", "", "")


class NotRedactable(ValueError):
    """A redaction sidecar sits beside a ledger ``GE-R3`` never redacts (:data:`REDACTABLE_LEDGER_NAMES`).

    Its own class, so the caller reports the rule by name instead of folding it in with a malformed
    side file: the §R2-critical "``costs.jsonl`` is never redactable" property travels with the
    module that owns the rule, not with one caller's branch.
    """


@dataclass(frozen=True)
class Redaction:
    """One validated sidecar entry: what an erasure claims it changed on one line."""

    orig_sha: str
    erasure_id: str
    workspace_id: str
    ledger: str
    redacted_keys: tuple[str, ...]
    kept_sha: str


@dataclass(frozen=True)
class Witness:
    """What the ledger being verified is, and what the erasure log pins for it."""

    ledger: str  # this ledger's path relative to its content root
    workspace_id: str | None  # derived from the ledger path when the layout gives it; else unknown
    log_workspace_id: str | None  # the workspace the erasure log's own directory names
    records: dict[ErasureKey, ErasurePins]  # what the log pins for each binding
    legacy_ledger: str | None = None  # the pre-2026-11-16 key outside content/ (legacy_ledger_key)


def no_witness() -> Witness:
    """The witness a run with no redaction sidecar needs: one that excuses nothing."""
    return Witness(ledger="", workspace_id=None, log_workspace_id=None, records={})


def redacted_side_path(path: Path) -> Path:
    """The sidecar listing GDPR-redacted rows for ``path``."""
    return path.with_name(path.name + REDACTED_SIDE_SUFFIX)


def ledger_key(path: Path) -> str:
    """This ledger's identity in a sidecar entry and an erasure record: its path under ``content/``.

    Falls back to its folder and file name (``<company>/<file>``, the very key a ``content/<company>/``
    ledger gets) when the ledger does not sit under a ``content`` directory: a content root set to any
    other folder (``GTM_CONTENT_ROOT``), a scratch copy, a test fixture. Not the bare file name, the
    fallback until 2026-11-16 (verify finding A-F7): every company's ``history.jsonl`` then shared one
    key, so one company's erasure record contradicted the next company's line and the erasure
    escalated for ever. The key binds a sidecar entry to one ledger, so a sidecar copied beside a
    different ledger loses its witness.
    """
    resolved = path.resolve()
    for parent in resolved.parents:
        if parent.name == "content":
            return resolved.relative_to(parent).as_posix()
    return f"{resolved.parent.name}/{resolved.name}"


def legacy_ledger_key(path: Path) -> str | None:
    """The key :func:`ledger_key` gave a ledger outside ``content/`` before 2026-11-16 (the bare file
    name), or ``None`` under ``content/``, where the key never changed. Read, never written: a record
    or side-file entry made then still binds (review of 9a7987ad, finding 5), so the verifier reports
    no false break and the erasure records no line twice. Safe although the bare name was shared by
    every company: a record binds only through its two hashes, which pin one line's content."""
    resolved = path.resolve()
    if any(parent.name == "content" for parent in resolved.parents):
        return None
    return resolved.name


def _content_roots(path: Path) -> list[Path]:
    """Every ``content`` directory above ``path``, as given (``..`` folded) and resolved.

    Both shapes, because a ``content`` reached through a link is still this ledger's content root
    (``gtm_core.suppression``'s red team F5), and either shape may be the one that names a workspace.
    """
    roots: list[Path] = []
    for shape in (Path(os.path.normpath(path.absolute())), path.resolve()):
        for parent in shape.parents:
            if parent.name == "content":
                if parent not in roots:
                    roots.append(parent)
                break
    return roots


def path_workspace_id(path: Path) -> str | None:
    """The workspace a hosted ledger belongs to, read from its path, or ``None`` when not derivable.

    A hosted run's tree is ``<workspaces_root>/<workspace_id>/content/<profile>/…``, so the workspace
    is a fact about the path and a sidecar entry claiming a different one is refused. The question
    "is this a hosted workspace tree?" has one home, :func:`gtm_core.paths.workspace_of` — including
    its UUID check (a single-tenant checkout at ``~/workspaces/<repo>/content`` is NOT workspace
    ``<repo>``) and its ``GTM_WORKSPACES_ROOT`` fallback (a hosted root not named ``workspaces`` must
    not silently lose this binding). The single-tenant tree has no workspace segment, and there the
    erasure record's own ``workspace_id`` is all the binding available.
    """
    for root in _content_roots(path):
        workspace = workspace_of(root)
        if workspace is not None:
            return workspace
    return None


def is_redacted_value(value: object, erasure_id: str) -> bool:
    """Whether ``value`` is a fixed redacted value for ``erasure_id``: ``[REDACTED]``, ``erased:<id>``
    or ``erased:<id>:<anything>`` (the per-row placeholder the send records use)."""
    prefix = f"erased:{erasure_id}"
    return isinstance(value, str) and (
        value == _CANONICAL_REDACTED or value == prefix or value.startswith(prefix + ":")
    )


def kept_projection_sha256(
    record: dict, redacted_keys: Iterable[str], erasure_id: str | None = None
) -> str:
    """SHA-256 over the canonical projection of ``record`` minus ``redacted_keys`` and the markers.

    One home for the projection: the redaction writer records it, and the verifier recomputes it over
    the row on disk. They agree only when nothing outside ``redacted_keys`` changed. A scalar key is
    dropped, so the projection of the original row and of the redacted row are the same bytes. A
    :data:`LIST_PII_FIELDS` key is KEPT, each element that is a redacted value for ``erasure_id``
    (:func:`is_redacted_value`) replaced by one canonical token: the writer computes it over the
    redacted row, and every element it did not redact is pinned.
    """
    keys = set(redacted_keys)
    dropped = {*(keys - LIST_PII_FIELDS), *_REDACTION_MARKERS}
    kept = {k: v for k, v in record.items() if k not in dropped}
    for key in keys & LIST_PII_FIELDS:
        if isinstance(kept.get(key), list) and erasure_id is not None:
            kept[key] = [
                _CANONICAL_REDACTED if is_redacted_value(v, erasure_id) else v for v in kept[key]
            ]
    blob = json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _str_field(entry: dict, key: str) -> str:
    value = entry[key]
    if not isinstance(value, str) or not value:
        raise ValueError(f"redaction entry needs a non-empty str {key}")
    return value


def _redacted_keys_field(entry: dict) -> tuple[str, ...]:
    keys = entry["redacted_keys"]
    if not isinstance(keys, list) or not keys:
        raise ValueError("redaction entry needs a non-empty redacted_keys list")
    if not all(isinstance(k, str) for k in keys):
        raise ValueError("redacted_keys must be strings")
    unknown = sorted(set(keys) - REDACTED_PII_FIELDS)
    if unknown:
        raise ValueError(f"redacted_keys outside the erasable set: {unknown}")
    return tuple(keys)


def load_redacted(path: Path) -> dict[int, Redaction]:
    """``{line: Redaction}`` from the redaction sidecar; ``{}`` when there is none. Raises on a bad one.

    The redactable-ledger gate is here, not in a caller: this module claims to own the whole rule,
    and a second caller of :func:`refusal` must not be able to lose "``costs.jsonl`` is never
    redactable" by forgetting one ``if``. Raises :class:`NotRedactable` for a sidecar beside any
    other ledger.
    """
    side = redacted_side_path(path)
    if not side.is_file():
        return {}
    if path.name.casefold() not in REDACTABLE_LEDGER_NAMES:
        raise NotRedactable(f"a redaction sidecar is not permitted beside {path.name}")
    data = json.loads(side.read_text(encoding="utf-8"))
    out: dict[int, Redaction] = {}
    for entry in data["redactions"]:
        line = entry["line"]
        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            raise ValueError("redaction entry needs a 1-indexed int line")
        if line in out:
            # Two excuses for one line: the loser would vanish silently, and one of them is wrong.
            raise ValueError(f"redaction entry repeats line {line}")
        out[line] = Redaction(
            orig_sha=_str_field(entry, "original_sha256"),
            erasure_id=_str_field(entry, "erasure_id"),
            workspace_id=_str_field(entry, "workspace_id"),
            ledger=_str_field(entry, "ledger"),
            redacted_keys=_redacted_keys_field(entry),
            kept_sha=_str_field(entry, "kept_sha256"),
        )
    return out


def _log_is_inside(ledger_path: Path, erasure_log: Path) -> bool:
    """True when the log sits in the very tree whose integrity is in question (``GE-R11``).

    The tree is this ledger's content root, and — on a hosted layout — the whole workspace tree above
    it, because the nightly backup restores that volume entire: a log inside it comes back with the
    rows it was supposed to outlive.
    """
    log = erasure_log.resolve()
    roots = _content_roots(ledger_path)
    # On a hosted layout the restored volume is the whole workspace tree, not just its content root.
    roots += [root.parent for root in roots if workspace_of(root) is not None]
    candidates = [r.resolve() for r in roots] or [ledger_path.resolve().parent]
    return any(log == root or root in log.parents for root in candidates)


def _erasure_record(row: object, line_no: int) -> tuple[ErasureKey, ErasurePins] | None:
    """One log row as ``(binding, pins)``, or ``None`` when the row is not an erasure record at all.

    Raises ``ValueError`` for a row that claims an ``erasure_id`` but carries no binding or no
    hashes: a record naming no workspace, ledger and line witnesses nothing, and a record without
    the two hashes pins nothing — the side file would be left certifying itself. Either way it must
    not pass quietly.
    """
    if not isinstance(row, dict) or "erasure_id" not in row:
        return None
    eid, workspace, ledger, line = (
        row.get("erasure_id"),
        row.get("workspace_id"),
        row.get("ledger"),
        row.get("line"),
    )
    orig_sha, kept_sha = row.get("original_sha256"), row.get("kept_sha256")
    if not (
        isinstance(eid, str)
        and eid
        and isinstance(workspace, str)
        and workspace
        and isinstance(ledger, str)
        and ledger
        and isinstance(line, int)
        and not isinstance(line, bool)
        and isinstance(orig_sha, str)
        and orig_sha
        and isinstance(kept_sha, str)
        and kept_sha
    ):
        raise ValueError(f"erasure log line {line_no}: incomplete erasure record")
    return (workspace, ledger, line), (eid, orig_sha, kept_sha)


def _load_erasure_records(erasure_log: Path) -> tuple[dict[ErasureKey, ErasurePins], list[str]]:
    """What the log pins for each binding, and everything wrong with the log itself.

    The writer records ONE record per line, so a SECOND record for a line is a contradiction inside
    the witness — whatever ``erasure_id`` it carries, and whether or not it agrees. That is the
    shape an actor who can only APPEND to the log leaves behind **on a line the log already has a
    record for**; it is reported and nothing for that line is believed. (A first record for a line
    the log has none for is beyond this check — see the module docstring.) A log that cannot be read
    at all pins nothing: fail closed, and say so.
    """
    records: dict[ErasureKey, ErasurePins] = {}
    problems: list[str] = []
    try:
        text = erasure_log.read_text(encoding="utf-8")
    except OSError as exc:
        kind = "not found" if isinstance(exc, FileNotFoundError) else type(exc).__name__
        return records, [f"erasure log unreadable ({kind})"]
    for line_no, line in enumerate(text.split("\n"), start=1):  # never splitlines (C1, 2026-11-16)
        if not line.strip():
            continue
        try:
            record = _erasure_record(json.loads(line), line_no)
        except (ValueError, TypeError) as exc:
            # Only this line is skipped, and it is named: a corrupt log is not a forged excuse.
            named = isinstance(exc, ValueError) and str(exc).startswith("erasure log line")
            problems.append(
                str(exc)
                if named
                else f"erasure log line {line_no} unreadable ({type(exc).__name__})"
            )
            continue
        if record is None:
            continue
        key, pins = record
        if key in records:
            # Not "conflicting": after the re-key this fires on ANY second record for the line,
            # including a byte-identical one. One record per line is the rule being reported.
            problems.append(
                f"erasure log holds a second record for {key[1]!r} line {key[2]} "
                "(one record per line)"
            )
            records[key] = _CONTRADICTED
            continue
        records[key] = pins
    return records, problems


def build_witness(path: Path, erasure_log: Path | None) -> tuple[Witness, list[str]]:
    """The independent witness for this ledger's redactions, and why it may be worth nothing.

    Never discovers the log itself. The log's own parent directory names its workspace
    (``resolve_erasure_log`` puts it at ``<root>/<workspace_id>/erasure-log.jsonl``), which is the
    workspace anchor on a single-tenant tree, where the ledger path carries no workspace segment.
    """
    records: dict[ErasureKey, ErasurePins] = {}
    problems: list[str] = []
    if erasure_log is None:
        problems.append("a redaction sidecar is present but no erasure log was given (--workspace)")
    elif _log_is_inside(path, erasure_log):
        problems.append(
            "the erasure log sits inside the tree being verified, so it is no witness (GE-R11)"
        )
    else:
        records, problems = _load_erasure_records(erasure_log)
    witness = Witness(
        ledger=ledger_key(path),
        workspace_id=path_workspace_id(path),
        log_workspace_id=erasure_log.resolve().parent.name if erasure_log is not None else None,
        records=records,
        legacy_ledger=legacy_ledger_key(path),
    )
    return witness, problems


def _shape_refusal(record: object, entry: Redaction) -> str | None:
    """Why ``record`` is not the fixed redacted shape for ``entry``, or ``None`` when it is."""
    if not isinstance(record, dict):
        return "redacted line is not a JSON object"
    if record.get("redacted") is not True:
        return "redacted line does not carry redacted=true"
    if record.get("erasure_id") != entry.erasure_id:
        return "redacted line names a different erasure_id than the sidecar entry"
    if not isinstance(record.get("prev_sha256"), str):
        return "redacted line has no prev_sha256"
    for key in entry.redacted_keys:
        value = record.get(key, _ABSENT)
        if value is _ABSENT:
            return f"redacted key {key!r} is absent from the line (deleting is not redacting)"
        if key in LIST_PII_FIELDS and isinstance(value, list):
            # One element per erased person; every element a string, at least one redacted.
            if not all(isinstance(v, str) for v in value) or not any(
                is_redacted_value(v, entry.erasure_id) for v in value
            ):
                return f"redacted key {key!r} holds no fixed redacted element"
        elif not is_redacted_value(value, entry.erasure_id):
            return f"redacted key {key!r} does not hold the fixed redacted value"
    return None


def _binding_refusal(entry: Redaction, line_no: int, witness: Witness) -> str | None:
    """Why this entry is not bound to THIS line of THIS ledger of THIS workspace, with a witness.

    All of them together are what stop one recorded erasure from excusing a second row, the row next
    to it, a different ledger, a row in another workspace, or the same row with an audit field
    rewritten and ``kept_sha256`` recomputed to match.
    """
    if entry.ledger not in (witness.ledger, witness.legacy_ledger):  # either key, read only
        return f"redaction entry names ledger {entry.ledger!r}, not {witness.ledger!r}"
    if witness.workspace_id is not None and entry.workspace_id != witness.workspace_id:
        return (
            f"redaction entry names workspace {entry.workspace_id!r}, not {witness.workspace_id!r}"
        )
    if entry.workspace_id != witness.log_workspace_id:
        return (
            f"redaction entry names workspace {entry.workspace_id!r}, but the erasure log given "
            f"belongs to workspace {witness.log_workspace_id!r}"
        )
    witnessed = witness.records.get((entry.workspace_id, entry.ledger, line_no))
    if witnessed is None or witnessed[0] != entry.erasure_id:
        # Also the contradicted case: a line the log holds a second record for pins the empty id,
        # which no sidecar entry can carry (``_str_field`` refuses an empty one).
        return f"redaction erasure_id {entry.erasure_id!r} is not recorded for this ledger line"
    if witnessed[1:] != (entry.orig_sha, entry.kept_sha):
        # §R11: the hashes are what pin the row, so they are read from the witness, not from the
        # file whose claim they are. A side file that disagrees with the log is not believed.
        return (
            "the erasure log records different hashes for this ledger line than the side file does"
        )
    return None


def refusal(
    entry: Redaction, line_no: int, record: object, raw_sha: str, witness: Witness
) -> str | None:
    """Why ``line_no``'s redaction may NOT be excused, or ``None`` when every condition holds.

    The caller that gets ``None`` may follow ``entry.orig_sha`` as the outgoing chain link, which the
    binding check has just proven equal to the hash the erasure log records for this line.
    """
    binding = _binding_refusal(entry, line_no, witness)
    if binding is not None:
        return binding
    if entry.orig_sha == raw_sha:
        return "redaction entry's original hash equals the line on disk (nothing was redacted)"
    shape = _shape_refusal(record, entry)
    if shape is not None:
        return shape
    if not isinstance(record, dict):  # pragma: no cover - the shape check already refused it
        return "redacted line is not a JSON object"
    if kept_projection_sha256(record, entry.redacted_keys, entry.erasure_id) != entry.kept_sha:
        return "redacted line changed a field outside the recorded redacted keys"
    return None
