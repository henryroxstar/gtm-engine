"""Tests for the per-profile cross-process advisory lock (agent.locks).

The lock serialises a profile's state mutations across the cron ``hermes-brain`` and the Telegram
``hermes-cockpit`` (which share the ``content/`` volume). Here we assert: the lock is created under
the profile tree; a second NON-blocking acquire while held raises ``LockBusy``; and after release a
fresh acquire succeeds. Uses two separate open file descriptions (the contextmanager opens fresh
each call), which is exactly the cross-process scenario flock guards.
"""

from __future__ import annotations

import pytest

pytest.importorskip("agent.locks", reason="agent.locks not built yet")

from agent.locks import LockBusy, profile_lock  # noqa: E402

PROFILE = "example"


def test_lock_created_under_profile_tree(tmp_path):
    with profile_lock(tmp_path, PROFILE) as lock_path:
        assert lock_path == tmp_path / PROFILE / ".lock"
        assert lock_path.is_file()


def test_second_nonblocking_acquire_while_held_raises(tmp_path):
    with profile_lock(tmp_path, PROFILE):
        with pytest.raises(LockBusy):
            with profile_lock(tmp_path, PROFILE, blocking=False):
                pass  # pragma: no cover — should not enter


def test_lock_released_after_block(tmp_path):
    with profile_lock(tmp_path, PROFILE):
        pass
    # Released → a fresh non-blocking acquire now succeeds.
    with profile_lock(tmp_path, PROFILE, blocking=False) as lock_path:
        assert lock_path.is_file()


def test_distinct_profiles_do_not_contend(tmp_path):
    # Holding example's lock must not block example2's (separate lock files).
    with profile_lock(tmp_path, "example"):
        with profile_lock(tmp_path, "example2", blocking=False) as other:
            assert other == tmp_path / "example2" / ".lock"


def test_a_waiter_does_not_hold_a_lock_file_unlinked_under_it(tmp_path):
    """Company delete unlinks ``.lock`` as it finishes. A caller already waiting on the old file
    must not come out holding a lock on a file no longer on disk while a new caller locks a fresh
    one: that is two holders of one company's lock. The waiter re-takes the lock on the live file."""
    import threading
    import time

    lock_file = tmp_path / PROFILE / ".lock"
    held_by_waiter = threading.Event()
    release_waiter = threading.Event()
    seen: dict[str, object] = {}

    def waiter() -> None:
        with profile_lock(tmp_path, PROFILE) as path:
            seen["exists"] = path.exists()
            held_by_waiter.set()
            release_waiter.wait(5)

    with profile_lock(tmp_path, PROFILE):
        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.3)  # the waiter has opened the old file and is blocked on it
        lock_file.unlink()  # what profile_delete.finish does
    assert held_by_waiter.wait(5)
    try:
        assert seen["exists"] is True
        with pytest.raises(LockBusy):
            with profile_lock(tmp_path, PROFILE, blocking=False):
                pass
    finally:
        release_waiter.set()
        t.join(5)


def test_a_waiter_does_not_recreate_a_deleted_company_folder(tmp_path):
    """When the delete removed the folder along with ``.lock``, the waiter must not bring back an
    empty ``.lock``-only folder for a company that no longer exists: it raises ``ProfileGone``."""
    import threading
    import time

    from gtm_core.locks import ProfileGone

    folder = tmp_path / PROFILE
    outcome: dict[str, BaseException | None] = {}

    def waiter() -> None:
        try:
            with profile_lock(tmp_path, PROFILE):
                outcome["err"] = None
        except BaseException as exc:  # noqa: BLE001 — the test records what came out
            outcome["err"] = exc

    with profile_lock(tmp_path, PROFILE):
        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.3)
        (folder / ".lock").unlink()  # what profile_delete.finish does, in its order
        folder.rmdir()
    t.join(5)
    assert isinstance(outcome["err"], ProfileGone)
    assert not folder.exists()


def test_profile_gone_is_handled_wherever_a_busy_lock_is(tmp_path):
    """Callers that refuse a busy company (409, skipped probe, reconcile ``busy``) catch
    ``LockBusy``; a deleted company must take the same path, not escape as a 500."""
    from gtm_core.locks import ProfileGone

    err = ProfileGone(PROFILE)
    assert isinstance(err, LockBusy)
    assert "deleted" in str(err) and "locked by another" not in str(err)
