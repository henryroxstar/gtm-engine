"""Single locked, tail-handling, durable append chokepoint for runtime ledgers (PRD-091 LW-R1).

Developer decision table
------------------------
* ``fsync=True`` when a send, spend, opt-out, gate or audit decision reads the file
  (names in :data:`FSYNC_REQUIRED` always fsync even if ``fsync=False`` is passed).
* ``torn="refuse"`` only when the file's reader must stop on a cut-off line
  (``signal_obs`` shards, erasure deletion journals); every other unchained append uses
  ``torn="terminate"``, which starts the new row on its own line and never deletes a byte.
* A hash-chained ledger goes through :class:`gtm_core.ledgers.Ledgers`
  (:func:`append_chained` / :func:`claim_chained`), never :func:`append`.
* A lock file needs no append mode (use ``os.open(path, os.O_RDWR | os.O_CREAT)``).
* A file written once uses ``os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)``.

Pure stdlib (plus :mod:`gtm_core.ledger_lock` and :mod:`gtm_core.ledger_reads`) and Python 3.11
compatible so the host's bare ``python3`` opt-out merge can import it. Never imports
:mod:`gtm_core.ledgers` or :mod:`gtm_core.locks`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from .ledger_lock import (
    CHAINED_LEDGERS,
    LOCK_WAIT_SECONDS,  # noqa: F401
    AppendLockTimeout,  # noqa: F401
    AppendNotDurable,
    _acquire_flock,
    _fragment_length,
    _open_append_with_created,
    _validate_wait,
    locked_ledger,
    write_all,
)
from .ledger_reads import _read_rows_strict

_logger = logging.getLogger(__name__)

#: Genesis marker for the first chained record in a ledger file (NIST AU-9 tamper-evidence).
GENESIS_HASH = "GENESIS"

#: Sidecar lock file name for folder-locked suppression ledgers and DNC caches.
LOCK_NAME = ".suppression.lock"
SIDECAR_LOCKS: dict[str, str] = {"suppression.csv": LOCK_NAME}
SIBLING_LOCKS: dict[str, str] = {"sources.jsonl": "index.jsonl"}

#: Files whose appends must reach disk (``os.fsync``) before returning (owner decision 091-D1 (a)).
FSYNC_REQUIRED: frozenset[str] = frozenset(
    {
        "dispatch-intents.jsonl",
        "costs.jsonl",
        "history.jsonl",
        "suppression.csv",
        "erasure-log.jsonl",
    }
)

_TORN_POLICIES = frozenset({"terminate", "refuse"})
_LOCK_TOKEN = object()


class TornTailRefused(ValueError):
    """The target file ends mid-line (an earlier write was cut off), so nothing was added."""


def lock_for(path: Path) -> Path:
    """Return the lock file path governing ``path`` (sidecar, sibling, or ``path`` itself)."""
    p = Path(path)
    name = p.name.casefold()
    if name in SIDECAR_LOCKS:
        return p.parent / SIDECAR_LOCKS[name]
    if name in SIBLING_LOCKS:
        return p.parent / SIBLING_LOCKS[name]
    return p


def _norm_path(path: Path) -> Path:
    return Path(os.path.abspath(path))


def _utc_now_iso() -> str:
    """Current UTC time as an ISO-8601 string with a trailing ``Z``."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _line_sha256(line: str) -> str:
    """SHA-256 hex digest of a single ledger line's raw bytes (trailing newline stripped)."""
    return hashlib.sha256(line.rstrip("\n").encode("utf-8")).hexdigest()


def jsonl_lines(text: str) -> list[str]:
    """The lines of a JSONL text as its writer wrote them: split on ``"\\n"`` only, a final newline
    ending the last line rather than starting an empty one.

    Never ``str.splitlines``: it also splits on U+2028, U+2029 and U+0085, which ``json.dumps`` with
    ``ensure_ascii=False`` (:meth:`Ledgers._append_jsonl`) leaves raw inside a string, and an inbound
    reply ``snippet`` is untrusted text that may hold any of them. Split there, one row reads as two
    unparseable fragments, and a writer that joins them back with ``"\\n"`` cuts the row in two on disk
    and breaks the hash chain for good (PRD-081 verify finding C1, 2026-11-16). The chain verifier
    (``gtm_core.ledger_verify.verify_chain``) reads lines the same way.
    """
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def _is_whole_row(fragment: bytes) -> bool:
    """True when ``fragment`` is one complete JSON object: a record, not the front half of one."""
    try:
        return isinstance(json.loads(fragment.decode("utf-8")), dict)
    except (ValueError, UnicodeDecodeError):
        return False


def _cut_torn_tail(path: Path) -> None:
    """Remove an unacknowledged trailing fragment: bytes after the last newline.

    Every record is written as ``line + "\\n"`` in one write, so a file that does not end in a newline
    ends in a write that never finished — a worker killed mid-append. That fragment was never a record
    (nothing was told it succeeded), and left in place the NEXT append lands on the same line and
    fuses the two into one corrupt line: the new spend is lost to a lenient read and a strict read
    refuses for ever (:mod:`gtm_core.ledger_reads`). Called under the append lock, so it cannot be
    another writer's write in progress. A file that ends in a newline, or is empty, is untouched. A fragment
    that is itself one whole JSON object is a record that merely lacks its newline: it is terminated and kept,
    never cut, because erasing it would lose a row from an append-only audit ledger.
    """
    try:
        with path.open("rb+") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            if size == 0:
                return
            fh.seek(size - 1)
            if fh.read(1) == b"\n":
                return
            data_end = size
            block = 65536
            pos = size
            keep = 0  # no newline anywhere: the whole file is one fragment
            while pos > 0:
                start = max(0, pos - block)
                fh.seek(start)
                chunk = fh.read(pos - start)
                idx = chunk.rfind(b"\n")
                if idx != -1:
                    keep = start + idx + 1
                    break
                pos = start
            if keep < data_end:
                fh.seek(keep)
                if _is_whole_row(fh.read(data_end - keep)):
                    fh.seek(0, os.SEEK_END)
                    fh.write(
                        b"\n"
                    )  # a whole record that lacks only its newline: terminate it, keep it
                else:
                    fh.truncate(keep)
    except FileNotFoundError:
        return


def _last_line(path: Path) -> str | None:
    """Return the last non-empty line of ``path`` (newline stripped), or ``None`` if empty/missing.

    Reads backwards from EOF in blocks so a large ledger is not scanned front-to-back on every
    append (O(tail), not O(file)).
    """
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)  # SEEK_END
            end = fh.tell()
            if end == 0:
                return None
            block = 8192
            data = b""
            pos = end
            while pos > 0:
                step = min(block, pos)
                pos -= step
                fh.seek(pos)
                data = fh.read(step) + data
                # Once we have a newline separating the last line from a prior one, stop.
                stripped = data.rstrip(b"\n")
                if b"\n" in stripped:
                    break
            last = data.rstrip(b"\n").rsplit(b"\n", 1)[-1]
            if not last:
                return None
            return last.decode("utf-8", errors="surrogateescape")
    except (OSError, FileNotFoundError):
        return None


def _recent_rows(path: Path, nbytes: int = 65536) -> list[dict]:
    """The JSON rows in the last ``nbytes`` of ``path``, oldest first; a partial or bad line is skipped."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            end = fh.tell()
            fh.seek(max(0, end - nbytes))
            data = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    rows: list[dict] = []
    for line in data.split("\n")[1 if end > nbytes else 0 :]:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _fsync_dir(directory: Path) -> None:
    """Persist a newly created file's directory entry via ``os.fsync``."""
    dir_fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        msg = (
            f"{directory.name}: the file was written, but the parent folder did not confirm it "
            f"(fsync failed: {exc.strerror or exc}). Do not append it again; check the disk."
        )
        args = (exc.errno, msg) if exc.errno is not None else (msg,)
        raise AppendNotDurable(*args) from exc
    finally:
        os.close(dir_fd)


def _validate_append_args(target: Path, data: str, torn: str, fsync: bool) -> None:
    if not isinstance(fsync, bool):
        raise TypeError(f"fsync must be a bool, got {type(fsync).__name__}")
    if target.name.casefold() in CHAINED_LEDGERS:
        raise ValueError(
            f"{target.name} is a hash-chained ledger; write it through gtm_core.ledgers.Ledgers."
        )
    if torn not in _TORN_POLICIES:
        raise ValueError(f"torn must be one of {sorted(_TORN_POLICIES)}, got {torn!r}")
    if not data or not data.endswith("\n"):
        raise ValueError("append requires one or more complete newline-terminated records")


class Appender:
    """Exclusive-lock writer yielded only by :func:`held`."""

    def __init__(
        self,
        _token: object = None,
        *,
        path: Path,
        lock_path: Path,
        fh: TextIO | None,
        nofollow: bool,
        create_mode: int | None,
        writable: bool,
        created: bool,
    ) -> None:
        if _token is not _LOCK_TOKEN:
            raise RuntimeError("Appender can only be constructed by held()")
        self._path = path
        self._lock_path = lock_path
        self._fh = fh
        self._nofollow = nofollow
        self._create_mode = create_mode
        self._writable = writable
        self._created = created
        self._closed = False
        self._extra_fhs: dict[Path, TextIO] = {}
        self._created_targets: set[Path] = set()
        if created:
            self._created_targets.add(_norm_path(path))
        self._dir_fsynced: set[Path] = set()

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("Appender lock has been released; cannot use outside held()")

    def _close(self) -> None:
        self._closed = True
        for extra_fh in self._extra_fhs.values():
            extra_fh.close()
        self._extra_fhs.clear()

    def _handle_for(self, target: Path) -> tuple[TextIO, bool]:
        norm_target = _norm_path(target)
        norm_self = _norm_path(self._path)
        if norm_target == norm_self and self._fh is not None:
            return self._fh, norm_target in self._created_targets
        if norm_target in self._extra_fhs:
            return self._extra_fhs[norm_target], norm_target in self._created_targets
        fh, created = _open_append_with_created(
            target, nofollow=self._nofollow, mode=self._create_mode
        )
        if created:
            self._created_targets.add(norm_target)
        self._extra_fhs[norm_target] = fh
        return fh, created

    def tail_rows(self, nbytes: int = 65536) -> list[dict]:
        """Return parsed JSON dicts from the last ``nbytes`` of the held file under the lock."""
        self._require_open()
        return _recent_rows(self._path, nbytes=nbytes)

    def append(self, data: str, *, torn: str, fsync: bool, to: Path | None = None) -> None:
        """Append whole newline-terminated record(s) under the held lock."""
        self._require_open()
        if not self._writable:
            raise ValueError("cannot append under a read-only held(..., create=False) lock")
        target = self._path if to is None else Path(to)
        if to is not None and _norm_path(lock_for(target)) != _norm_path(self._lock_path):
            raise ValueError(
                f"{target.name} uses lock {lock_for(target)}, not held lock {self._lock_path}"
            )
        _validate_append_args(target, data, torn, fsync)

        fh, target_created = self._handle_for(target)
        fd = fh.fileno()
        size = os.fstat(fd).st_size
        glue = ""
        last_byte = os.pread(fd, 1, size - 1) if size > 0 else b""
        if last_byte and torn == "refuse" and last_byte != b"\n":
            raise TornTailRefused(
                f"{target.name} ends mid-line (an earlier write was cut off), so nothing was "
                "added. Remove the last, incomplete line by hand, then run again (for an "
                "erasure journal, run the erasure again with the same erasure id)."
            )
        if last_byte and torn == "terminate" and last_byte not in (b"\n", b"\r"):
            _logger.error(
                "%s ended mid-line (%d bytes after the last newline; an earlier write was cut off). "
                "The new row starts on its own line; the fragment is kept.",
                target.name,
                _fragment_length(fd, size),
            )
            glue = "\n"

        must_fsync = fsync or target.name.casefold() in FSYNC_REQUIRED
        write_all(fh, glue + data, fsync=must_fsync, label=target.name)
        norm_target = _norm_path(target)
        if must_fsync and target_created and norm_target not in self._dir_fsynced:
            _fsync_dir(target.parent)
            self._dir_fsynced.add(norm_target)


@contextmanager
def _sidecar_lock(lock_path: Path, target: Path, wait: float, create: bool) -> Iterator[None]:
    deadline = time.monotonic() + wait
    if create:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fh = lock_path.open("a" if create else "r", encoding="utf-8")
    try:
        _acquire_flock(lock_fh, target, wait, deadline)
        yield
    finally:
        lock_fh.close()


def _resolve_lock(target: Path, sidecar: Path | None, create: bool) -> tuple[Path, bool]:
    name = target.name.casefold()
    resolved = lock_for(target)
    if sidecar is not None:
        sc = Path(sidecar)
        if name in SIDECAR_LOCKS and _norm_path(sc) != _norm_path(resolved):
            raise ValueError(f"{target.name} must use sidecar lock {resolved}, got {sc}")
        return sc, True
    if not create and name in SIBLING_LOCKS and not resolved.exists() and not resolved.is_symlink():
        return target, False
    return resolved, name in SIDECAR_LOCKS


@contextmanager
def held(
    path: Path,
    *,
    sidecar: Path | None = None,
    timeout: float | None = None,
    nofollow: bool = False,
    create_mode: int | None = None,
    create: bool = True,
) -> Iterator[Appender]:
    """Acquire ``path``'s append lock (sidecar, sibling, or data file) and yield an :class:`Appender`."""
    target = Path(path)
    if create and target.name.casefold() in CHAINED_LEDGERS:
        raise ValueError(
            f"{target.name} is a hash-chained ledger; write it through gtm_core.ledgers.Ledgers."
        )
    lock_path, is_sidecar = _resolve_lock(target, sidecar, create)
    same_file = not is_sidecar and _norm_path(lock_path) == _norm_path(target)
    created_out: list[bool] = []
    if is_sidecar:
        ctx: AbstractContextManager[TextIO | None] = _sidecar_lock(
            lock_path, target, _validate_wait(timeout), create
        )
    else:
        if create:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
        ctx = locked_ledger(
            lock_path,
            timeout=timeout,
            nofollow=nofollow,
            mode=create_mode if same_file else None,
            create=create,
            _created_out=created_out,
        )
    with ctx as fh:
        appender = Appender(
            _LOCK_TOKEN,
            path=target,
            lock_path=lock_path,
            fh=fh if same_file else None,
            nofollow=nofollow,
            create_mode=create_mode,
            writable=create,
            created=any(created_out[-1:]) if same_file else False,
        )
        try:
            yield appender
        finally:
            appender._close()


def append(
    path: Path,
    data: str,
    *,
    torn: str,
    fsync: bool,
    create_mode: int | None = None,
    timeout: float | None = None,
    nofollow: bool = False,
) -> None:
    """Acquire ``path``'s lock, handle any torn tail per ``torn``, write ``data``, and optionally fsync."""
    target = Path(path)
    _validate_append_args(target, data, torn, fsync)
    with held(target, timeout=timeout, nofollow=nofollow, create_mode=create_mode) as writer:
        writer.append(data, torn=torn, fsync=fsync)


_HEAD_HOOK: Callable[[str, int, str], None] | None = None


def register_head_hook(hook: Callable[[str, int, str], None] | None) -> None:
    """Register an optional sync callback invoked with (ledger_name, line_count, head_sha256)."""
    global _HEAD_HOOK
    _HEAD_HOOK = hook


def _count_nonempty_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open("r", encoding="utf-8") as existing:
        return sum(1 for raw in existing if raw.strip())


def _write_chained_record(
    fh: TextIO,
    path: Path,
    enriched: dict,
    *,
    created: bool = False,
    on_head: Callable[[str, int, str], None] | None = None,
) -> dict:
    effective_hook = on_head if on_head is not None else _HEAD_HOOK
    last = _last_line(path)
    prior_lines = _count_nonempty_lines(path) if effective_hook is not None else 0
    enriched["prev_sha256"] = _line_sha256(last) if last is not None else GENESIS_HASH
    line = json.dumps(enriched, ensure_ascii=False)
    must_fsync = path.name.casefold() in FSYNC_REQUIRED
    write_all(fh, line + "\n", fsync=must_fsync, label=path.name)
    if must_fsync and created:
        _fsync_dir(path.parent)
    if effective_hook is not None:
        effective_hook(path.name, prior_lines + 1, _line_sha256(line))
    return enriched


def append_chained(
    path: Path,
    record: dict,
    *,
    once: Callable[[dict], bool] | None = None,
    on_head: Callable[[str, int, str], None] | None = None,
) -> dict:
    """Append one hash-chained record under ``path``'s exclusive lock (NIST AU-9)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    enriched = dict(record)
    enriched.setdefault("ts", _utc_now_iso())
    created_out: list[bool] = []
    with locked_ledger(target, _created_out=created_out) as fh:
        _cut_torn_tail(target)
        if once is not None:
            for seen in reversed(_recent_rows(target)):
                if once(seen):
                    return seen
        return _write_chained_record(
            fh, target, enriched, created=any(created_out[-1:]), on_head=on_head
        )


def claim_chained(
    path: Path,
    guard: Callable[[list[dict]], Any],
    record: dict,
    *,
    on_head: Callable[[str, int, str], None] | None = None,
) -> tuple[Any, dict | None]:
    """Check ``guard(_read_rows_strict(path))`` and append one chained record under one lock."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    enriched = dict(record)
    enriched.setdefault("ts", _utc_now_iso())
    created_out: list[bool] = []
    with locked_ledger(target, _created_out=created_out) as fh:
        _cut_torn_tail(target)
        refusal = guard(_read_rows_strict(target))
        if refusal is not None:
            return refusal, None
        return None, _write_chained_record(
            fh, target, enriched, created=any(created_out[-1:]), on_head=on_head
        )
