"""Per-profile advisory file lock for the shared ``content/`` volume.

Two processes write the same profile's state tree: the cron ``hermes-brain`` (one-shot
pipeline runs) and the long-running ``hermes-cockpit`` (Telegram-driven runs). The
in-process ``asyncio.Lock`` in :class:`agent.session.SessionStore` only serialises within a
single process, so a cron radar run and a Telegram plan touching the same profile's run
manifest / plan files can interleave. This module adds a cross-process advisory lock
(``flock`` on ``content/<profile>/.lock``) so stage transitions for one profile are
serialised across both containers.

POSIX ``fcntl.flock`` is used (Linux VPS + macOS dev both support it). The lock is advisory:
it only blocks other holders of *this* lock, which is exactly the runner/cockpit cohort.
"""

from __future__ import annotations

import contextlib
import errno
import os
from collections.abc import Iterator
from pathlib import Path


def _same_file(fd: int, path: Path) -> bool:
    """True when ``path`` still names the file open on ``fd`` (it was not unlinked or replaced)."""
    try:
        on_disk = os.stat(path)
    except FileNotFoundError:
        return False
    held = os.fstat(fd)
    return (held.st_dev, held.st_ino) == (on_disk.st_dev, on_disk.st_ino)


class LockBusy(RuntimeError):
    """Raised by :func:`profile_lock` in non-blocking mode when the lock is already held."""

    def __init__(self, profile: str) -> None:
        super().__init__(f"profile '{profile}' is locked by another process")
        self.profile = profile


class ProfileGone(LockBusy):
    """Raised by :func:`profile_lock` when the company was deleted while the caller waited.

    A :class:`LockBusy`, so every caller that already handles a busy company (a 409, a skipped
    probe, a reconcile reporting ``busy``) handles this one the same way instead of failing with
    an unexpected error; a retry then finds the company gone through its usual checks."""

    def __init__(self, profile: str) -> None:
        RuntimeError.__init__(self, f"profile '{profile}' was deleted while waiting for its lock")
        self.profile = profile


@contextlib.contextmanager
def profile_lock(content_root: Path, profile: str, *, blocking: bool = True) -> Iterator[Path]:
    """Hold an exclusive advisory lock on ``content/<profile>/.lock`` for the block's duration.

    Args:
        content_root: the ``content/`` root (``Config.content_root`` or ``PathConfig.content_root``).
        profile: the tenant whose state is being mutated.
        blocking: if ``True`` (default), wait for the lock; if ``False``, raise
            :class:`LockBusy` immediately when another process holds it.

    Yields the lock file path. Always releases the lock and closes the handle on exit, even
    if the body raises.

    The lock is held only on the file that is at ``.lock`` *now*. Company delete unlinks
    ``.lock`` and removes the folder while it still holds the lock
    (:func:`gtm_core.profile_delete.finish`); a caller that was waiting on the old file would
    otherwise come out holding a lock on a file no longer on disk, while the next caller creates
    and locks a fresh one: two holders of one company's lock. So after ``flock`` succeeds the open
    file is compared with the path. On a mismatch the lock is dropped; if the company's folder is
    gone it raises :class:`ProfileGone`, otherwise it takes the lock again on the live file.
    """
    import fcntl  # POSIX-only; imported lazily so the module imports on any platform.

    base = content_root / profile
    lock_path = base / ".lock"
    flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)

    while True:
        base.mkdir(parents=True, exist_ok=True)
        fh = lock_path.open("w")
        try:
            fcntl.flock(fh.fileno(), flags)
        except OSError as exc:
            fh.close()
            if not blocking and exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise LockBusy(profile) from None
            raise
        if _same_file(fh.fileno(), lock_path):
            break
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()
        if not base.is_dir():
            # The company was deleted while this caller waited: its folder went with the
            # ``.lock``. Re-creating it would leave an empty ``.lock``-only folder for a company
            # that no longer exists, so refuse; the caller sees the company is gone.
            raise ProfileGone(profile)

    try:
        yield lock_path
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()
