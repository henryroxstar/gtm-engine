"""The freeze marker (PRD-104 OP-R3): strict reading, write-once creation, and the fail-closed question
"is this profile's weekly pipeline frozen?" that the host command line asks before it writes anything."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from gtm_core.append_only import GENESIS_HASH, _line_sha256, append_chained
from gtm_core.freeze_marker import (
    JOURNEY,
    MARKER_NAME,
    WEEKLY,
    Anchor,
    FreezeMarker,
    FreezeMarkerError,
    WeeklyFrozen,
    anchor_of,
    guard_weekly,
    marker_path,
    read_marker,
    refusal_text,
    weekly_frozen_by,
    write_marker,
)

PROFILE = "eastvale"
HEAD = "b" * 64


def _marker(**over) -> FreezeMarker:
    fields = {
        "workspace_id": "6f1c2e84-3b7a-4d19-9a52-0c8e1f7d4b36",
        "frozen_at": "2026-11-30T09:00:00Z",
        "manifest_sha256": "a" * 64,
        "sources": (WEEKLY,),
        "anchors": {"history.jsonl": Anchor(5, HEAD)},
    }
    fields.update(over)
    return FreezeMarker(**fields)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / PROFILE).mkdir()
    return tmp_path


def _good() -> dict:
    return json.loads(_marker().to_json())


# -- write and read ---------------------------------------------------------------------------------


def test_a_marker_round_trips_and_is_world_readable(root: Path) -> None:
    path = write_marker(root, PROFILE, _marker())
    assert path == root / PROFILE / MARKER_NAME
    assert read_marker(path) == _marker()
    assert os.stat(path).st_mode & 0o777 == 0o644
    assert path.read_text().endswith("\n")


def test_a_marker_is_written_once(root: Path) -> None:
    path = write_marker(root, PROFILE, _marker())
    first = path.read_bytes()
    with pytest.raises(FreezeMarkerError, match="already exists"):
        write_marker(root, PROFILE, _marker(frozen_at="2027-01-01T00:00:00Z"))
    assert path.read_bytes() == first


def test_a_link_at_the_marker_name_is_not_followed(root: Path, tmp_path_factory) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "victim"
    (root / PROFILE / MARKER_NAME).symlink_to(elsewhere)
    with pytest.raises(FreezeMarkerError):
        write_marker(root, PROFILE, _marker())
    assert not elsewhere.exists()  # nothing was created through the link


def test_marker_path_takes_only_a_bare_profile_name(root: Path) -> None:
    assert marker_path(root, PROFILE) == root / PROFILE / MARKER_NAME
    for bad in ("../x", "a/b", "", ".."):
        with pytest.raises(ValueError):
            marker_path(root, bad)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(schema=2),
        lambda d: d.pop("schema"),
        lambda d: d.update(sources="weekly"),
        lambda d: d.update(sources=["weekly", 3]),
        lambda d: d.update(anchors=[]),
        lambda d: d.update(anchors={"history.jsonl": 5}),
        lambda d: d.update(anchors={"history.jsonl": {"line_count": -1, "head_sha256": HEAD}}),
        lambda d: d.update(anchors={"history.jsonl": {"line_count": True, "head_sha256": HEAD}}),
        lambda d: d.update(anchors={"history.jsonl": {"line_count": 1.5, "head_sha256": HEAD}}),
        lambda d: d.update(anchors={"history.jsonl": {"line_count": 1, "head_sha256": ""}}),
        lambda d: d.update(anchors={"history.jsonl": {"line_count": 1}}),
        lambda d: d.update(workspace_id=""),
        lambda d: d.update(frozen_at=None),
        lambda d: d.pop("manifest_sha256"),
    ],
)
def test_a_marker_with_the_wrong_shape_is_refused(root: Path, mutate) -> None:
    body = _good()
    mutate(body)
    path = root / PROFILE / MARKER_NAME
    path.write_text(json.dumps(body))
    with pytest.raises(FreezeMarkerError):
        read_marker(path)


@pytest.mark.parametrize("raw", [b"", b"not json", b"[]", b"null", b"\xff\xfe"])
def test_a_marker_that_is_not_json_is_refused(root: Path, raw: bytes) -> None:
    path = root / PROFILE / MARKER_NAME
    path.write_bytes(raw)
    with pytest.raises(FreezeMarkerError):
        read_marker(path)


def test_the_good_payload_used_by_the_shape_tests_is_accepted(root: Path) -> None:
    """The positive twin of the parametrised refusals above."""
    path = root / PROFILE / MARKER_NAME
    path.write_text(json.dumps(_good()))
    assert read_marker(path).anchors["history.jsonl"] == Anchor(5, HEAD)


# -- is the weekly pipeline frozen? -----------------------------------------------------------------


def test_an_absent_marker_freezes_nothing(root: Path) -> None:
    assert weekly_frozen_by(root, PROFILE) is None
    guard_weekly(root, PROFILE)  # does not raise
    assert weekly_frozen_by(root / "no-such-dir", PROFILE) is None


def test_a_weekly_marker_freezes_weekly_and_names_itself(root: Path) -> None:
    path = write_marker(root, PROFILE, _marker())
    assert weekly_frozen_by(root, PROFILE) == path
    with pytest.raises(WeeklyFrozen) as exc:
        guard_weekly(root, PROFILE)
    text = str(exc.value)
    assert str(path) in text
    assert "moved to the backend" in text
    assert "--source journey" in text and "not affected" in text
    assert text == refusal_text(PROFILE, path)


def test_a_marker_that_does_not_list_weekly_freezes_nothing(root: Path) -> None:
    """The carve-out for journey is the caller's own literal; the marker only ever names ``weekly``, and
    one that names something else does not freeze the weekly sources."""
    write_marker(root, PROFILE, _marker(sources=(JOURNEY,)))
    assert weekly_frozen_by(root, PROFILE) is None
    guard_weekly(root, PROFILE)


@pytest.mark.parametrize("raw", [b"", b"garbage", b'{"schema": 1}'])
def test_a_marker_that_exists_but_cannot_be_read_freezes_weekly(root: Path, raw: bytes) -> None:
    path = root / PROFILE / MARKER_NAME
    path.write_bytes(raw)
    assert weekly_frozen_by(root, PROFILE) == path  # absence is permissive, damage is not
    with pytest.raises(WeeklyFrozen):
        guard_weekly(root, PROFILE)


def test_a_dangling_link_at_the_marker_name_freezes_weekly(root: Path) -> None:
    path = root / PROFILE / MARKER_NAME
    path.symlink_to(root / "gone")
    assert weekly_frozen_by(root, PROFILE) == path


def test_a_directory_at_the_marker_name_freezes_weekly(root: Path) -> None:
    path = root / PROFILE / MARKER_NAME
    path.mkdir()
    assert weekly_frozen_by(root, PROFILE) == path


def test_another_profiles_marker_does_not_freeze_this_one(root: Path) -> None:
    (root / "other").mkdir()
    write_marker(root, "other", _marker())
    assert weekly_frozen_by(root, PROFILE) is None
    assert weekly_frozen_by(root, "other") is not None


# -- anchors ----------------------------------------------------------------------------------------


def test_a_missing_or_empty_ledger_anchors_at_genesis(tmp_path: Path) -> None:
    assert anchor_of(tmp_path / "history.jsonl") == Anchor(0, GENESIS_HASH)
    empty = tmp_path / "empty.jsonl"
    empty.write_bytes(b"")
    assert anchor_of(empty) == Anchor(0, GENESIS_HASH)
    blank = tmp_path / "blank.jsonl"
    blank.write_bytes(b"\n\n")
    assert anchor_of(blank) == Anchor(0, GENESIS_HASH)


def test_an_anchor_counts_rows_and_hashes_the_last_one(tmp_path: Path) -> None:
    ledger = tmp_path / "history.jsonl"
    for i in range(3):
        append_chained(ledger, {"event": "stage", "n": i})
    last = ledger.read_text().rstrip("\n").split("\n")[-1]
    assert anchor_of(ledger) == Anchor(3, _line_sha256(last))
    before = anchor_of(ledger)
    append_chained(ledger, {"event": "stage", "n": 3})
    assert anchor_of(ledger) != before and anchor_of(ledger).line_count == 4


def test_an_anchor_ignores_a_trailing_blank_line(tmp_path: Path) -> None:
    ledger = tmp_path / "costs.jsonl"
    append_chained(ledger, {"call": "x", "cost_usd": 0.1})
    clean = anchor_of(ledger)
    with open(ledger, "a", encoding="utf-8") as fh:
        fh.write("\n")
    assert anchor_of(ledger) == clean
