"""Unit tests for ``gtm_core.append_only`` (PRD-091 LW-R1: LW-T1a..LW-T1k)."""

from __future__ import annotations

import asyncio
import builtins
import errno
import fcntl
import hashlib
import json
import multiprocessing
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gtm_core import dispatch_intents as di
from gtm_core import erasure_ledgers
from gtm_core.append_only import (
    CHAINED_LEDGERS,
    FSYNC_REQUIRED,
    GENESIS_HASH,
    LOCK_NAME,
    Appender,
    AppendLockTimeout,
    AppendNotDurable,
    TornTailRefused,
    append,
    append_chained,
    held,
    lock_for,
)
from gtm_core.ledgers import Ledgers


def _hold_sidecar_lock(lock_path_str: str, ready_q, release_evt) -> None:
    """Baseline suppression lock protocol (suppression.py:942-947 on 8c2a5f36)."""
    with Path(lock_path_str).open("a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        ready_q.put("locked")
        release_evt.wait(timeout=3.0)


def _hold_path_open_lock(path_str: str, ready_q, release_evt) -> None:
    """Baseline enrolments lock protocol (enrolments.py:85-87 on 8c2a5f36)."""
    with Path(path_str).open("a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        ready_q.put("locked")
        release_evt.wait(timeout=3.0)


def _hold_os_open_nofollow_lock(path_str: str, ready_q, release_evt) -> None:
    """Baseline signal_obs lock protocol (observations.py:202-208 on 8c2a5f36)."""
    fd = os.open(path_str, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        ready_q.put("locked")
        release_evt.wait(timeout=3.0)
    finally:
        os.close(fd)


def _try_nonblocking_flock(lock_path_str: str, out_q) -> None:
    with Path(lock_path_str).open("a", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            out_q.put("acquired")
        except BlockingIOError:
            out_q.put("blocked")


@pytest.mark.parametrize(
    ("kind", "policy", "initial", "payload", "expected"),
    [
        (
            "append",
            "terminate",
            b'{"a": 1}\n{"b',
            '{"c": 3}\n',
            b'{"a": 1}\n{"b\n{"c": 3}\n',
        ),
        (
            "append",
            "terminate",
            b"a@x.example,dnc-o",
            "b@x.example,dnc-optout\n",
            b"a@x.example,dnc-o\nb@x.example,dnc-optout\n",
        ),
        (
            "append",
            "terminate",
            b'{"a": 1}\r',
            '{"c": 3}\n',
            b'{"a": 1}\r{"c": 3}\n',
        ),
        ("append", "refuse", b'{"a": 1}\n{"b', '{"c": 3}\n', TornTailRefused),
        ("append", "cut", b'{"a": 1}\n{"b', '{"c": 3}\n', ValueError),
    ],
)
def test_each_torn_policy_does_what_it_says(tmp_path, kind, policy, initial, payload, expected):
    """LW-T1a (PRD-091): terminate glues \\n only if not \\n/\\r; refuse raises; cut refused publicly."""
    del kind
    p = tmp_path / "events.jsonl"
    p.write_bytes(initial)

    if isinstance(expected, type) and issubclass(expected, BaseException):
        with pytest.raises(expected) as exc_info:
            append(p, payload, torn=policy, fsync=False)
        if expected is TornTailRefused:
            msg = str(exc_info.value)
            assert p.name in msg
            assert "ends mid-line (an earlier write was cut off), so nothing was added" in msg
        assert p.read_bytes() == initial
    else:
        append(p, payload, torn=policy, fsync=False)
        assert p.read_bytes() == expected


def test_each_torn_policy_chained_and_erasure_log(tmp_path):
    """LW-T1a (PRD-091): append_chained cuts fragments / keeps whole rows; _append_log terminates."""
    # append_chained with a torn fragment cuts the fragment, then chains from the last intact line.
    p_frag = tmp_path / "history.jsonl"
    p_frag.write_bytes(b'{"a": 1}\n{"b')
    rec = {"event": "c", "ts": "2026-08-20T10:00:00Z"}
    append_chained(p_frag, rec)
    prev_frag_sha = hashlib.sha256(b'{"a": 1}').hexdigest()
    expected_line = json.dumps({**rec, "prev_sha256": prev_frag_sha}, ensure_ascii=False)
    assert p_frag.read_bytes() == b'{"a": 1}\n' + (expected_line + "\n").encode("utf-8")

    # append_chained with a whole row lacking newline keeps it with \n and chains from its hash.
    p_whole = tmp_path / "costs.jsonl"
    whole_row = '{"a": 1}\n{"b": 2}'
    p_whole.write_bytes(whole_row.encode("utf-8"))
    rec2 = {"tool": "firecrawl", "cost_usd": 0.2, "ts": "2026-08-20T10:01:00Z"}
    append_chained(p_whole, rec2)
    prev_sha = hashlib.sha256(b'{"b": 2}').hexdigest()
    expected_line2 = json.dumps({**rec2, "prev_sha256": prev_sha}, ensure_ascii=False)
    assert p_whole.read_bytes() == (whole_row + "\n" + expected_line2 + "\n").encode("utf-8")

    # erasure_ledgers._append_log on a torn erasure-log keeps the fragment on its own line.
    log = tmp_path / "erasure-log.jsonl"
    log.write_bytes(b'{"line": 1}\n{"line')
    new_rec = {"erasure_id": "er-1", "line": 2}
    erasure_ledgers._append_log(log, [new_rec])
    expected_log = b'{"line": 1}\n{"line\n' + (json.dumps(new_rec, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    assert log.read_bytes() == expected_log


@pytest.mark.parametrize("bad_data", ["{}", "", '{"a": 1}\n{"b": 2}'])
def test_data_that_is_not_whole_records_is_refused_before_a_byte(tmp_path, bad_data):
    """LW-T1b (PRD-091): empty or non-newline-terminated data raises ValueError before writing."""
    p = tmp_path / "notes.jsonl"
    p.write_bytes(b"seed\n")

    with pytest.raises(ValueError):
        append(p, bad_data, torn="terminate", fsync=False)
    assert p.read_bytes() == b"seed\n"

    with held(p) as w:
        with pytest.raises(ValueError):
            w.append(bad_data, torn="terminate", fsync=False)
    assert p.read_bytes() == b"seed\n"

    missing = tmp_path / "missing.jsonl"
    with pytest.raises(ValueError):
        append(missing, bad_data, torn="terminate", fsync=False)
    assert not missing.exists()


def test_an_appender_writes_only_while_its_lock_is_held(tmp_path):
    """LW-T1c (PRD-091): Appender cannot be constructed outside held() or used after exit."""
    with pytest.raises((TypeError, RuntimeError, ValueError)):
        Appender()  # type: ignore[call-arg]
    with pytest.raises((TypeError, RuntimeError, ValueError)):
        Appender(_token=object())  # type: ignore[arg-type]

    p = tmp_path / "notes.jsonl"
    p.write_bytes(b"seed\n")
    with held(p) as writer:
        pass

    with pytest.raises((RuntimeError, ValueError)):
        writer.append('{"a": 1}\n', torn="terminate", fsync=False)
    with pytest.raises((RuntimeError, ValueError)):
        writer.tail_rows()
    assert p.read_bytes() == b"seed\n"


def test_fsync_follows_the_write_and_precedes_the_unlock(tmp_path, monkeypatch):
    """LW-T1d (PRD-091): write -> fsync(file) -> fsync(dir if new) -> unlock; FSYNC_REQUIRED forced."""
    ctx = multiprocessing.get_context("fork")
    p = tmp_path / "new.jsonl"
    outcomes = tmp_path / "outcomes.jsonl"
    current_target = p
    real_write = os.write
    real_fsync = os.fsync
    events: list[str] = []
    dir_st = os.stat(tmp_path)
    lock_held_at_fsync: list[str] = []

    def spy_write(fd: int, data: bytes) -> int:
        if current_target.exists():
            pst = current_target.stat()
            fst = os.fstat(fd)
            if (fst.st_dev, fst.st_ino) == (pst.st_dev, pst.st_ino):
                events.append("write:file")
        return real_write(fd, data)

    def spy_fsync(fd: int) -> None:
        st = os.fstat(fd)
        if current_target.exists():
            pst = current_target.stat()
            if (st.st_dev, st.st_ino) == (pst.st_dev, pst.st_ino):
                events.append("fsync:file")
                out_q = ctx.Queue()
                probe = ctx.Process(
                    target=_try_nonblocking_flock, args=(str(current_target), out_q)
                )
                probe.start()
                lock_held_at_fsync.append(out_q.get(timeout=5))
                probe.join(timeout=5)
        if (st.st_dev, st.st_ino) == (dir_st.st_dev, dir_st.st_ino):
            events.append("fsync:dir")
        real_fsync(fd)

    monkeypatch.setattr(os, "write", spy_write)
    monkeypatch.setattr(os, "fsync", spy_fsync)

    append(p, '{"a": 1}\n', torn="terminate", fsync=True)
    assert events == ["write:file", "fsync:file", "fsync:dir"]
    assert lock_held_at_fsync == ["blocked"]

    out_q = ctx.Queue()
    probe = ctx.Process(target=_try_nonblocking_flock, args=(str(p), out_q))
    probe.start()
    assert out_q.get(timeout=5) == "acquired"
    probe.join(timeout=5)

    # Append to an existing file must NOT fsync the parent directory.
    events.clear()
    lock_held_at_fsync.clear()
    append(p, '{"a": 2}\n', torn="terminate", fsync=True)
    assert events == ["write:file", "fsync:file"]
    assert lock_held_at_fsync == ["blocked"]

    # outcomes.jsonl with fsync=False runs no fsync.
    events.clear()
    current_target = outcomes
    append(outcomes, '{"ok": true}\n', torn="terminate", fsync=False)
    assert events == ["write:file"]


@pytest.mark.parametrize("name", sorted(FSYNC_REQUIRED))
def test_fsync_required_names_always_fsync_even_when_fsync_false(tmp_path, monkeypatch, name):
    """LW-T1d (PRD-091): every name in FSYNC_REQUIRED reaches os.fsync even with fsync=False."""
    target = tmp_path / name
    real_fsync = os.fsync
    synced_inodes: list[tuple[int, int]] = []

    def spy_fsync(fd: int) -> None:
        st = os.fstat(fd)
        synced_inodes.append((st.st_dev, st.st_ino))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy_fsync)

    if name in CHAINED_LEDGERS:
        append_chained(target, {"event": "x", "ts": "2026-08-20T10:00:00Z"})
    else:
        payload = (
            "pat@fixture.example,dnc-optout,2026-08-20\n" if name.endswith(".csv") else '{"a": 1}\n'
        )
        append(target, payload, torn="terminate", fsync=False)

    st = target.stat()
    dir_st = tmp_path.stat()
    assert (st.st_dev, st.st_ino) in synced_inodes
    assert (dir_st.st_dev, dir_st.st_ino) in synced_inodes

    # Second append to an existing file does NOT fsync the parent directory.
    synced_inodes.clear()
    if name in CHAINED_LEDGERS:
        append_chained(target, {"event": "y", "ts": "2026-08-20T10:01:00Z"})
    else:
        payload = (
            "lee@fixture.example,dnc-optout,2026-08-20\n" if name.endswith(".csv") else '{"a": 2}\n'
        )
        append(target, payload, torn="terminate", fsync=False)
    assert (st.st_dev, st.st_ino) in synced_inodes
    assert (dir_st.st_dev, dir_st.st_ino) not in synced_inodes


def test_claim_chained_fsyncs_parent_dir_only_on_creation(tmp_path, monkeypatch):
    """LW-T1d / KR4 (PRD-091): claim_chained fsyncs parent dir when creating dispatch-intents.jsonl."""
    from gtm_core.append_only import claim_chained

    target = tmp_path / "dispatch-intents.jsonl"
    real_fsync = os.fsync
    synced_inodes: list[tuple[int, int]] = []

    def spy_fsync(fd: int) -> None:
        st = os.fstat(fd)
        synced_inodes.append((st.st_dev, st.st_ino))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy_fsync)

    refusal, rec = claim_chained(
        target, lambda _rows: None, {"batch_id": "b1", "ts": "2026-08-20T10:00:00Z"}
    )
    assert refusal is None and rec is not None
    st = target.stat()
    dir_st = tmp_path.stat()
    assert (st.st_dev, st.st_ino) in synced_inodes
    assert (dir_st.st_dev, dir_st.st_ino) in synced_inodes

    synced_inodes.clear()
    refusal2, rec2 = claim_chained(
        target, lambda _rows: None, {"batch_id": "b2", "ts": "2026-08-20T10:01:00Z"}
    )
    assert refusal2 is None and rec2 is not None
    assert (st.st_dev, st.st_ino) in synced_inodes
    assert (dir_st.st_dev, dir_st.st_ino) not in synced_inodes


def test_a_writer_waiting_on_the_lock_reopens_after_a_replace(tmp_path, monkeypatch):
    """LW-T1e (PRD-091): a blocked writer reopens when the holder replaces the file."""
    p = tmp_path / "ledger.jsonl"
    p.write_bytes(b'{"n": 0}\n')
    old_ino = p.stat().st_ino
    old_fd = os.open(p, os.O_RDONLY)

    a_locked = threading.Event()
    b_waiting = threading.Event()
    release_a = threading.Event()

    real_flock = fcntl.flock

    def hook_flock(fd: int, op: int) -> None:
        try:
            return real_flock(fd, op)
        except BlockingIOError:
            b_waiting.set()
            raise

    monkeypatch.setattr(fcntl, "flock", hook_flock)

    def thread_a() -> None:
        with held(p):
            a_locked.set()
            assert b_waiting.wait(timeout=5)
            tmp = tmp_path / "ledger.tmp"
            tmp.write_bytes(b'{"n": 1}\n')
            os.replace(tmp, p)
        release_a.set()

    def thread_b() -> None:
        assert a_locked.wait(timeout=5)
        append(p, '{"n": 2}\n', torn="terminate", fsync=False, timeout=5.0)

    ta = threading.Thread(target=thread_a)
    tb = threading.Thread(target=thread_b)
    ta.start()
    tb.start()
    ta.join(timeout=5)
    tb.join(timeout=5)
    assert release_a.is_set()

    try:
        os.lseek(old_fd, 0, os.SEEK_SET)
        old_bytes = os.read(old_fd, 4096)
    finally:
        os.close(old_fd)

    assert p.stat().st_ino != old_ino
    assert p.read_bytes() == b'{"n": 1}\n{"n": 2}\n'
    assert old_bytes == b'{"n": 0}\n'


@pytest.mark.parametrize(
    ("protocol", "filename", "row"),
    [
        ("sidecar", "suppression.csv", "pat@fixture.example,dnc-optout,2026-08-20\n"),
        ("path_open", "enrolments.jsonl", '{"email": "pat@fixture.example"}\n'),
        ("os_open_nofollow", "obs-2026-08.jsonl", '{"obs": 1}\n'),
    ],
)
def test_new_code_takes_the_lock_the_parent_commits_writers_took(tmp_path, protocol, filename, row):
    """LW-T1f (PRD-091): new append_only excludes and times out against all 3 baseline protocols."""
    target = tmp_path / filename
    target.write_bytes(b"seed\n")
    lock_target = tmp_path / LOCK_NAME if protocol == "sidecar" else target

    fn_map = {
        "sidecar": _hold_sidecar_lock,
        "path_open": _hold_path_open_lock,
        "os_open_nofollow": _hold_os_open_nofollow_lock,
    }

    ctx = multiprocessing.get_context("fork")
    ready_q = ctx.Queue()
    release_evt = ctx.Event()
    proc = ctx.Process(target=fn_map[protocol], args=(str(lock_target), ready_q, release_evt))
    proc.start()
    try:
        assert ready_q.get(timeout=5) == "locked"
        t0 = time.monotonic()
        with pytest.raises(AppendLockTimeout, match="nothing was written"):
            append(target, row, torn="terminate", fsync=False, timeout=0.5)
        assert time.monotonic() - t0 < 1.5
        assert target.read_bytes() == b"seed\n"
    finally:
        release_evt.set()
        proc.join(timeout=5)

    append(target, row, torn="terminate", fsync=False, timeout=1.0)
    assert target.read_bytes() == b"seed\n" + row.encode("utf-8")


def test_a_sidecar_lock_never_creates_the_file_it_guards(tmp_path, monkeypatch):
    """LW-T1g (PRD-091): sidecar lock opens only the sidecar and never creates the target path."""
    target = tmp_path / "dnc-emails.json"
    sidecar = tmp_path / LOCK_NAME
    opened: list[Path] = []

    real_open = builtins.open
    real_path_open = Path.open
    real_os_open = os.open

    def spy_open(file, *args, **kwargs):
        try:
            opened.append(Path(file))
        except TypeError:
            pass
        return real_open(file, *args, **kwargs)

    def spy_path_open(self: Path, *args, **kwargs):
        opened.append(self)
        return real_path_open(self, *args, **kwargs)

    def spy_os_open(path, *args, **kwargs):
        opened.append(Path(path))
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "open", spy_path_open)
    monkeypatch.setattr(os, "open", spy_os_open)

    with held(target, sidecar=sidecar):
        pass

    assert not target.exists()
    assert sidecar.exists()
    assert target not in opened


@pytest.mark.parametrize(
    ("initial", "expects_glue"),
    [
        (b"", False),
        (b'{"a": 1}\n', False),
        (b'{"a": 1}\n{"b', True),
        (b"a@x.example,dnc-o", True),
        (b'{"a": 1}', True),
    ],
)
def test_no_public_append_removes_a_byte(tmp_path, monkeypatch, initial, expects_glue):
    """LW-T1i (PRD-091): public append never drops bytes; glue+data land in one os.write and one open."""
    p = tmp_path / "public.jsonl"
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

    append(p, row, torn="terminate", fsync=False)
    expected_write = (b"\n" + row_bytes) if expects_glue else row_bytes
    assert write_calls == [expected_write]
    assert len(open_calls) == 1

    new_bytes = p.read_bytes()
    assert new_bytes.startswith(initial)
    assert len(new_bytes) == len(initial) + len(row_bytes) + (1 if expects_glue else 0)


def test_an_fsync_error_is_raised_once_and_never_retried(tmp_path, monkeypatch):
    """LW-T1j (PRD-091): failed fsync raises AppendNotDurable once, releases lock, blocks repeat claim."""
    p = tmp_path / "erasure-log.jsonl"
    p.write_bytes(b"")
    target_inode = (p.stat().st_dev, p.stat().st_ino)
    calls = 0

    def fail_fsync(fd: int) -> None:
        nonlocal calls
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) == target_inode:
            calls += 1
            raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(os, "fsync", fail_fsync)
    with pytest.raises(AppendNotDurable, match="Do not append it again") as exc_info:
        append(p, '{"a": 1}\n', torn="terminate", fsync=False)
    assert isinstance(exc_info.value, OSError)
    assert exc_info.value.errno == errno.EIO
    assert calls == 1

    monkeypatch.undo()
    with held(p, timeout=0.5):
        pass

    # claim_chained via FileIntentStore: failed fsync raises once, leaves intent, blocks repeat.
    led = Ledgers(SimpleNamespace(content_root=tmp_path), "acme")
    store = di.FileIntentStore(led)
    calls = 0
    real_fsync = os.fsync

    def fail_all_fsync(fd: int) -> None:
        nonlocal calls
        calls += 1
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(os, "fsync", fail_all_fsync)
    with pytest.raises(AppendNotDurable, match="Do not append it again"):
        asyncio.run(store.claim("seq-1", ["pat@fixture.example"], tool="import"))
    assert calls == 1
    assert len(led.read_dispatch_rows()) == 1

    monkeypatch.setattr(os, "fsync", real_fsync)
    second = asyncio.run(store.claim("seq-1", ["pat@fixture.example"], tool="import"))
    assert not second.ok and second.code == "outcome_unknown"


def test_a_chained_ledger_is_written_only_through_the_chain(tmp_path):
    """LW-T1k (PRD-091): append/held/Appender refuse chained ledgers and mismatched sidecar for suppression."""
    for name in ("costs.jsonl", "denials.jsonl", "dispatch-intents.jsonl", "history.jsonl"):
        target = tmp_path / name
        with pytest.raises(ValueError):
            append(target, '{"a": 1}\n', torn="terminate", fsync=True)
        assert not target.exists()

        with pytest.raises(ValueError):
            with held(target) as writer:
                writer.append('{"a": 1}\n', torn="terminate", fsync=True)
        assert not target.exists()

        wrote = append_chained(target, {"event": "ok", "ts": "2026-08-20T10:00:00Z"})
        assert wrote["prev_sha256"] == GENESIS_HASH

    supp = tmp_path / "suppression.csv"
    assert lock_for(supp) == tmp_path / LOCK_NAME
    with pytest.raises(ValueError):
        with held(supp, sidecar=tmp_path / "other.lock"):
            pass


def test_nofollow_create_mode_create_false_and_sibling_locks(tmp_path, monkeypatch):
    """Extra LW-R1 contracts: nofollow, create_mode before first byte, create=False, SIBLING_LOCKS, tail_rows."""
    # nofollow=True refuses symlink without following or writing target.
    real_target = tmp_path / "real.jsonl"
    real_target.write_bytes(b"seed\n")
    link = tmp_path / "link.jsonl"
    link.symlink_to(real_target)
    with pytest.raises(OSError):
        append(link, '{"a": 1}\n', torn="refuse", fsync=False, nofollow=True)
    assert real_target.read_bytes() == b"seed\n"

    # create_mode=0o600 sets 0o600 BEFORE the first os.write.
    secret = tmp_path / "secret.jsonl"
    modes_at_write: list[int] = []
    real_write = os.write

    def spy_write(fd: int, data: bytes) -> int:
        if secret.exists():
            st = os.fstat(fd)
            pst = secret.stat()
            if (st.st_dev, st.st_ino) == (pst.st_dev, pst.st_ino):
                modes_at_write.append(st.st_mode & 0o777)
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", spy_write)
    append(secret, '{"a": 1}\n', torn="terminate", fsync=False, create_mode=0o600)
    monkeypatch.undo()
    assert modes_at_write == [0o600]
    assert (secret.stat().st_mode & 0o777) == 0o600

    # create=False never creates a missing file and succeeds on a read-only (0o444) file.
    missing = tmp_path / "absent.jsonl"
    with pytest.raises(FileNotFoundError):
        with held(missing, create=False, nofollow=True):
            pass
    assert not missing.exists()

    ro = tmp_path / "readonly.jsonl"
    ro.write_bytes(b'{"a": 1}\n')
    os.chmod(ro, 0o444)
    try:
        with held(ro, create=False, nofollow=True) as w:
            assert w.tail_rows() == [{"a": 1}]
            with pytest.raises((ValueError, PermissionError)):
                w.append('{"a": 2}\n', torn="terminate", fsync=False)
    finally:
        os.chmod(ro, 0o644)

    # SIBLING_LOCKS: sources.jsonl resolves to index.jsonl and supports append(..., to=sources).
    sources = tmp_path / "sources.jsonl"
    index = tmp_path / "index.jsonl"
    assert lock_for(sources) == index
    other = tmp_path / "other.jsonl"
    with held(index) as w:
        w.append('{"idx": 1}\n', torn="terminate", fsync=False)
        w.append('{"src": 1}\n', torn="terminate", fsync=False, to=sources)
        with pytest.raises(ValueError):
            w.append('{"x": 1}\n', torn="terminate", fsync=False, to=other)
    assert index.read_bytes() == b'{"idx": 1}\n'
    assert sources.read_bytes() == b'{"src": 1}\n'
    assert not other.exists()


def test_append_fragment_logs_one_error_without_pii_on_append_only_logger(tmp_path, caplog):
    """append(..., torn='terminate') logs one ERROR on gtm_core.append_only with name + length, zero PII."""
    import logging

    frag = b'{"email": "pat@fixture.example", "st'
    p = tmp_path / "outcomes.jsonl"
    p.write_bytes(b'{"a": 1}\n' + frag)

    with caplog.at_level(logging.ERROR, logger="gtm_core.append_only"):
        append(p, '{"a": 2}\n', torn="terminate", fsync=False)

    errors = [
        r for r in caplog.records if r.name == "gtm_core.append_only" and r.levelno == logging.ERROR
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
        with caplog.at_level(logging.ERROR, logger="gtm_core.append_only"):
            append(clean, '{"a": 2}\n', torn="terminate", fsync=False)
        assert not [
            r
            for r in caplog.records
            if r.name == "gtm_core.append_only" and r.levelno == logging.ERROR
        ]


def test_case_folded_ledger_sets_and_validation_edge_cases(tmp_path, monkeypatch):
    """Case-folded names, bare \\r refusal under torn='refuse', fsync=None TypeError, held refusal, and TOCTOU."""
    import stat

    # Case-folded lock_for, CHAINED_LEDGERS refusal, and FSYNC_REQUIRED enforcement.
    assert lock_for(tmp_path / "Suppression.csv") == tmp_path / LOCK_NAME
    assert lock_for(tmp_path / "Sources.jsonl") == tmp_path / "index.jsonl"

    mixed_hist = tmp_path / "History.jsonl"
    with pytest.raises(ValueError):
        append(mixed_hist, '{"a": 1}\n', torn="terminate", fsync=True)
    with pytest.raises(ValueError):
        with held(mixed_hist):
            pass
    assert not mixed_hist.exists()

    real_fsync = os.fsync
    synced_files: list[tuple[int, int]] = []
    synced_dirs: list[tuple[int, int]] = []

    def spy_fsync(fd: int) -> None:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            synced_dirs.append((st.st_dev, st.st_ino))
        else:
            synced_files.append((st.st_dev, st.st_ino))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy_fsync)
    dir_key = (tmp_path.stat().st_dev, tmp_path.stat().st_ino)
    for fname, line in (
        ("Suppression.csv", "pat@fixture.example,dnc-optout,2026-08-20\n"),
        ("Erasure-Log.jsonl", '{"erasure_id": "er-1"}\n'),
    ):
        synced_files.clear()
        synced_dirs.clear()
        target = tmp_path / fname
        append(target, line, torn="terminate", fsync=False)
        st = target.stat()
        assert (st.st_dev, st.st_ino) in synced_files
        assert dir_key in synced_dirs
    monkeypatch.undo()

    # torn="refuse" rejects bare b"\r" (only b"\n" is a valid line terminator).
    obs = tmp_path / "obs.jsonl"
    obs.write_bytes(b'{"a": 1}\r')
    with pytest.raises(TornTailRefused):
        append(obs, '{"b": 2}\n', torn="refuse", fsync=False)
    assert obs.read_bytes() == b'{"a": 1}\r'

    # fsync=None (or non-bool) raises TypeError without creating target.
    no_fsync = tmp_path / "bad_fsync.jsonl"
    with pytest.raises(TypeError):
        append(no_fsync, '{"a": 1}\n', torn="terminate", fsync=None)  # type: ignore[arg-type]
    assert not no_fsync.exists()
    with held(no_fsync) as w:
        with pytest.raises(TypeError):
            w.append('{"a": 1}\n', torn="terminate", fsync=None)  # type: ignore[arg-type]

    # held(tmp / "history.jsonl") refuses upfront without creating a 0-byte file.
    hist = tmp_path / "history.jsonl"
    with pytest.raises(ValueError):
        with held(hist):
            pass
    assert not hist.exists()

    # Pre-lock created TOCTOU: file exists before held(), unlinked before lock acquisition -> still fsyncs dir.
    from gtm_core import append_only

    log = tmp_path / "erasure-log.jsonl"
    log.write_bytes(b"")
    real_locked = append_only.locked_ledger
    unlinked = False

    def unlink_before_lock(path: Path, **kw):
        nonlocal unlinked
        if not unlinked and Path(path) == log and log.exists():
            unlinked = True
            log.unlink()
        return real_locked(path, **kw)

    synced_dirs.clear()
    monkeypatch.setattr(append_only, "locked_ledger", unlink_before_lock)
    monkeypatch.setattr(os, "fsync", spy_fsync)
    append(log, '{"erasure_id": "er-2"}\n', torn="terminate", fsync=True)
    assert unlinked is True
    assert dir_key in synced_dirs
