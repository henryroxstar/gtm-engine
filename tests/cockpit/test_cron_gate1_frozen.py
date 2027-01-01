"""PRD-104 OP-R3 / OP-T4: a cron Gate 1 press for a moved profile's weekly run is refused in the cockpit.

Once ``content/<profile>/MOVED_TO_BACKEND`` names the ``weekly`` source, the weekly plan gate is decided
in the app. A press on an old ``g1:`` button must answer in plain words, write no ``gate_decided`` row,
rebind no chat and start no stream. The journey pipeline's buttons (still on the host) keep working,
and a profile that has not moved behaves exactly as before.
"""

from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("telegram", reason="python-telegram-bot not installed")

from fakes import callback_update, make_cfg, recording_stream  # noqa: E402

from cockpit import bot as botmod  # noqa: E402
from cockpit import copy  # noqa: E402
from gtm_core.freeze_marker import (  # noqa: E402
    JOURNEY,
    MARKER_NAME,
    WEEKLY,
    Anchor,
    FreezeMarker,
    write_marker,
)

CHAT_ID = 555
PROFILE = "example"
WEEKLY_RUN = "r-20261106-news"
JOURNEY_RUN = "r-20261106-journey"
PACK_RUN = "r-20261106-0700-headless-content-weekly-radar"


def _marker(*sources: str) -> FreezeMarker:
    return FreezeMarker(
        workspace_id="6f1c2e84-3b7a-4d19-9a52-0c8e1f7d4b36",
        frozen_at="2026-11-30T09:00:00Z",
        manifest_sha256="b" * 64,
        sources=sources or (WEEKLY,),
        anchors={"history.jsonl": Anchor(0, "GENESIS"), "costs.jsonl": Anchor(0, "GENESIS")},
    )


def _freeze(tmp_path, profile=PROFILE, *sources: str):
    (tmp_path / profile).mkdir(parents=True, exist_ok=True)
    write_marker(tmp_path, profile, _marker(*sources))


def _cockpit(tmp_path):
    return botmod.Cockpit(make_cfg(tmp_path, chat_ids={CHAT_ID}))


def _manifest(tmp_path, *, profile=PROFILE, run):
    runs = tmp_path / profile / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    stages = [
        {"name": "radar", "status": "ok"},
        {"name": "plan", "status": "awaiting_approval", "started": "2026-11-06T07:01:00Z"},
    ]
    (runs / f"{run}.json").write_text(
        json.dumps({"run_id": run, "trigger": "cron", "profile": profile, "stages": stages})
    )


def _decisions(tmp_path, profile=PROFILE) -> list[dict]:
    path = tmp_path / profile / "history.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in rows if r.get("event") == "gate_decided"]


def _press(cockpit, monkeypatch, data):
    calls: list = []
    monkeypatch.setattr(cockpit.store, "run", recording_stream(calls, "Done."))
    update, context, query = callback_update(CHAT_ID, data)
    asyncio.run(cockpit.on_callback(update, context))
    return calls, query


def _replies(query) -> list[str]:
    return [str(r) for r in query.message.replies]


def _profile(tmp_path, name, gate1_chat_id=None):
    path = tmp_path / "profiles" / name
    path.mkdir(parents=True, exist_ok=True)
    body = f"# {name}\n"
    if gate1_chat_id is not None:
        body += f"telegram_gate1_chat_id: {gate1_chat_id}\n"
    (path / "PROFILE.md").write_text(body)


@pytest.mark.parametrize("op", ["ok", "no"])
def test_a_weekly_press_for_a_moved_profile_is_refused_and_writes_nothing(
    tmp_path, monkeypatch, op
):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=WEEKLY_RUN)
    _freeze(tmp_path)
    calls, query = _press(cockpit, monkeypatch, f"g1:{op}:{PROFILE}:{WEEKLY_RUN}")

    assert calls == []  # no stream, so no plan was promoted or discarded
    assert copy.GATE1_CRON_MOVED.format(profile=PROFILE) in _replies(query)
    assert _decisions(tmp_path) == []
    assert not (tmp_path / PROFILE / "history.jsonl").exists()


def test_the_refusal_is_in_plain_words_and_names_the_app() -> None:
    text = copy.GATE1_CRON_MOVED.format(profile=PROFILE)
    assert PROFILE in text and "app" in text and "nothing changed" in text


def test_the_same_press_still_works_before_the_move(tmp_path, monkeypatch):
    """The control: the refusal above comes from the marker, not from anything else in the setup."""
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=WEEKLY_RUN)
    calls, _ = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{WEEKLY_RUN}")

    assert len(calls) == 1
    assert len(_decisions(tmp_path)) == 1


def test_a_journey_press_for_a_moved_profile_still_binds_and_decides(tmp_path, monkeypatch):
    """Journey stays on the host: the freeze must not take its buttons away."""
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=JOURNEY_RUN)
    _freeze(tmp_path)
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{JOURNEY_RUN}")

    assert len(calls) == 1
    assert copy.GATE1_CRON_MOVED.format(profile=PROFILE) not in _replies(query)
    rows = _decisions(tmp_path)
    assert len(rows) == 1 and rows[0]["run_id"] == JOURNEY_RUN


@pytest.mark.parametrize("run", ["r-20261106-journey-backfill", "r-20261106-journey-2"])
def test_a_journey_backfill_or_rerun_press_is_also_exempt(tmp_path, monkeypatch, run):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=run)
    _freeze(tmp_path)
    calls, _ = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{run}")

    assert len(calls) == 1 and len(_decisions(tmp_path)) == 1


@pytest.mark.parametrize(
    "run",
    [PACK_RUN, "r-20261106-news-backfill", "r-20261106-journeyx", "r-20261106-journey-x"],
    ids=["pack-shaped", "weekly-backfill", "journey-lookalike", "journey-suffix"],
)
def test_only_a_journey_id_is_exempt_anything_else_on_a_moved_profile_is_refused(
    tmp_path, monkeypatch, run
):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=run)
    _freeze(tmp_path)
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{run}")

    assert calls == []
    assert copy.GATE1_CRON_MOVED.format(profile=PROFILE) in _replies(query)
    assert _decisions(tmp_path) == []


def test_a_marker_that_does_not_name_weekly_leaves_the_press_alone(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=WEEKLY_RUN)
    _freeze(tmp_path, PROFILE, JOURNEY)
    calls, _ = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{WEEKLY_RUN}")

    assert len(calls) == 1 and len(_decisions(tmp_path)) == 1


def test_an_unreadable_marker_refuses_the_weekly_press(tmp_path, monkeypatch):
    """Fail closed: a marker that cannot be read is treated as a move, never as 'not moved'."""
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=WEEKLY_RUN)
    (tmp_path / PROFILE / MARKER_NAME).write_bytes(b"not json")
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{WEEKLY_RUN}")

    assert calls == []
    assert copy.GATE1_CRON_MOVED.format(profile=PROFILE) in _replies(query)
    assert _decisions(tmp_path) == []


def test_another_profiles_marker_does_not_refuse_this_profiles_press(tmp_path, monkeypatch):
    cockpit = _cockpit(tmp_path)
    _manifest(tmp_path, run=WEEKLY_RUN)
    _freeze(tmp_path, "northgate")
    calls, _ = _press(cockpit, monkeypatch, f"g1:ok:{PROFILE}:{WEEKLY_RUN}")

    assert len(calls) == 1


def test_a_refused_press_for_a_moved_profile_never_rebinds_the_chat(tmp_path, monkeypatch):
    """The refusal comes before the profile switch, even for a profile that alerts this chat."""
    cockpit = _cockpit(tmp_path)  # active profile "example"
    _profile(tmp_path, "northgate", gate1_chat_id=CHAT_ID)
    _manifest(tmp_path, profile="northgate", run=WEEKLY_RUN)
    _freeze(tmp_path, "northgate")
    calls, query = _press(cockpit, monkeypatch, f"g1:ok:northgate:{WEEKLY_RUN}")

    assert calls == []
    assert copy.GATE1_CRON_MOVED.format(profile="northgate") in _replies(query)
    assert copy.GATE1_CRON_SWITCHED.format(profile="northgate") not in _replies(query)
    assert cockpit.store.active_profile(CHAT_ID) == PROFILE
    assert _decisions(tmp_path, "northgate") == []
