"""Unit tests for ``gtm_core.ledger_lock`` (PRD-091 LW-R8: LW-T8a..LW-T8e)."""

from __future__ import annotations

import builtins
import errno
import fcntl
import io
import logging
import multiprocessing
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gtm_core import ledger_lock
from gtm_core.ledger_lock import (
    AppendLockTimeout,
    append_line,
)
from gtm_core.ledgers import Ledgers


def _hold_baseline_lock(path_str: str, ready_q: multiprocessing.Queue, release_evt) -> None:
    """Baseline lock protocol from ledger_lock.py:30-33 on 8c2a5f36."""
    with Path(path_str).open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        ready_q.put("locked")
        release_evt.wait(timeout=10)


def _try_nonblocking_flock(path_str: str, out_q: multiprocessing.Queue) -> None:
    with Path(path_str).open("a+", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            out_q.put("acquired")
        except BlockingIOError:
            out_q.put("blocked")


def _read_after_lock(
    path_str: str, go_evt, ready_q: multiprocessing.Queue, out_q: multiprocessing.Queue
) -> None:
    go_evt.wait(timeout=10)
    with Path(path_str).open("a+", encoding="utf-8") as fh:
        ready_q.put("locking")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        out_q.put(Path(path_str).read_bytes())


def test_a_held_data_file_lock_times_out_and_writes_nothing(tmp_path, monkeypatch):
    """LW-T8a (PRD-091): held lock or continuously replaced file raises AppendLockTimeout."""
    monkeypatch.setattr(ledger_lock, "LOCK_WAIT_SECONDS", 0.5)
    p = tmp_path / "gate.jsonl"
    p.write_bytes(b"seed\n")

    ctx = multiprocessing.get_context("fork")
    ready_q = ctx.Queue()
    release_evt = ctx.Event()
    proc = ctx.Process(target=_hold_baseline_lock, args=(str(p), ready_q, release_evt))
    proc.start()
    try:
        assert ready_q.get(timeout=5) == "locked"
        t0 = time.monotonic()
        with pytest.raises(AppendLockTimeout, match="nothing was written"):
            append_line(p, '{"k": 1}\n', fsync=False)
        assert time.monotonic() - t0 < 1.5
        assert p.read_bytes() == b"seed\n"
    finally:
        release_evt.set()
        proc.join(timeout=5)

    assert append_line(p, '{"k": 1}\n', fsync=False) is True
    assert p.read_bytes() == b'seed\n{"k": 1}\n'

    # Case 2: p2 is replaced before every stat check; stale-name loop must still hit the deadline.
    monkeypatch.setattr(ledger_lock, "LOCK_WAIT_SECONDS", 0.15)
    p2 = tmp_path / "moving.jsonl"
    p2.write_bytes(b"seed\n")
    real_stat = os.stat
    seq = 0

    def slow_stat(path, *args, **kwargs):
        nonlocal seq
        if Path(path) == p2:
            seq += 1
            tmp = tmp_path / f"moving.{seq}.tmp"
            tmp.write_bytes(b'{"k": 1}\n')
            os.replace(tmp, p2)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", slow_stat)
    t0 = time.monotonic()
    with pytest.raises(AppendLockTimeout, match="nothing was written"):
        append_line(p2, '{"k": 2}\n', fsync=False)
    assert time.monotonic() - t0 < 1.5


def test_no_byte_of_a_failed_write_reaches_the_file_after_the_unlock(tmp_path, monkeypatch):
    """LW-T8b (PRD-091): neither append_line nor locked_ledger emits bytes after the lock releases."""
    # Case (1): append_line with os.write raising ENOSPC once leaves file unchanged.
    p = tmp_path / "out.jsonl"
    p.write_bytes(b"seed\n")
    target_inode = (p.stat().st_dev, p.stat().st_ino)
    real_write = os.write

    def enospc_write(fd: int, data: bytes) -> int:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) == target_inode:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", enospc_write)
    with pytest.raises(OSError):
        append_line(p, '{"k": 1}\n', fsync=False)
    assert p.read_bytes() == b"seed\n"
    monkeypatch.undo()
    assert p.read_bytes() == b"seed\n"

    # Case (2a): locked_ledger with buffered fh.write + FailingFileIO never leaks bytes after unlock.
    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "seed"})
    history = root / "acme" / "history.jsonl"

    ctx = multiprocessing.get_context("fork")
    for via in ("locked_ledger", "append_history"):
        go_evt = ctx.Event()
        ready_q = ctx.Queue()
        out_q = ctx.Queue()
        child = ctx.Process(target=_read_after_lock, args=(str(history), go_evt, ready_q, out_q))
        child.start()

        try:
            calls = 0

            class FailingFileIO(io.FileIO):
                def write(self, b):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        go_evt.set()
                        assert ready_q.get(timeout=5) == "locking"
                        time.sleep(0.02)
                        raise OSError(errno.ENOSPC, "No space left on device")
                    if calls == 2:
                        # Gives a child process room to acquire a prematurely released lock before flush.
                        time.sleep(0.05)
                    return super().write(b)

            real_path_open = Path.open
            real_os_write = os.write
            history_inode = (history.stat().st_dev, history.stat().st_ino)

            def patched_open(self: Path, mode: str = "r", *args, **kwargs):
                if self == history and mode == "a+":
                    raw = FailingFileIO(self, "a+")
                    buf = io.BufferedRandom(raw)
                    return io.TextIOWrapper(buf, encoding=kwargs.get("encoding", "utf-8"))
                return real_path_open(self, mode, *args, **kwargs)

            def fail_os_write(fd: int, data: bytes) -> int:
                st = os.fstat(fd)
                if (st.st_dev, st.st_ino) == history_inode:
                    go_evt.set()
                    assert ready_q.get(timeout=5) == "locking"
                    time.sleep(0.02)
                    raise OSError(errno.ENOSPC, "No space left on device")
                return real_os_write(fd, data)

            monkeypatch.setattr(Path, "open", patched_open)
            if via == "append_history":
                monkeypatch.setattr(os, "write", fail_os_write)

            before = history.read_bytes()
            with pytest.raises(OSError):
                if via == "locked_ledger":
                    with ledger_lock.locked_ledger(history) as fh:
                        fh.write('{"event": "failed"}\n')
                        fh.flush()
                else:
                    led.append_history({"event": "failed"})

            observed_by_child = out_q.get(timeout=5)
            if via == "append_history":
                assert observed_by_child == before and history.read_bytes() == before
            else:
                assert observed_by_child == history.read_bytes()
        finally:
            monkeypatch.undo()
            go_evt.set()
            child.join(timeout=5)


@pytest.mark.parametrize(
    ("initial", "expects_glue"),
    [
        (b'{"a": 1}\n{"b', True),
        (b"a@x.example,dnc-o", True),
        (b'{"a": 1}\r', False),
        (b'{"a": 1}\n', False),
        (b"", False),
    ],
)
def test_glue_and_row_reach_the_file_in_one_os_write(tmp_path, monkeypatch, initial, expects_glue):
    """LW-T8c (PRD-091): glue newline and row land in one os.write and one open."""
    p = tmp_path / "data.jsonl"
    p.write_bytes(initial)
    row = '{"k": 1}\n'
    row_bytes = row.encode("utf-8")

    real_write = os.write
    real_os_open = os.open
    real_path_open = Path.open
    real_builtin_open = builtins.open

    write_calls: list[bytes] = []
    open_calls: list[str] = []
    target_resolved = p.resolve()

    def spy_write(fd: int, data: bytes) -> int:
        st = os.fstat(fd)
        pst = p.stat()
        if (st.st_dev, st.st_ino) == (pst.st_dev, pst.st_ino):
            write_calls.append(bytes(data))
        return real_write(fd, data)

    def spy_os_open(path, *args, **kwargs):
        if Path(path).resolve() == target_resolved:
            open_calls.append("os.open")
        return real_os_open(path, *args, **kwargs)

    def spy_path_open(self: Path, *args, **kwargs):
        if self.resolve() == target_resolved:
            open_calls.append("Path.open")
        return real_path_open(self, *args, **kwargs)

    def spy_builtin_open(file, *args, **kwargs):
        try:
            if Path(file).resolve() == target_resolved:
                open_calls.append("open")
        except TypeError:
            pass
        return real_builtin_open(file, *args, **kwargs)

    monkeypatch.setattr(os, "write", spy_write)
    monkeypatch.setattr(os, "open", spy_os_open)
    monkeypatch.setattr(Path, "open", spy_path_open)
    monkeypatch.setattr(builtins, "open", spy_builtin_open)

    assert append_line(p, row, fsync=False) is True
    expected_write = (b"\n" + row_bytes) if expects_glue else row_bytes
    assert write_calls == [expected_write]
    assert len(open_calls) == 1

    new_bytes = p.read_bytes()
    assert new_bytes.startswith(initial)
    assert len(new_bytes) == len(initial) + len(row_bytes) + (1 if expects_glue else 0)


def test_a_fragment_is_logged_once_with_its_length_and_never_its_content(tmp_path, caplog):
    """LW-T8d (PRD-091): fragment logs one ERROR naming file and byte length, never PII content."""
    frag = b'{"email": "pat@fixture.example", "st'
    p = tmp_path / "outcomes.jsonl"
    p.write_bytes(b'{"a": 1}\n' + frag)

    with caplog.at_level(logging.ERROR, logger="gtm_core.ledger_lock"):
        assert append_line(p, '{"a": 2}\n', fsync=False) is True

    errors = [
        r for r in caplog.records if r.name == "gtm_core.ledger_lock" and r.levelno == logging.ERROR
    ]
    assert len(errors) == 1
    msg = errors[0].getMessage()
    assert p.name in msg
    assert str(len(frag)) in msg
    assert "pat@fixture.example" not in msg
    assert "pat@fixture.example" not in repr(errors[0].args)

    for suffix in (b"", b'{"a": 1}\n', b'{"a": 1}\r'):
        caplog.clear()
        clean = tmp_path / "clean.jsonl"
        clean.write_bytes(suffix)
        with caplog.at_level(logging.ERROR, logger="gtm_core.ledger_lock"):
            append_line(clean, '{"a": 2}\n', fsync=False)
        assert not [
            r
            for r in caplog.records
            if r.name == "gtm_core.ledger_lock" and r.levelno == logging.ERROR
        ]


def test_append_line_refuses_chained_ledgers_and_partial_rows_and_checks_under_the_lock(tmp_path):
    """LW-T8e (PRD-091): chained names and non-newline text raise ValueError; check runs locked."""
    for name in (
        "costs.jsonl",
        "denials.jsonl",
        "dispatch-intents.jsonl",
        "history.jsonl",
        "History.jsonl",
    ):
        target = tmp_path / name
        with pytest.raises(ValueError):
            append_line(target, '{"a": 1}\n', fsync=False)
        assert not target.exists()

    p = tmp_path / "notes.jsonl"
    p.write_bytes(b"seed\n")
    for bad in ("{}", ""):
        with pytest.raises(ValueError):
            append_line(p, bad, fsync=False)
        assert p.read_bytes() == b"seed\n"

    ctx = multiprocessing.get_context("fork")
    probe_results: list[str] = []

    def check_under_lock(path: Path) -> bool:
        out_q = ctx.Queue()
        proc = ctx.Process(target=_try_nonblocking_flock, args=(str(path), out_q))
        proc.start()
        probe_results.append(out_q.get(timeout=5))
        proc.join(timeout=5)
        return True

    assert append_line(p, '{"a": 1}\n', fsync=False, check=check_under_lock) is False
    assert probe_results == ["blocked"]
    assert p.read_bytes() == b"seed\n"


@pytest.mark.parametrize("bad_timeout", [float("nan"), -1.0, float("inf"), float("-inf")])
def test_non_finite_or_negative_timeout_raises_value_error(tmp_path, bad_timeout):
    """NaN, infinite, or negative timeout fails immediately with ValueError instead of spinning."""
    target = tmp_path / "timed.jsonl"
    with pytest.raises(ValueError):
        with ledger_lock.locked_ledger(target, timeout=bad_timeout):
            pass
    assert not target.exists()

    with pytest.raises(ValueError):
        append_line(target, '{"a": 1}\n', fsync=False, timeout=bad_timeout)
    assert not target.exists()

    seed = tmp_path / "seed.jsonl"
    seed.write_bytes(b"seed\n")
    with seed.open("r", encoding="utf-8") as fh:
        with pytest.raises(ValueError):
            ledger_lock._acquire_flock(fh, seed, bad_timeout, time.monotonic() + bad_timeout)


def test_open_append_handle_recovers_from_concurrent_create_unlink_recreate(tmp_path, monkeypatch):
    """open_append_handle recovers cleanly across FileExistsError -> FileNotFoundError -> FileExistsError."""
    target = tmp_path / "raced.jsonl"
    real_os_open = os.open
    step = 0

    def racing_open(path, flags, mode=0o777, *args, **kwargs):
        nonlocal step
        if Path(path) == target:
            step += 1
            if step == 1:
                assert flags & os.O_EXCL
                raise FileExistsError(errno.EEXIST, "created concurrently")
            if step == 2:
                assert not (flags & os.O_CREAT)
                raise FileNotFoundError(errno.ENOENT, "unlinked concurrently")
            if step == 3:
                assert flags & os.O_EXCL
                target.write_bytes(b"winner\n")
                raise FileExistsError(errno.EEXIST, "recreated concurrently")
        return real_os_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", racing_open)
    with ledger_lock.open_append_handle(target, mode=0o600) as fh:
        assert step == 4
        fh.write("appended\n")
    assert target.read_bytes() == b"winner\nappended\n"


def test_append_not_durable_retains_ledger_filename_for_fdopen_handles(tmp_path, monkeypatch):
    """AppendNotDurable names the ledger file (never <ledger>) when opened via os.fdopen."""
    from gtm_core import append_only

    real_fsync = os.fsync

    def fail_fsync(fd: int) -> None:
        if os.fstat(fd).st_size > 0:
            raise OSError(errno.EIO, "I/O error")
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fail_fsync)

    for fname, kw in (
        ("nofollow-ledger.jsonl", {"nofollow": True}),
        ("mode-ledger.jsonl", {"create_mode": 0o600}),
    ):
        target = tmp_path / fname
        with pytest.raises(ledger_lock.AppendNotDurable) as exc_info:
            append_only.append(target, '{"a": 1}\n', torn="terminate", fsync=True, **kw)
        msg = str(exc_info.value)
        assert f"{fname}:" in msg, msg
        assert (exc_info.value.strerror or "").startswith(f"{fname}:"), msg
        assert "<ledger>" not in msg

    direct = tmp_path / "direct-label.jsonl"
    with ledger_lock.open_append_handle(direct, mode=0o600) as fh:
        with pytest.raises(ledger_lock.AppendNotDurable) as exc_info:
            ledger_lock.write_all(fh, '{"a": 1}\n', fsync=True, label=direct.name)
    assert "direct-label.jsonl:" in str(exc_info.value)
    assert (exc_info.value.strerror or "").startswith("direct-label.jsonl:")
    assert "<ledger>" not in str(exc_info.value)
