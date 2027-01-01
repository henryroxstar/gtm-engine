"""Gate 1 cron push: Approve / Reject buttons that name their run (spike D-7).

The cron pipeline runs in its own process, so its buttons cannot carry the cockpit's boot epoch.
Each button instead names ``profile`` and ``run_id``; the cockpit proves freshness against the run
manifest. A run id or profile that does not fit the closed shape, or would overflow Telegram's
64-byte ``callback_data`` cap, sends the old button-less message rather than a broken button.

Network-free: httpx is monkeypatched.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("httpx", reason="httpx not installed")

from agent import gate1_buttons, gate_notify  # noqa: E402


def _push(monkeypatch, profile: str, run_id: str) -> dict:
    captured: dict = {}

    class _Resp:
        status_code = 200

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None, **kw):
            captured["data"] = data or {}
            return _Resp()

    fake = types.ModuleType("httpx")
    fake.AsyncClient = _Client
    monkeypatch.setitem(sys.modules, "httpx", fake)
    monkeypatch.setattr("agent.profiles.load_gate1_chat_id", lambda *a, **kw: 12345, raising=False)
    cfg = types.SimpleNamespace(telegram_bot_token="tok", per_run_cap_usd=10.0)
    asyncio.run(gate_notify.push_gate1(cfg, Path("/nonexistent"), profile, run_id))
    return captured["data"]


def test_cron_push_carries_approve_and_reject_naming_the_run(monkeypatch):
    data = _push(monkeypatch, "example", "r-20261106-journey")
    markup = json.loads(data["reply_markup"])
    row = markup["inline_keyboard"][0]
    assert [b["callback_data"] for b in row] == [
        "g1:ok:example:r-20261106-journey",
        "g1:no:example:r-20261106-journey",
    ]
    assert [b["text"] for b in row] == ["✅ Approve", "❌ Reject"]
    assert all(len(b["callback_data"].encode()) <= 64 for b in row)


def test_cron_push_text_points_edits_at_the_cockpit(monkeypatch):
    text = _push(monkeypatch, "example", "r-20261106-journey")["text"]
    assert "Tap Approve or Reject below. To edit the plan, use the cockpit." in text
    assert "Use the Telegram cockpit to Approve, Edit, or Reject." not in text


@pytest.mark.parametrize(
    "profile,run_id",
    [
        ("example", "r-100"),  # not the daily run-id shape
        ("example", "r-20261106-../../x"),  # traversal-shaped
        ("Bad Profile", "r-20261106-journey"),
        ("p" * 40, "r-20261106-journey-backfill-12"),  # would overflow 64 bytes
    ],
)
def test_unbuttonable_runs_fall_back_to_the_plain_message(monkeypatch, profile, run_id):
    data = _push(monkeypatch, profile, run_id)
    assert "reply_markup" not in data
    assert "Use the Telegram cockpit to Approve, Edit, or Reject." in data["text"]


def test_callback_builder_round_trips():
    for op in ("ok", "no"):
        cb = gate1_buttons.gate1_callback(op, "sample", "r-20261107-pipeline-2")
        assert gate1_buttons.parse_gate1_callback(cb) == (op, "sample", "r-20261107-pipeline-2")
    assert gate1_buttons.gate1_callback("maybe", "example", "r-20261106-journey") is None
    assert gate1_buttons.parse_gate1_callback("g1:ok:example:../etc") is None
    assert gate1_buttons.parse_gate1_callback("gate:plan:approve") is None
