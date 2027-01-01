"""The retention limit: erase one company's prospect files and rows that are older than it.

PRD-081 ``GE-R14``; finding ``N-23``. **Owner decisions (081-OD-8 and the owner default of
2026-11-15):** 12 months by default, per workspace; a workspace may set it shorter, never below 90
days and never longer; the scheduled sweep runs in production. The numbers have one home in code,
:data:`PLATFORM_DEFAULT_DAYS` and :data:`MINIMUM_DAYS`; ``V077``'s CHECK restates them at the table.
The scheduled sweep (``backend/services/retention.py``, in the queue worker) calls
:func:`erase_past_limit` for each company folder :func:`company_folders` names in each workspace.

**What it erases and what it keeps** is stated once, in the runtime contract's reference section
"The retention sweep". Every rule here fails toward KEEPING data: a status, a date, a folder or a
file it cannot place is kept and counted, never erased.

**It walks with directory descriptors and never follows a link.** A hosted run owns its workspace's
content tree, so it can swap any folder for a link to another workspace at any moment. Every level
(the content root, the company folder, ``prospects/``, ``accounts/<a>/``, ``.archive/...``) is opened
relative to the one above with ``O_NOFOLLOW``, a file is checked with ``lstat`` through that
descriptor, and it is removed with ``os.unlink(name, dir_fd=...)`` on that same descriptor. A folder
swapped after it was opened is never re-entered by path, so there is no gap between the check and
the removal. The two locks are taken through the same descriptors (``.lock`` and
``prospects/.latest.lock``, the files :func:`gtm_core.locks.profile_lock` and
:func:`gtm_core.prospects_lock.ledger_lock` flock), so this pass is ordered against every other
writer and never touches a lock file outside its own folder.

**Archives and snapshots are retained data.** The manual command's ``.archive/*.gz`` copies and the
ledger's ``.snapshots/`` copies are readable, so this pass never writes one (it unlinks, and takes no
snapshot before rewriting the ledger), erases an archive at the limit, and removes past-limit rows
from every snapshot. An archive keeps its source's modification time (``retention_sweep._archive``).

**A budget.** With ``max_items``, the pass stops (:class:`OverPlan`) before the erasure that would take
it past that many items: the worker passes what its dry run counted, so an apply never erases more
than the plan it logged.

**Who may call it.** No command line: only the worker's sweep calls it, and the module is on
``agent.permissions.DESTRUCTIVE_COMMANDS`` (every verb), so no run's shell can name it.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gtm_core.ledgers import GENESIS_HASH, _line_sha256
from gtm_core.locks import LockBusy
from gtm_core.paths import _safe_segment
from gtm_core.retention_sweep import _is_target_pii_file
from gtm_core.slugify import slug

#: The platform default, and the longest a workspace may set: 12 months (081-OD-8).
PLATFORM_DEFAULT_DAYS = 365
#: The shortest a workspace may set (owner default, 2026-11-15): past the 60-day re-offer window
#: ``gtm_core/exclude_set.py`` reads, with margin for a sequence still running.
MINIMUM_DAYS = 90

#: The only account statuses whose row, and whose account folder, the limit erases: before any
#: reply, relationship or exclusion. Every other status, known or not, is kept.
ERASABLE_ACCOUNT_STATUSES = frozenset({"new", "contact-resolved", "contact-defective"})
#: A ledger row is erasable in those statuses or with none at all.
_ERASABLE_ROW_STATUSES = ERASABLE_ACCOUNT_STATUSES | {""}
#: A date before this (0, 1970) is a default or a broken clock, not a record: the row is undatable.
_UNDATABLE_BEFORE = datetime(1971, 1, 1, tzinfo=UTC)

#: A company folder's name under a workspace's ``content/``: the database's CHECK on
#: ``profiles.profile_name`` (V001) with the 80-character limit of the activate request, the same rule
#: the ledger-shrink watch enters by. ``_workspace`` and ``_system`` fail it on purpose: they are the
#: workspace's opt-out ledger and the backend's own folder, never a company's prospect data.
_COMPANY = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")

_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
_READ = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
_LOCK = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
_ARCHIVE_DEPTH = 6

#: PI-R3.3: the readable person fields an aged opt-out history line carries (the audit event, its
#: timestamp and the recipient_key dup-send guard stay). Redacting them recomputes the hash chain.
_HISTORY_PII_FIELDS = ("email", "replied_from", "subject", "snippet", "recipients")
_OPTOUT_EVENTS = frozenset(
    {"optout_detected", "optout_unreadable", "optout_recorded_workspace_only"}
)
#: The opt-out ledger under ``sequences/.pool/`` is never swept (R21): the row IS the exclusion.
_POOL_PROTECTED = frozenset({"suppression.csv"})


class OverPlan(RuntimeError):
    """The next erasure would take this pass past the number of items its plan counted."""


def effective_limit_days(stored: int | None) -> int:
    """The limit a workspace's stored value means, in days. ``None`` (no setting) is the platform
    default; longer than the default is clamped to it (the table refuses one; this keeps "never
    longer" true if a value got past it). Below :data:`MINIMUM_DAYS` raises ``ValueError``, and the
    caller skips that workspace: a value the table should have refused is not a reason to erase."""
    if stored is None:
        return PLATFORM_DEFAULT_DAYS
    days = int(stored)
    if days < MINIMUM_DAYS:
        raise ValueError(
            f"a retention limit of {days} days is below the {MINIMUM_DAYS}-day minimum"
        )
    return min(days, PLATFORM_DEFAULT_DAYS)


@dataclass
class LimitResult:
    """One company's pass. With ``applied`` False every list is what WOULD be erased."""

    applied: bool = False
    export_files: list[Path] = field(default_factory=list)
    account_files: list[Path] = field(default_factory=list)
    ledger_rows: list[str] = field(default_factory=list)
    snapshot_rows: int = 0
    archive_files: list[Path] = field(default_factory=list)
    unmatched_account_files: list[Path] = field(default_factory=list)
    pool_files: list[Path] = field(default_factory=list)
    eval_files: list[Path] = field(default_factory=list)
    history_optout_rows: int = 0
    kept_account_folders: list[str] = field(default_factory=list)
    kept_rows: int = 0  # past the limit, but in a status the limit does not erase
    undatable: int = 0  # rows and files with no admissible date: kept
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    errors: list[tuple[Path, str]] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        """What the pass erased (or would), by kind: numbers only, safe to log."""
        return {
            "export_files": len(self.export_files),
            "account_files": len(self.account_files),
            "ledger_rows": len(self.ledger_rows),
            "snapshot_rows": self.snapshot_rows,
            "archive_files": len(self.archive_files),
            "unmatched_account_files": len(self.unmatched_account_files),
            "pool_files": len(self.pool_files),
            "eval_files": len(self.eval_files),
            "history_optout_rows": self.history_optout_rows,
        }

    def kept(self) -> dict[str, int]:
        """What the pass kept although it is past the limit, by why: numbers only."""
        return {
            "account_folders": len(self.kept_account_folders),
            "rows_in_a_kept_status": self.kept_rows,
            "undatable": self.undatable,
        }

    @property
    def total(self) -> int:
        return sum(self.counts().values())


@dataclass
class _Pass:
    tree: Path  # content_root/<profile>, for reporting only: nothing is opened by this path
    cutoff: datetime
    floor: datetime  # earlier than this is undatable
    apply: bool
    max_items: int | None
    result: LimitResult

    def spend(self, n: int) -> None:
        """Raise :class:`OverPlan` before an erasure of ``n`` items that would exceed the budget."""
        if self.apply and self.max_items is not None and self.result.total + n > self.max_items:
            raise OverPlan(
                f"{self.result.total} erased, {n} more would pass the {self.max_items} planned"
            )

    def past(self, moment: datetime | None) -> bool | None:
        """True past the limit, False inside it, None when ``moment`` is not an admissible date."""
        if moment is None or moment < self.floor:
            return None
        return moment < self.cutoff


def company_folders(content_root: Path) -> list[str]:
    """The company folders directly under a workspace's ``content/``, sorted: real folders only (a link
    is never entered, whatever it points at) named by :data:`_COMPANY`. A ``content/`` that is itself a
    link, or missing, has none."""
    try:
        fd = os.open(content_root, _DIR)
    except OSError:
        return []
    try:
        return [n for n, st in _entries(fd) if stat.S_ISDIR(st.st_mode) and is_company_name(n)]
    finally:
        os.close(fd)


def is_company_name(name: str) -> bool:
    """True when ``name`` is shaped like a company folder (:data:`_COMPANY`)."""
    return _COMPANY.fullmatch(name) is not None


def _entries(dir_fd: int) -> list[tuple[str, os.stat_result]]:
    """Each name in the folder ``dir_fd`` with its own ``lstat`` (a link is reported as a link)."""
    out = []
    for name in sorted(os.listdir(dir_fd)):
        try:
            out.append((name, os.stat(name, dir_fd=dir_fd, follow_symlinks=False)))
        except OSError:
            continue
    return out


@contextlib.contextmanager
def _sub(name: str, parent_fd: int | None) -> Iterator[int | None]:
    """The real folder ``name`` inside ``parent_fd``, opened without following a link; None otherwise."""
    if parent_fd is None:
        yield None
        return
    try:
        fd = os.open(name, _DIR, dir_fd=parent_fd)
    except OSError:
        yield None
        return
    try:
        yield fd
    finally:
        os.close(fd)


def _open_company(content_root: Path, profile: str) -> int | None:
    """The company folder's descriptor: ``content_root`` and the folder are each opened without
    following a link, so a link at either is refused. None when either is missing or a link."""
    try:
        root_fd = os.open(content_root, _DIR)
    except OSError:
        return None
    try:
        return os.open(profile, _DIR, dir_fd=root_fd)
    except OSError:
        return None
    finally:
        os.close(root_fd)


@contextlib.contextmanager
def _flock(name: str, dir_fd: int, *, wait: bool, profile: str) -> Iterator[None]:
    fd = os.open(name, _LOCK, 0o644, dir_fd=dir_fd)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockBusy(profile) from exc
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the flock


def _moment(raw: Any) -> datetime | None:
    """A row's ``added_at`` as a UTC instant, or None. A value with no offset is read as UTC."""
    try:
        moment = datetime.fromisoformat(str(raw or "").strip())
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _status(record: dict[str, Any]) -> str:
    return str(record.get("status") or "").strip().lower().replace("_", "-")


def _row_verdict(record: Any, p: _Pass) -> str:
    """``erase`` only for a dated row past the limit in an erasable status; else why it is kept:
    ``undatable`` (no admissible ``added_at``), ``inside`` (within the limit) or ``status``."""
    if not isinstance(record, dict):
        return "undatable"
    when = p.past(_moment(record.get("added_at")))
    if when is None:
        return "undatable"
    if not when:
        return "inside"
    return "erase" if _status(record) in _ERASABLE_ROW_STATUSES else "status"


def _read_json(name: str, dir_fd: int) -> Any:
    fd = os.open(name, _READ, dir_fd=dir_fd)
    with os.fdopen(fd, encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(name: str, dir_fd: int, data: Any) -> None:
    """Replace ``name`` in ``dir_fd`` atomically: a new file beside it, renamed over it."""
    tmp = f".{name}.retention-{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dir_fd)
        raise


def _erase_files(
    dir_fd: int | None,
    rel: Path,
    bucket: list[Path],
    p: _Pass,
    *,
    csv_only: bool,
    skip_names: frozenset[str] = frozenset(),
) -> None:
    """Regular files directly in ``dir_fd`` past the limit; with ``csv_only``, only the export
    names the manual sweep targets (never a protected name such as ``suppression.csv``).
    ``skip_names`` are never touched at any age (the ``.pool`` opt-out ledger)."""
    if dir_fd is None:
        return
    for name, st in _entries(dir_fd):
        if not stat.S_ISREG(st.st_mode):
            continue
        if name in skip_names:
            continue
        if csv_only and not _is_target_pii_file(Path(name)):
            continue
        when = p.past(datetime.fromtimestamp(st.st_mtime, UTC))
        if when is None:
            p.result.undatable += 1
            continue
        if not when:
            continue
        p.spend(1)
        if p.apply:
            try:
                os.unlink(name, dir_fd=dir_fd)
            except OSError as err:
                p.result.errors.append((p.tree / rel / name, type(err).__name__))
                continue
        bucket.append(p.tree / rel / name)


def _erasable_folders(prospects_fd: int | None, p: _Pass) -> tuple[set[str], set[str], bool]:
    """``(erasable, named, ledger_ok)``: account folders a ledger row names in an erasable status and
    no row names in any other; every folder any row names; and whether the ledger was read. No ledger,
    or one that cannot be read, names none and is not OK: every folder is kept (PI-R3.3 erases an
    unmatched folder's aged files only when the ledger was read and names nothing in it)."""
    if prospects_fd is None:
        return set(), set(), False
    try:
        items = _read_json("latest.json", prospects_fd).get("items", [])
    except FileNotFoundError:
        return set(), set(), False
    except (OSError, ValueError, AttributeError) as err:
        p.result.errors.append((p.tree / "prospects" / "latest.json", type(err).__name__))
        return set(), set(), False
    erasable: set[str] = set()
    kept: set[str] = set()
    for record in items if isinstance(items, list) else []:
        if not isinstance(record, dict):
            continue
        keys = {str(record.get("id") or "").strip().lower(), slug(str(record.get("company") or ""))}
        (erasable if _status(record) in ERASABLE_ACCOUNT_STATUSES else kept).update(keys)
    named = (erasable | kept) - {""}
    return erasable - kept - {""}, named, True


def _sweep_accounts(
    company_fd: int, erasable: set[str], named: set[str], ledger_ok: bool, p: _Pass
) -> None:
    with _sub("accounts", company_fd) as acc_fd:
        if acc_fd is None:
            return
        for name, st in _entries(acc_fd):
            if not stat.S_ISDIR(st.st_mode):
                continue
            if name in erasable:
                bucket = p.result.account_files
            elif ledger_ok and name not in named:
                # PI-R3.3: an unmatched folder (no ledger row names it) holds prospect PII with no
                # end date; its aged files go. A folder a kept-status row names stays.
                bucket = p.result.unmatched_account_files
            else:
                p.result.kept_account_folders.append(name)
                continue
            with _sub(name, acc_fd) as folder_fd:
                _erase_files(folder_fd, Path("accounts") / name, bucket, p, csv_only=False)
                if p.apply and folder_fd is not None and not os.listdir(folder_fd):
                    with contextlib.suppress(OSError):
                        os.rmdir(name, dir_fd=acc_fd)


def _sweep_exports(prospects_fd: int | None, p: _Pass) -> None:
    bucket = p.result.export_files
    _erase_files(prospects_fd, Path("prospects"), bucket, p, csv_only=True)
    with _sub("sequences", prospects_fd) as seq_fd:
        _erase_files(seq_fd, Path("prospects/sequences"), bucket, p, csv_only=True)
        # PI-R3.3: the master list / verification hold under .pool/ is swept, never the opt-out ledger.
        with _sub(".pool", seq_fd) as pool_fd:
            _erase_files(
                pool_fd,
                Path("prospects/sequences/.pool"),
                p.result.pool_files,
                p,
                csv_only=False,
                skip_names=_POOL_PROTECTED,
            )
    with _sub("by-product", prospects_fd) as by_fd:
        if by_fd is None:
            return
        for name, st in _entries(by_fd):
            try:
                _safe_segment(name, "product")
            except ValueError:
                continue
            if stat.S_ISDIR(st.st_mode):
                with _sub(name, by_fd) as product_fd:
                    _erase_files(
                        product_fd, Path("prospects/by-product") / name, bucket, p, csv_only=True
                    )


def _sweep_rows(name: str, dir_fd: int, rel: Path, p: _Pass, *, count_kept: bool) -> list[str]:
    """Drop past-limit erasable rows from the ledger-shaped JSON file ``name``; the names dropped.
    ``count_kept`` counts the rows kept past the limit (the ledger, not each of its snapshots)."""
    try:
        data = _read_json(name, dir_fd)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as err:
        p.result.errors.append((p.tree / rel / name, type(err).__name__))
        return []
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        p.result.errors.append((p.tree / rel / name, "not a ledger (no items array)"))
        return []
    kept: list[Any] = []
    gone: list[str] = []
    for item in items:
        verdict = _row_verdict(item, p)
        if verdict == "erase":
            gone.append(str(item.get("company") or item.get("id") or "unknown"))
            continue
        kept.append(item)
        if count_kept and verdict == "undatable":
            p.result.undatable += 1
        elif count_kept and verdict == "status":
            p.result.kept_rows += 1
    if gone:
        p.spend(len(gone))
        if p.apply:
            data["items"] = kept
            _write_json(name, dir_fd, data)
    return gone


def _sweep_ledger_and_snapshots(prospects_fd: int | None, p: _Pass) -> None:
    if prospects_fd is None:
        return
    # The ledger's own write lock, through this folder's descriptor (module docstring).
    with (
        _flock(".latest.lock", prospects_fd, wait=True, profile=p.tree.name)
        if p.apply
        else contextlib.nullcontext()
    ):
        p.result.ledger_rows.extend(
            _sweep_rows("latest.json", prospects_fd, Path("prospects"), p, count_kept=True)
        )
    with _sub(".snapshots", prospects_fd) as snap_fd:
        if snap_fd is None:
            return
        for name, st in _entries(snap_fd):
            if stat.S_ISREG(st.st_mode) and name.startswith("latest-") and name.endswith(".json"):
                rel = Path("prospects/.snapshots")
                p.result.snapshot_rows += len(_sweep_rows(name, snap_fd, rel, p, count_kept=False))


def _sweep_archive(
    dir_fd: int | None, rel: Path, p: _Pass, depth: int = 0, bucket: list[Path] | None = None
) -> None:
    """Every regular file under ``prospects/.archive/`` (no link followed) past the limit. With
    ``bucket`` it sweeps another company file tree the same way (PI-R3.3: ``evals/``)."""
    if dir_fd is None or depth > _ARCHIVE_DEPTH:
        return
    target = p.result.archive_files if bucket is None else bucket
    _erase_files(dir_fd, rel, target, p, csv_only=False)
    for name, st in _entries(dir_fd):
        if stat.S_ISDIR(st.st_mode):
            with _sub(name, dir_fd) as child:
                _sweep_archive(child, rel / name, p, depth + 1, bucket)


def _sweep_history(company_fd: int, p: _Pass) -> None:
    """PI-R3.3: redact the readable person fields of aged opt-out lines in ``history.jsonl``, keeping
    the audit event, its timestamp and the recipient_key guard. The hash chain is recomputed over the
    new lines so the ledger still verifies and its line count never shrinks (the shrink alert watches
    the count, not the bytes). A line inside the window, or not an opt-out, is left readable."""
    try:
        fd = os.open("history.jsonl", _READ, dir_fd=company_fd)
    except OSError:
        return  # missing or unreadable: kept, never a crash
    with os.fdopen(fd, encoding="utf-8") as fh:
        text = fh.read()
    if not text.strip():
        return
    trailing_nl = text.endswith("\n")
    parsed: list[tuple[str, dict[str, Any] | None, bool]] = []
    for raw in text.splitlines():
        if not raw.strip():
            parsed.append((raw, None, False))
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            rec = None
        record = rec if isinstance(rec, dict) else None
        parsed.append((raw, record, record is not None and "prev_sha256" in record))
    redact = {
        i
        for i, (_raw, rec, _had) in enumerate(parsed)
        if rec is not None
        and rec.get("event") in _OPTOUT_EVENTS
        and p.past(_moment(rec.get("ts"))) is True
        and any(rec.get(f) for f in _HISTORY_PII_FIELDS)
    }
    if not redact:
        return
    p.spend(len(redact))
    if not p.apply:
        p.result.history_optout_rows += len(redact)
        return
    new_lines: list[str] = []
    prev_sha: str | None = None
    for i, (raw, rec, had) in enumerate(parsed):
        if rec is None:
            new_lines.append(raw)
            prev_sha = _line_sha256(raw)
            continue
        if i in redact:
            for f in _HISTORY_PII_FIELDS:
                if rec.get(f):
                    rec[f] = "[REDACTED]"
        if had:
            rec["prev_sha256"] = GENESIS_HASH if prev_sha is None else prev_sha
        new_raw = json.dumps(rec, ensure_ascii=False)
        new_lines.append(new_raw)
        prev_sha = _line_sha256(new_raw)
    out = "\n".join(new_lines) + ("\n" if trailing_nl else "")
    tmp = f".history.jsonl.retention-{os.getpid()}.tmp"
    wfd = os.open(
        tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=company_fd
    )
    try:
        with os.fdopen(wfd, "w", encoding="utf-8") as fh:
            fh.write(out)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, "history.jsonl", src_dir_fd=company_fd, dst_dir_fd=company_fd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=company_fd)
        raise
    p.result.history_optout_rows += len(redact)


def erase_past_limit(
    profile: str,
    *,
    limit_days: int,
    content_root: Path,
    now: datetime | None = None,
    apply: bool = False,
    not_before: datetime | None = None,
    max_items: int | None = None,
) -> LimitResult:
    """Plan — or, with ``apply=True``, perform — the retention limit for one company folder.

    ``content_root`` is the workspace's ``content/``. ``not_before`` is the workspace's creation: a
    date earlier than it is undatable and kept. Without ``apply`` nothing on disk changes, not even a
    lock file. With it, the company's profile lock is taken without waiting (``LockBusy`` while a run
    holds it) and :class:`OverPlan` stops the pass before it erases more than ``max_items``. A link at
    the content root or the company folder is never entered. ``ValueError`` for a limit under
    :data:`MINIMUM_DAYS` or an unsafe profile name.
    """
    if limit_days < MINIMUM_DAYS:
        raise ValueError(
            f"a retention limit of {limit_days} days is below the {MINIMUM_DAYS}-day minimum"
        )
    _safe_segment(profile, "profile")
    now = now or datetime.now(UTC)
    p = _Pass(
        tree=content_root / profile,
        cutoff=now - timedelta(days=limit_days),
        floor=max(not_before or _UNDATABLE_BEFORE, _UNDATABLE_BEFORE),
        apply=apply,
        max_items=max_items,
        result=LimitResult(applied=apply),
    )
    company_fd = _open_company(content_root, profile)
    if company_fd is None:
        p.result.skipped.append((p.tree, "missing, or a link: never entered"))
        return p.result
    try:
        lock = (
            _flock(".lock", company_fd, wait=False, profile=profile)
            if apply
            else contextlib.nullcontext()
        )
        with lock, _sub("prospects", company_fd) as prospects_fd:
            erasable, named, ledger_ok = _erasable_folders(prospects_fd, p)
            _sweep_exports(prospects_fd, p)
            _sweep_accounts(company_fd, erasable, named, ledger_ok, p)
            _sweep_ledger_and_snapshots(prospects_fd, p)
            with _sub(".archive", prospects_fd) as archive_fd:
                _sweep_archive(archive_fd, Path("prospects/.archive"), p)
            with _sub("evals", company_fd) as eval_fd:
                _sweep_archive(eval_fd, Path("evals"), p, bucket=p.result.eval_files)
            _sweep_history(company_fd, p)
    finally:
        os.close(company_fd)
    return p.result
