"""The append lock every chained ledger writer takes (``gtm_core.ledgers``, the erasure, its log).

Phase A (PRD-091 ``LW-R8``) adds a bounded wait, lock-release-on-close so no buffered byte can
reach the file after the unlock, an unbuffered ``write_all``, and ``append_line`` for non-chained
ledgers. Pure stdlib.
"""

from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

try:  # POSIX advisory file lock; absent on non-POSIX (tests still run, just unlocked)
    import fcntl
except ImportError:  # pragma: no cover — Windows/other
    fcntl = None  # type: ignore[assignment]

_logger = logging.getLogger(__name__)

#: Bounded wait matching suppression's lock bound so a stuck holder never pins an executor thread.
LOCK_WAIT_SECONDS = 30.0
_LOCK_POLL_SECONDS = 0.05

#: Hash-chained ledgers whose writes must carry ``prev_sha256`` via ``gtm_core.ledgers.Ledgers``.
CHAINED_LEDGERS = frozenset(
    {"history.jsonl", "costs.jsonl", "denials.jsonl", "dispatch-intents.jsonl"}
)


class AppendLockTimeout(TimeoutError):
    """Another writer held the lock for longer than the bound. Nothing was written; retrying is safe."""


class AppendNotDurable(OSError):
    """The row was written and is visible, but ``os.fsync`` failed; do not append it again."""


def _timeout_error(path: Path, wait: float) -> AppendLockTimeout:
    return AppendLockTimeout(
        f"{path}: another writer has held the lock for more than {wait:g}s; "
        "nothing was written. Run again; if it keeps happening, find the stuck process."
    )


def _validate_wait(timeout: float | None) -> float:
    wait = LOCK_WAIT_SECONDS if timeout is None else timeout
    if (
        isinstance(wait, bool)
        or not isinstance(wait, int | float)
        or not math.isfinite(wait)
        or wait < 0
    ):
        raise ValueError(f"timeout must be a finite non-negative number, got {wait!r}")
    return float(wait)


def _acquire_flock(fh: TextIO, path: Path, wait: float, deadline: float) -> None:
    if isinstance(wait, bool) or not math.isfinite(wait) or wait < 0 or not math.isfinite(deadline):
        raise ValueError(f"timeout must be a finite non-negative number, got {wait!r}")
    if fcntl is None:
        return
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise _timeout_error(path, wait) from None
            time.sleep(min(_LOCK_POLL_SECONDS, max(0.0, deadline - time.monotonic())))


def _open_append_with_created(
    path: Path, *, nofollow: bool = False, mode: int | None = None
) -> tuple[TextIO, bool]:
    """Open ``path`` for appending, returning ``(handle, created)`` atomically."""
    flags = os.O_RDWR | os.O_APPEND | (os.O_NOFOLLOW if nofollow else 0)
    open_mode = 0o644 if mode is None else mode
    fd: int | None = None
    created = False
    if path.exists():
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            fd = None
    if fd is None:
        for _ in range(16):
            try:
                fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, open_mode)
                created = True
                break
            except FileExistsError:
                try:
                    fd = os.open(path, flags)
                    created = False
                    break
                except FileNotFoundError:
                    # Target was unlinked concurrently (or is a dangling symlink when nofollow=False).
                    if not nofollow and path.is_symlink():
                        fd = os.open(path, flags | os.O_CREAT, open_mode)
                        created = False
                        break
    if fd is None:
        fd = os.open(path, flags | os.O_CREAT, open_mode)
        created = False
    try:
        if mode is not None and (created or os.fstat(fd).st_size == 0):
            os.fchmod(fd, mode)
        return os.fdopen(fd, "a+", encoding="utf-8"), created
    except BaseException:
        os.close(fd)
        raise


def open_append_handle(path: Path, *, nofollow: bool = False, mode: int | None = None) -> TextIO:
    """Open ``path`` for appending, honouring ``nofollow`` and atomic ``mode`` on creation."""
    fh, _ = _open_append_with_created(path, nofollow=nofollow, mode=mode)
    return fh


def _open_for_lock(
    path: Path, *, nofollow: bool, mode: int | None, create: bool, track_created: bool = False
) -> tuple[TextIO, bool]:
    if create:
        if not track_created and not nofollow and mode is None:
            return path.open("a+", encoding="utf-8"), False
        return _open_append_with_created(path, nofollow=nofollow, mode=mode)
    flags = os.O_RDONLY | (os.O_NOFOLLOW if nofollow else 0)
    fd = os.open(path, flags)
    try:
        return os.fdopen(fd, "r", encoding="utf-8"), False
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def locked_ledger(
    path: Path,
    *,
    timeout: float | None = None,
    nofollow: bool = False,
    mode: int | None = None,
    create: bool = True,
    _created_out: list[bool] | None = None,
) -> Iterator[TextIO]:
    """``path`` opened under its exclusive lock — the file the name names NOW.

    The GDPR erasure (``gtm_core.erasure``, PRD-081 GE-R3) rewrites a chained ledger by replacing it
    under this same lock. A writer that opened the old file before the replace and then waited on its
    lock would append to a file nobody reads any more, a lost row; so once the lock is held the
    handle is compared with the name, and a stale one is closed (dropping its lock) and reopened.
    Both the lock wait and the stale-name loop share one deadline, and ``close()`` releases the
    ``flock`` so no buffered byte can ever flush after the unlock.

    When ``create=False``, the file is opened read-only without ``O_CREAT`` and a missing file
    raises ``FileNotFoundError`` instead of creating it.
    """
    wait = _validate_wait(timeout)
    deadline = time.monotonic() + wait
    while True:
        fh, created = _open_for_lock(
            path,
            nofollow=nofollow,
            mode=mode,
            create=create,
            track_created=_created_out is not None,
        )
        try:
            _acquire_flock(fh, path, wait, deadline)
            held, named = os.fstat(fh.fileno()), os.stat(path)
            if (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino):
                if _created_out is not None:
                    _created_out.append(created)
                break
        except FileNotFoundError:
            if not create:
                fh.close()
                raise
        except BaseException:
            fh.close()
            raise
        fh.close()
        if time.monotonic() >= deadline:
            raise _timeout_error(path, wait)
    try:
        yield fh
    finally:
        # Close first so closing the last fd releases flock atomically after any flush.
        fh.close()


def write_all(fh: TextIO, text: str, *, fsync: bool, label: str | None = None) -> None:
    """Encode ``text`` as UTF-8 and write every byte via ``os.write``, optionally fsyncing once."""
    data = text.encode("utf-8")
    fh.flush()
    fd = fh.fileno()
    written = 0
    total = len(data)
    while written < total:
        n = os.write(fd, data if written == 0 else data[written:])
        if n <= 0:
            raise OSError("short write: os.write returned 0 bytes")
        written += n
    if fsync:
        try:
            os.fsync(fd)
        except OSError as exc:
            # Never retry a failed fsync: Linux can mark dirty pages clean on the error path.
            raw_name = getattr(fh, "name", None)
            name = label or (
                Path(raw_name).name if isinstance(raw_name, str | os.PathLike) else "<ledger>"
            )
            msg = (
                f"{name}: the row was written and is visible, but the disk did not confirm it "
                f"(fsync failed: {exc.strerror or exc}). Do not append it again; check the disk."
            )
            args = (exc.errno, msg) if exc.errno is not None else (msg,)
            raise AppendNotDurable(*args) from exc


def _fragment_length(fd: int, size: int) -> int:
    """Bytes after the last newline (or carriage return) in ``fd``, read via ``os.pread``."""
    block = 65536
    pos = size
    while pos > 0:
        start = max(0, pos - block)
        chunk = os.pread(fd, pos - start, start)
        idx = max(chunk.rfind(b"\n"), chunk.rfind(b"\r"))
        if idx != -1:
            return size - (start + idx + 1)
        pos = start
    return size


def append_line(
    path: Path,
    text: str,
    *,
    fsync: bool,
    check: Callable[[Path], bool] | None = None,
    timeout: float | None = None,
) -> bool:
    """Append complete newline-terminated record(s) under ``path``'s lock using ``terminate``.

    Refuses hash-chained ledgers (use ``gtm_core.ledgers.Ledgers``) and partial lines before
    acquiring the lock. Returns ``False`` when ``check(path)`` is truthy under the lock.
    """
    target = Path(path)
    if target.name.casefold() in CHAINED_LEDGERS:
        raise ValueError(
            f"{target.name} is a hash-chained ledger; write it through gtm_core.ledgers.Ledgers."
        )
    if not text or not text.endswith("\n"):
        raise ValueError("append_line requires one or more complete newline-terminated records")
    wait = _validate_wait(timeout)
    target.parent.mkdir(parents=True, exist_ok=True)
    with locked_ledger(target, timeout=wait) as fh:
        if check is not None and check(target):
            return False
        fd = fh.fileno()
        size = os.fstat(fd).st_size
        glue = ""
        if size > 0 and os.pread(fd, 1, size - 1) not in (b"\n", b"\r"):
            frag_len = _fragment_length(fd, size)
            _logger.error(
                "%s ended mid-line (%d bytes after the last newline; an earlier write was cut off). "
                "The new row starts on its own line; the fragment is kept.",
                target.name,
                frag_len,
            )
            glue = "\n"
        write_all(fh, glue + text, fsync=fsync, label=target.name)
    return True
