"""The cockpit side of the cron Gate 1 buttons (spike D-7).

A ``g1:<op>:<profile>:<run_id>`` press binds that cron run into the same state the conversational
plan gate uses, then runs the existing approve / reject directive with the run named. It is
refused, with nothing written and nothing streamed, when: the chat is not whitelisted; the data is
malformed; the run's manifest is missing; its plan stage is not ``awaiting_approval``; a decision
was already recorded for the run; or the run's profile is not the chat's active profile and does
not name this chat as its ``telegram_gate1_chat_id``. When it does name this chat, a fresh press
switches the chat to that profile first (several profiles can alert one chat).

Every accepted press appends exactly one content-free ``gate_decided`` history row.
"""

from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("telegram", reason="python-telegram-bot not installed")

from fakes import callback_update, make_cfg, recording_stream  # noqa: E402

from cockpit import bot as botmod  # noqa: E402
from cockpit import (
    copy,  # noqa: E402
    guard,  # noqa: E402
)

CHAT_ID = 555
RUN = "r-20261106-journey"
ENDED = "2026-11-06T07:05:00Z"


def _cockpit(tmp_path):
    return botmod.Cockpit(make_cfg(tmp_path, chat_ids={CHAT_ID}))


def _manifest(tmp_path, *, profile="example", run=RUN, status="awaiting_approval"):
    runs = tmp_path / profile / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    stages = [
        {"name": "radar", "status": "ok"},
        {"name": "plan", "status": status, "started": "2026-11-06T07:01:00Z", "ended": ENDED},
    ]
    (runs / f"{run}.json").write_text(
        json.dumps({"run_id": run, "trigger": "cron", "profile": profile, "stages": stages})
    )


def _history(tmp_path, profile="example"):
    path = tmp_path / profile / "history.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _press(cockpit, monkeypatch, data, chat_id=CHAT_ID):
    calls: list = []
    monkeypatch.setattr(cockpit.store, "run", recording_stream(calls, "Done."))
    update, context, query = callback_update(chat_id, data)
    asyncio.run(cockpit.on_callback(update, context))
    return calls, query


def _replies(query):
    return [str(r) for r in query.message.replies]


def test_approve_runs_the_approve_directive_for_that_run(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path)
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:example:{RUN}")

    assert query.answered
    assert query.markup_edits == [None]
    assert len(calls) == 1
    chat_id, prompt = calls[0]
    assert chat_id == CHAT_ID
    assert prompt.startswith("Approved. Promote the pending content plan draft")
    assert f"This decision is for run_id {RUN} (profile example)." in prompt


def test_reject_runs_the_reject_directive_for_that_run(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path)
    calls, _ = _press(cockpit, monkeypatch, f"g1:no:example:{RUN}")

    assert len(calls) == 1
    prompt = calls[0][1]
    assert prompt.startswith("Rejected. Discard the pending content plan draft")
    assert f"This decision is for run_id {RUN} (profile example)." in prompt


@pytest.mark.parametrize("op,decision", [("ok", "approve"), ("no", "reject")])
def test_each_press_appends_one_content_free_gate_decided_row(tmp_path, monkeypatch, op, decision):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path)
    _press(cockpit, monkeypatch, f"g1:{op}:example:{RUN}")

    rows = [r for r in _history(tmp_path) if r.get("event") == "gate_decided"]
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "plan"
    assert row["decision"] == decision
    assert row["via"] == "telegram"
    assert row["run_id"] == RUN
    assert row["presented_at"] == ENDED
    assert row["decided_at"]
    assert set(row) <= {
        "event",
        "kind",
        "decision",
        "via",
        "run_id",
        "presented_at",
        "decided_at",
        "ts",
        "prev_sha256",
    }  # ts and prev_sha256: the ledger's own stamp and hash chain


def test_second_press_is_refused(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path)
    _press(cockpit, monkeypatch, f"g1:ok:example:{RUN}")
    calls, query = _press(cockpit, monkeypatch, f"g1:no:example:{RUN}")

    assert calls == []
    assert copy.GATE1_CRON_NOT_WAITING in _replies(query)
    assert len([r for r in _history(tmp_path) if r.get("event") == "gate_decided"]) == 1


@pytest.mark.parametrize("status", ["ok", "pending", "failed", "skipped"])
def test_run_not_awaiting_approval_is_refused(tmp_path, monkeypatch, status):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, status=status)
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:example:{RUN}")

    assert calls == []
    assert copy.GATE1_CRON_NOT_WAITING in _replies(query)
    assert _history(tmp_path) == []


def test_missing_manifest_is_refused(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:example:{RUN}")

    assert calls == []
    assert copy.GATE1_CRON_NOT_WAITING in _replies(query)
    assert _history(tmp_path) == []


def test_wrong_active_profile_is_refused_without_rebinding(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)  # chat's active profile is "example"
    _manifest(tmp_path, profile="other")
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:other:{RUN}")

    assert calls == []
    assert copy.GATE1_CRON_WRONG_PROFILE.format(profile="other") in _replies(query)
    assert cockpit.store.active_profile(CHAT_ID) == "example"
    assert _history(tmp_path, "other") == []


def _profile(tmp_path, name, gate1_chat_id=None):
    path = tmp_path / "profiles" / name
    path.mkdir(parents=True, exist_ok=True)
    body = f"# {name}\n"
    if gate1_chat_id is not None:
        body += f"telegram_gate1_chat_id: {gate1_chat_id}\n"
    (path / "PROFILE.md").write_text(body)


def test_press_for_a_profile_that_alerts_this_chat_switches_and_decides(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)  # chat's active profile is "example"
    _profile(tmp_path, "other", gate1_chat_id=CHAT_ID)
    _manifest(tmp_path, profile="other")
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:other:{RUN}")

    assert cockpit.store.active_profile(CHAT_ID) == "other"
    assert copy.GATE1_CRON_SWITCHED.format(profile="other") in _replies(query)
    assert len(calls) == 1
    assert f"This decision is for run_id {RUN} (profile other)." in calls[0][1]
    rows = [r for r in _history(tmp_path, "other") if r.get("event") == "gate_decided"]
    assert len(rows) == 1 and rows[0]["run_id"] == RUN


def test_press_for_a_profile_that_alerts_another_chat_is_refused(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _profile(tmp_path, "other", gate1_chat_id=CHAT_ID + 1)
    _manifest(tmp_path, profile="other")
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:other:{RUN}")

    assert calls == []
    assert copy.GATE1_CRON_WRONG_PROFILE.format(profile="other") in _replies(query)
    assert cockpit.store.active_profile(CHAT_ID) == "example"
    assert _history(tmp_path, "other") == []


def test_stale_press_for_another_profile_does_not_switch(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _profile(tmp_path, "other", gate1_chat_id=CHAT_ID)
    _manifest(tmp_path, profile="other", status="ok")
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:other:{RUN}")

    assert calls == []
    assert copy.GATE1_CRON_NOT_WAITING in _replies(query)
    assert cockpit.store.active_profile(CHAT_ID) == "example"
    assert _history(tmp_path, "other") == []


@pytest.mark.parametrize(
    "data",
    [
        "g1:ok:example:../../etc/passwd",
        "g1:ok:example",
        "g1:yes:example:" + RUN,
        "g1:ok:Ex Ample:" + RUN,
    ],
)
def test_malformed_data_is_refused(tmp_path, monkeypatch, data):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path)
    calls, query = _press(cockpit, monkeypatch, data)

    assert calls == []
    assert copy.GATE1_CRON_UNREADABLE in _replies(query)
    assert _history(tmp_path) == []


def test_stranger_press_is_never_answered(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path)
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:example:{RUN}", chat_id=999)

    assert not query.answered
    assert calls == []
    assert _history(tmp_path) == []


def test_cron_buttons_are_outside_the_boot_epoch_rule():
    # Issued by the pipeline process, which cannot know the cockpit's epoch. Freshness is proven
    # against the run manifest and the gate_decided rows instead (tests above).
    assert "g1:" in guard._EXEMPT_PREFIXES
