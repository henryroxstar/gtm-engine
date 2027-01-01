"""Erase one person from a workspace's files (PRD-081 GE-R3; the command is a person's, GE-R12).

    python -m gtm_core.erasure erase-contact --workspace W --email E [--name N --domain D]
        [--profile-url U] [--content-root P] [--erasure-id X] [--dry-run] [--sequencer S ...]

The command is for a tree that is NOT a hosted workspace (an operator box, a laptop): it refuses a
hosted one, whose erasure also reaches the database and runs as one job through
``backend.services.erasure`` (the route, D9). Both call :func:`erase_files` — one writer for the file
stores. ``agent.permissions.DESTRUCTIVE_COMMANDS`` denies every use of this module to the brain.

**What it does** (the ``GE-R3`` store table; every company folder of the tree — a folder that is a
link refuses the whole erasure before any write, never skipped: verify R3.3).

The numbers name the stores, not the write order. A run takes every company lock and lists the
private storage before its first write, so a busy company or unreachable storage changes nothing
(PRD-116 ER-R2). Then, so that a re-run of a stopped one finds every address again (ER-R1): the
hashed kept rows (2), storage (6), the chained ledgers (5), the other files (3, 4), then on a hosted
workspace the database rows, then the files that link one address to another, and the readable
suppression rows (2) at the very end.

1. **Reads the erasure log first** (``GE-R11``, ``gtm_core.paths.resolve_erasure_log``). A chained
   ledger line that names the person and that the log already records under ANOTHER erasure cannot be
   recorded again (one record per line, ``gtm_core.ledger_redaction``): the job raises
   :class:`ErasureEscalation` before it writes anything, and a person decides.
2. **Keeps one suppression row per address of the person** — the owner's decision 2026-11-15,
   ``081-OD-6`` (b): a keyed hash of that address and of name plus domain, the key's id, the reason
   ``gdpr-erased`` and the date, nothing readable (``gtm_core.suppression.erased_row``). The addresses
   are the one named and every other one :func:`discover` finds on rows the job removes by name and
   domain: each passes no gate afterwards. Every other name and company domain on a row the job
   removes is kept too, as a person digest of its own (``Subject.kept_rows``; verify finding C2: an
   erasure by address alone dropped the name-plus-domain protection of an opt-out, so the person's
   other address passed). Hosted: in the workspace ledger, which every company's gate
   reads; otherwise in every company's ledger. Every readable row for the person goes. It is written
   BEFORE any send record is redacted, so the dispatch re-check (``GE-R9``) holds the person from the
   first moment their send records stop naming them.
3. **Prospect files** (CSV, JSON, ``.gz``, other JSONL) anywhere under a company folder, the
   ``.snapshots/`` and ``.archive/`` copies included: parsed rows naming the person are removed (a row
   is never byte-searched) and the file is replaced atomically, under the company's profile lock.
4. **Word and PowerPoint deliverables** whose extracted text names the person are deleted, and named
   in the receipt.
5. **The two chained ledgers** (``dispatch-intents.jsonl``, ``history.jsonl``): each line naming the
   person is redacted to the fixed shape, with one erasure-log record and one side-file entry, under
   the appender's own lock (``gtm_core.ledgers.locked_ledger``); the file is replaced whole, and a
   writer waiting on the old file reopens. Two things keep the other alarms quiet: a redacted line is
   padded to at least its old length, so the ledger never shortens and the shrink watch (PRD-080
   BL-R21, ``backend.services.ledger_shrink``) has nothing to report; and a redacted LAST line gets a
   ``gdpr_erasure_applied`` row after it, chained to its original bytes, because the next append
   chains to whatever line is last on disk. **An open opt-out stays readable**: a row recording an
   opt-out the provider list does not hold yet is the Do Not Contact mirror's only source
   (``agent.dnc_dispatch.open_candidates``), so it is left as it is, counted in the receipt, and
   finished by a later run once the mirror has landed. The job itself makes no Do Not Contact add
   (``081-OD-1``).
6. **Private storage objects** under the given prefix whose key or extracted text names the person.

**The receipt** (``GE-R16``, :class:`Receipt`) names what the platform cannot delete: each connected
sequencer with the step the tenant takes there (the job removes nothing at a sequencer and adds
nothing to its Do Not Contact list), the deleted documents, the opt-out rows left readable, what
backups do and do not cover, and the kept hashed record's key id, reason and date. It holds no
readable copy of anyone by construction: a deleted file is its company folder and a keyed hash of its
path, never its name, and an erasure id is one the job made (:func:`new_erasure_id`), never one a
caller chose, because the id is kept in the receipt, the log and every redacted ledger line. The job
keeps it inside the content root (:func:`keep_receipt`); a finished erasure whose receipt cannot be
kept returns it anyway, saying so. A run that stops part-way (a disk or storage failure) raises
and returns no receipt: no receipt names an unfinished store. What it did is kept, and a re-run with
the same id finishes it.

**It skips nothing silently** (verify fixes and their review, 2026-11-16; this is the rule's one
home). A company folder that is a link refuses the erasure before any write, and so does a data file
the person search cannot read in full (a ``.gz`` that does not decompress, JSON, a JSONL line or a CSV
that does not parse), named by company and path hash: an address of the person in it would get no
kept row. A file or object the sweep cannot check or change (a damaged or encrypted Word or PowerPoint
file, a chained-ledger copy naming the person, a link inside a company folder, a storage object that
does not open) is named in the receipt as not covered, with an ERROR. Every chained ledger of every
company is verified on every real run, the result in the receipt. The receipt reads ``complete:
false``, and the command exits non-zero, when anything was not covered or a ledger does not verify.
Every way the command stops prints the erasure id, and each deletion is recorded beside the erasure
log before it happens (``erasure_subject.deletion_journal``), so a re-run's receipt lists what a
stopped run deleted, less any file still there.

``dry_run`` counts and changes nothing. Re-running with the same ``erasure_id`` resumes: a line the log
already records under it is finished, never recorded twice. The key (``gtm_core.keyed_hash``) is
required: without it the job refuses before any write.

Not reached here, said so: free-text mentions inside a row that is not the person's own (a note that
quotes the address); a ledger key outside ``REDACTED_PII_FIELDS``; spreadsheets and other file kinds;
the costs and denials ledgers, which ``GE-R3`` never redacts. A file the job cannot read is not in
this list: it refuses the erasure or is named as not covered (above), never passed over.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from gtm_core import keyed_hash, suppression
from gtm_core.erasure_files import (
    CHAINED,
    content_folders,
    found_in,
    linking_files,
    still_present,
    sweep_file,
    sweep_storage,
    sweep_tree,
)
from gtm_core.erasure_ledgers import apply_ledger, open_optouts, plan_ledger
from gtm_core.erasure_receipts import GENERATED_ID as _GENERATED_ID
from gtm_core.erasure_receipts import keep_receipt, receipt_path, write_receipt
from gtm_core.erasure_subject import (
    KEPT_ROW,
    ErasureEscalation,
    ErasureRefused,
    Receipt,
    Storage,
    Subject,
    deletion_journal,
    new_erasure_id,
)
from gtm_core.paths import workspace_of
from gtm_core.prospect_paths import suppression_ledger
from gtm_core.sequencer_vocab import PROVIDERS

__all__ = [
    "KEPT_ROW",
    "ErasureEscalation",
    "ErasureRefused",
    "Receipt",
    "Storage",
    "Subject",
    "discover",
    "erase_files",
    "preflight",
    "new_erasure_id",
    "receipt_path",
    "keep_receipt",
    "write_receipt",
]

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _companies(root: Path) -> list[str]:
    """Every company folder; a folder that is a link refuses the erasure (``content_folders``)."""
    return content_folders(root)[0]


def _ledger_rows(path: Path, subject: Subject) -> int:
    """How many readable rows of a suppression ledger name the person (the dry run's count)."""
    if not path.is_file():
        return 0
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return sum(1 for row in csv.DictReader(fh) if subject.names_row(row))


def _keep_row(
    root: Path,
    subject: Subject,
    scope: str,
    today: str,
    open_by: dict[str, set[str]],
    receipt: Receipt,
    *,
    remove: bool = True,
) -> None:
    """Step 2: one hashed kept row per address of the person (and one per further name-and-domain
    pair found on a row the job removes, ``Subject.kept_rows``: verify finding C2), and no readable
    row of theirs in any ledger — except a provider opt-out of one of their addresses that is still
    open (``open_by``).

    ``remove=False`` only adds the kept rows: the job holds the person first and removes the readable
    rows last, since one of them may be what a re-run finds another address by (PRD-116 ER-R2)."""
    ws = suppression.workspace_ledger_of(root)
    ledgers = [(suppression_ledger(c, root), c) for c in _companies(root)]
    targets = ([(ws, None)] if ws is not None else []) + ledgers
    kept = [] if receipt.dry_run else subject.kept_rows(scope=scope, date=today)
    anywhere = set().union(*open_by.values()) if open_by else set()
    for path, company in targets:
        holds_row = path is ws or ws is None
        if receipt.dry_run:
            receipt.add("suppression_rows", _ledger_rows(path, subject))
            continue
        if not holds_row and (not remove or not path.exists()):
            continue
        removed, added = suppression.erase_from_ledger(
            path,
            emails=subject.addresses if remove else (),
            name=subject.name if remove else "",
            domain=subject.domain if remove else "",
            kept=kept if holds_row else (),
            columns=suppression.WORKSPACE_COLUMNS if path is ws else suppression.COLUMNS,
            keep_open=frozenset(anywhere if company is None else open_by.get(company, set())),
        )
        receipt.add("suppression_rows", removed)
        receipt.add("kept_rows_written", added)


def discover(root: Path, subject: Subject) -> Subject:
    """``subject`` with every other address of the person the file stores hold (the D8 review's
    finding 2): a row found by name and domain may carry another address, and that address must be
    erased and kept as its own hashed row, or it passes every gate afterwards. Repeated until nothing
    new turns up (bounded: an address found only on rows already found adds nothing). Also every
    ``(name, company domain)`` pair on those rows (verify finding C2), each kept as a person digest."""
    companies, extra = content_folders(root)
    folders = [root / c for c in (*companies, *extra)]
    for _ in range(4):
        found: set[str] = set()
        pairs: set[tuple[str, str]] = set()
        for folder in folders:
            addresses, more = found_in(folder, subject)
            found |= addresses
            pairs |= more
        new = not found <= subject.addresses
        subject = subject.with_aliases(found, pairs)
        if not new:
            break
    return subject


def preflight(
    root: Path,
    subject: Subject,
    *,
    workspace_id: str,
    erasure_log: Path,
    erasure_id: str,
    dry_run: bool = False,
) -> str:
    """Step 1, writing nothing: every reason this erasure may not start, raised now. Returns the
    keyed-hash scope. The hosted job calls it before its first database write."""
    if not _ID.fullmatch(erasure_id) or not _ID.fullmatch(workspace_id):
        raise ErasureRefused("the erasure id and workspace id must be short plain identifiers")
    if not _GENERATED_ID.fullmatch(erasure_id):
        raise ErasureRefused(
            "an erasure id is one the erasure job makes (er- and 16 hex digits): a chosen one is "
            "kept in the receipt, the log and every redacted ledger line, and could name the person"
        )
    hosted = workspace_of(root)
    if hosted is not None and hosted != workspace_id:
        raise ErasureRefused(f"this tree is workspace {hosted}, not {workspace_id}")
    tree = (root.parent if hosted else root).resolve()
    if erasure_log.resolve().is_relative_to(tree):
        raise ErasureRefused("the erasure log must sit outside the tree it witnesses (GE-R11)")
    scope = hosted or keyed_hash.SINGLE_TENANT_SCOPE
    if not dry_run and not keyed_hash.available(scope):
        raise ErasureRefused(
            f"no keyed-hash key ({keyed_hash.MASTER_ENV}): the kept row cannot be written, so "
            "nothing was erased"
        )
    for c in _companies(root):
        open_set = open_optouts(root / c)
        for name in CHAINED:
            plan_ledger(root / c / name, subject, erasure_id, workspace_id, erasure_log, open_set)
    return scope


@contextmanager
def _company_locks(root: Path, companies: list[str], eid: str) -> Iterator[None]:
    """Every company's lock, taken before the first write and held to the end, so a busy company
    refuses an erasure that has changed nothing (PRD-116 ER-R2)."""
    from gtm_core.locks import LockBusy, profile_lock

    with ExitStack() as locks:
        for c in companies:
            try:
                locks.enter_context(profile_lock(root, c, blocking=False))
            except LockBusy:
                raise ErasureRefused(
                    f"company {c} is busy (its lock is held); nothing was erased from any company's "
                    f"files — run the erasure again with the same erasure id, {eid}"
                ) from None
        yield


def _sweep_folders(
    root: Path,
    names: list[str],
    subject: Subject,
    receipt: Receipt,
    before_links: Callable[[], None] | None = None,
) -> None:
    """Steps 3 and 4 over every folder, the files that link one address of the person to another
    last and the deepest of them first (PRD-116 ER-R2): a run that stops part-way then leaves a
    re-run every link it needs to find the addresses still to be erased. ``before_links`` runs
    between the two, while those links still stand: a hosted job erases its database rows there."""
    request = Subject(subject.email, subject.name, subject.domain, subject.profile_url)
    linked = linking_files([root / n for n in names], request, subject)
    for name in names:
        sweep_tree(root / name, subject, receipt, root, skip=linked.keys())
    if before_links is not None:
        before_links()
    for path in sorted(linked, key=linked.__getitem__, reverse=True):
        sweep_file(path, subject, receipt, root)


def erase_files(
    content_root: Path,
    subject: Subject,
    *,
    workspace_id: str,
    erasure_log: Path,
    erasure_id: str | None = None,
    storage: Storage | None = None,
    storage_prefix: str = "",
    dry_run: bool = False,
    today: str | None = None,
    sequencers: Iterable[str] | None = None,
    before_links: Callable[[], None] | None = None,
) -> Receipt:
    """Erase ``subject`` from every file store under ``content_root`` (the module docstring's order).

    ``sequencers`` are the ones connected to this tree, for the receipt's steps (GE-R16); ``None``
    means unknown, and the receipt then lists every sequencer the engine drives. ``before_links``
    is called once, before the files that link the person's addresses; if it raises, they stay.

    Raises :class:`ErasureRefused` before any write for a missing key, a log inside the tree, or a
    workspace id the tree contradicts, and :class:`ErasureEscalation` for an unrecordable line.
    """
    root = Path(content_root)
    eid = erasure_id or new_erasure_id()
    subject = discover(root, subject)  # every address of the person, before anything is decided
    scope = preflight(
        root,
        subject,
        workspace_id=workspace_id,
        erasure_log=erasure_log,
        erasure_id=eid,
        dry_run=dry_run,
    )
    receipt = Receipt(eid, workspace_id, dry_run, hash_scope=scope)
    day = today or datetime.now(UTC).date().isoformat()
    receipt.connected_sequencers = None if sequencers is None else sorted(set(sequencers))
    receipt.kept_record = {
        "rows": subject.kept_row_count,
        "key_id": keyed_hash.key_id(scope) if keyed_hash.available(scope) else None,
        "reason": suppression.ERASED_REASON,
        "date": day,
    }
    folders, extra = content_folders(root)
    with _company_locks(root, [] if dry_run else folders, eid):
        if storage is not None:
            list(storage.list_keys(storage_prefix))  # unreachable storage stops here, unchanged
        if not dry_run:  # what a stopped run of this id deleted, and this run's, before each
            receipt.resume(deletion_journal(erasure_log, eid))
        open_by = {c: open_optouts(root / c) for c in folders}
        still_open = {c: s & subject.addresses for c, s in open_by.items()}
        if not dry_run:
            _keep_row(root, subject, scope, day, still_open, receipt, remove=False)
        # No address is discovered from storage or from a chained ledger, so both go first.
        if storage is not None:
            sweep_storage(storage, storage_prefix, subject, receipt)
        for c in folders:
            for name in CHAINED:
                apply_ledger(
                    root / c / name, subject, eid, workspace_id, erasure_log, open_by[c], receipt
                )
        _sweep_folders(root, [*folders, *extra], subject, receipt, before_links)
        _keep_row(root, subject, scope, day, still_open, receipt)
        if receipt.resumed:  # a stopped run's record of a delete that never happened is not listed
            receipt.forget_still_present(still_present(root, storage, storage_prefix, receipt))
    return receipt


def _cli(argv: list[str] | None = None) -> int:
    from gtm_core.paths import resolve_content_root, resolve_erasure_log

    parser = argparse.ArgumentParser(prog="python -m gtm_core.erasure")
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("erase-contact", help="erase one person from this tree's files")
    one.add_argument("--workspace", required=True, help="names this tree's erasure log")
    one.add_argument("--email", required=True)
    one.add_argument("--name", default="")
    one.add_argument("--domain", default="")
    one.add_argument("--profile-url", default="")
    one.add_argument("--content-root", type=Path)
    one.add_argument(
        "--erasure-id", help="resume an earlier run: the id it printed (er- and 16 hex digits)"
    )
    one.add_argument("--dry-run", action="store_true")
    one.add_argument(
        "--sequencer",
        action="append",
        choices=PROVIDERS,
        help="a sequencer this tree uses (repeat it); the receipt says what to remove at each. "
        "Name none and every sequencer is listed",
    )
    args = parser.parse_args(argv)
    # The id is made here, not inside the job, so every way out can print it: "run again with the
    # same erasure id" is no help without the id (R16, verify fix and its review, 2026-11-16).
    eid = args.erasure_id or new_erasure_id()
    shown = eid if _GENERATED_ID.fullmatch(eid) else "(none: the id given is not one the job makes)"

    def _out(line: str, code: int) -> int:
        print(f"{line}\nerasure id: {shown}", file=sys.stderr)
        return code

    root = args.content_root or resolve_content_root()
    if workspace_of(root) is not None:
        return _out(
            "refused: a hosted workspace is erased by the erasure route, which also reaches its "
            "database; this command is for an operator's own tree",
            2,
        )
    try:
        subject = Subject(args.email, args.name, args.domain, args.profile_url)
        receipt = erase_files(
            root,
            subject,
            workspace_id=args.workspace,
            erasure_log=resolve_erasure_log(args.workspace),
            erasure_id=eid,
            dry_run=args.dry_run,
            sequencers=args.sequencer,
        )
    except ErasureEscalation as exc:
        return _out(f"escalated: {exc}", 3)
    except (ErasureRefused, ValueError) as exc:
        return _out(f"refused: {exc}", 2)
    except Exception as exc:  # noqa: BLE001 - any other stop still prints the id to resume with
        # The type only: an operating-system message can carry a path, and a path can name the person.
        return _out(
            f"failed part-way ({type(exc).__name__}); what was done is kept — run the erasure "
            "again with the same erasure id",
            1,
        )
    kept = receipt.dry_run or keep_receipt(root, receipt)
    print(json.dumps(receipt.to_dict(), indent=2))
    if not kept:
        return _out(f"erased, but {receipt.save_error}", 2)
    # Finished, but not complete: a person must look at what was not covered, or at a ledger that
    # does not verify (R3.15, R16).
    if not receipt.complete and not receipt.dry_run:
        return _out(
            "erased, but not complete: an item was not covered or a ledger does not verify; see "
            "not_covered_note in the receipt",
            2,
        )
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
