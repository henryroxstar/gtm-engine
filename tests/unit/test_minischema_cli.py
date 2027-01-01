"""``python -m gtm_core.minischema`` — the code check events-tracker runs on model-written JSON (§R5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gtm_core import minischema

REFS = Path(__file__).resolve().parents[2] / "plugin/skills/events-tracker/references"


def _write(tmp_path: Path, name: str, data) -> str:
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return str(path)


def test_valid_attendees_exit_0(tmp_path):
    data = {"attendees": [{"name": "Jane Doe", "title": "CTO", "company": "Example Corp"}]}
    assert (
        minischema.main([str(REFS / "attendee_schema.json"), _write(tmp_path, "a.json", data)]) == 0
    )


@pytest.mark.parametrize(
    "data",
    [
        [{"name": "Jane Doe"}],  # a bare array, not the {"attendees": [...]} object asked for
        {"attendees": [{"title": "CTO"}]},  # no name
        {"attendees": [{"name": "Jane Doe", "email": "jane@example.com"}]},  # a field not asked for
        {"attendees": [{"name": ""}]},
    ],
)
def test_off_shape_attendees_exit_1(tmp_path, data, capsys):
    assert (
        minischema.main([str(REFS / "attendee_schema.json"), _write(tmp_path, "a.json", data)]) == 1
    )
    assert capsys.readouterr().err


def test_valid_events_exit_0(tmp_path):
    data = {"events": [{"name": "Example Meetup", "url": "https://example.com/e/1"}]}
    assert minischema.main([str(REFS / "event_schema.json"), _write(tmp_path, "e.json", data)]) == 0


def test_not_json_exits_2(tmp_path):
    reply = "Here are the attendees: Jane Doe"
    assert (
        minischema.main([str(REFS / "attendee_schema.json"), _write(tmp_path, "a.json", reply)])
        == 2
    )
