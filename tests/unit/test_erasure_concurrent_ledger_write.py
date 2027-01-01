"""T4g (PRD-081 GE-R3): an erasure racing a writer leaves a whole, verifiable chain and loses no row.

The erasure replaces ``history.jsonl`` under the appender's own lock. The dangerous writer is the one
that opened the OLD file before the replace and is waiting on its lock: unless it notices the name
now names another file, its row lands in a file nobody reads. The test forces exactly that order.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gtm_core import keyed_hash
from gtm_core.erasure import Subject, erase_files
from gtm_core.ledger_verify import verify_chain
from gtm_core.ledgers import Ledgers

EMAIL = "dana.renner@forgeworks.example"


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)


def test_t4g_an_append_during_the_erasure_survives_and_the_chain_verifies(tmp_path, monkeypatch):
    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    for n in range(5):
        led.append_history({"event": "note", "n": n})
    led.append_history({"event": "enrolled", "email": EMAIL, "subject": "Intro"})
    led.append_history({"event": "note", "n": 99})
    history = root / "acme" / "history.jsonl"

    real_replace = os.replace
    late: list[threading.Thread] = []

    def replace_while_a_writer_waits(src, dst):
        if Path(dst).name == "history.jsonl" and not late:
            writer = threading.Thread(target=led.append_history, args=({"event": "late"},))
            writer.start()
            late.append(writer)
            time.sleep(0.3)  # the writer has opened the old file and is waiting on its lock
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace_while_a_writer_waits)
    log = tmp_path / "data" / "erasure" / "local" / "erasure-log.jsonl"
    erase_files(
        root,
        Subject(email=EMAIL),
        workspace_id="local",
        erasure_log=log,
        erasure_id="er-0000000000000002",
        today="2026-11-15",
    )
    assert late, "the race was not staged"
    late[0].join(timeout=10)

    rows = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]
    assert [r["event"] for r in rows][-1] == "late", "the appended row is present"
    assert all(r.get("email") != EMAIL for r in rows)
    result = verify_chain(history, erasure_log=log)
    assert result.ok, result.breaks
    assert not [p for p in history.parent.iterdir() if p.name.startswith(".") and "tmp" in p.name]


def test_t4g_many_concurrent_appends_all_land(tmp_path):
    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    for n in range(20):
        led.append_history(
            {"event": "enrolled", "email": EMAIL if n % 5 == 0 else f"p{n}@x.example"}
        )
    history = root / "acme" / "history.jsonl"
    stop = threading.Event()
    written: list[int] = []

    def writer():
        n = 0
        while not stop.is_set() and n < 200:
            led.append_history({"event": "tick", "n": n})
            written.append(n)
            n += 1

    thread = threading.Thread(target=writer)
    thread.start()
    log = tmp_path / "data" / "erasure" / "local" / "erasure-log.jsonl"
    erase_files(
        root,
        Subject(email=EMAIL),
        workspace_id="local",
        erasure_log=log,
        erasure_id="er-0000000000000003",
    )
    stop.set()
    thread.join(timeout=10)
    rows = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]
    assert sorted(r["n"] for r in rows if r.get("event") == "tick") == written
    assert verify_chain(history, erasure_log=log).ok
