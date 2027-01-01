"""The freeze marker: a profile's weekly pipeline has moved to the backend (PRD-104 OP-R3).

``content/<profile>/MOVED_TO_BACKEND`` is written once, last, by the operator move tool
(``scripts/migrate_operator_profile.py``). While it exists, the host refuses every weekly-source
write for that profile: ``python -m agent --pipeline`` without ``--source journey``, ``--pack`` and
the prompt modes. ``--pipeline --source journey`` is the one carve-out, a literal ``if`` in the caller,
never a property of the marker: the marker names the sources it freezes (``["weekly"]``) and
journey is not among them.

The marker also records the chain anchor of each chained ledger it froze, ``(line_count,
head_sha256)``, so a later ``--reverse`` can prove the host file it is about to append onto is still
the one that was frozen.

Absence is permissive (an unmoved profile is untouched); a marker that exists but cannot be read is
treated as frozen, never as absent.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .append_only import GENESIS_HASH, _line_sha256, jsonl_lines
from .paths import safe_segment

__all__ = [
    "MARKER_NAME",
    "WEEKLY",
    "JOURNEY",
    "Anchor",
    "FreezeMarker",
    "FreezeMarkerError",
    "WeeklyFrozen",
    "anchor_of",
    "guard_weekly",
    "marker_path",
    "read_marker",
    "refusal_text",
    "weekly_frozen_by",
    "write_marker",
]

MARKER_NAME = "MOVED_TO_BACKEND"
WEEKLY = "weekly"
JOURNEY = "journey"
_SCHEMA = 1


class FreezeMarkerError(ValueError):
    """The marker cannot be written, or read as a well-formed marker."""


class WeeklyFrozen(RuntimeError):
    """A weekly-source write was attempted for a profile whose weekly pipeline has moved."""


@dataclass(frozen=True)
class Anchor:
    """Where a chained ledger stood: its non-blank line count and the sha256 of its last line."""

    line_count: int
    head_sha256: str


@dataclass(frozen=True)
class FreezeMarker:
    workspace_id: str
    frozen_at: str
    manifest_sha256: str
    sources: tuple[str, ...]
    anchors: dict[str, Anchor]

    def to_json(self) -> str:
        return json.dumps(
            {
                "schema": _SCHEMA,
                "workspace_id": self.workspace_id,
                "frozen_at": self.frozen_at,
                "manifest_sha256": self.manifest_sha256,
                "sources": list(self.sources),
                "anchors": {
                    name: {"line_count": a.line_count, "head_sha256": a.head_sha256}
                    for name, a in sorted(self.anchors.items())
                },
            },
            indent=2,
            sort_keys=True,
        )


def marker_path(content_root: Path, profile: str) -> Path:
    return Path(content_root) / safe_segment(profile, "profile") / MARKER_NAME


def anchor_of(ledger: Path) -> Anchor:
    """The anchor of ``ledger``: non-blank line count and the hash of the last non-blank line.

    A missing or empty ledger anchors at ``(0, GENESIS)``: the next row chains from GENESIS."""
    try:
        text = Path(ledger).read_bytes().decode("utf-8")
    except FileNotFoundError:
        return Anchor(0, GENESIS_HASH)
    lines = [line for line in jsonl_lines(text) if line.strip()]
    if not lines:
        return Anchor(0, GENESIS_HASH)
    return Anchor(len(lines), _line_sha256(lines[-1]))


def _anchor_from(raw: object) -> Anchor:
    if not isinstance(raw, dict):
        raise FreezeMarkerError("anchor is not an object")
    count, head = raw.get("line_count"), raw.get("head_sha256")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise FreezeMarkerError("anchor line_count is not a count")
    if not isinstance(head, str) or not head:
        raise FreezeMarkerError("anchor head_sha256 is not a hash")
    return Anchor(count, head)


def read_marker(path: Path) -> FreezeMarker:
    """Parse the marker at ``path`` strictly; any shape problem raises :class:`FreezeMarkerError`."""
    try:
        raw = json.loads(Path(path).read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        raise FreezeMarkerError("the marker could not be read") from exc
    if not isinstance(raw, dict) or raw.get("schema") != _SCHEMA:
        raise FreezeMarkerError("the marker has an unknown shape")
    sources, anchors = raw.get("sources"), raw.get("anchors")
    if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
        raise FreezeMarkerError("the marker's sources are not a list of names")
    if not isinstance(anchors, dict):
        raise FreezeMarkerError("the marker's anchors are not an object")
    fields = {k: raw.get(k) for k in ("workspace_id", "frozen_at", "manifest_sha256")}
    if not all(isinstance(v, str) and v for v in fields.values()):
        raise FreezeMarkerError("the marker is missing a field")
    return FreezeMarker(
        sources=tuple(sources),
        anchors={str(k): _anchor_from(v) for k, v in anchors.items()},
        **{k: str(v) for k, v in fields.items()},
    )


def write_marker(content_root: Path, profile: str, marker: FreezeMarker) -> Path:
    """Create the marker exactly once. An existing marker (or a link at its name) is refused."""
    path = marker_path(content_root, profile)
    data = (marker.to_json() + "\n").encode("utf-8")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError as exc:
        raise FreezeMarkerError(f"a freeze marker already exists at {path}") from exc
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    return path


def weekly_frozen_by(content_root: Path, profile: str) -> Path | None:
    """The marker's path when weekly-source writes for ``profile`` are frozen, else ``None``.

    Fail-closed: a marker that exists (even as a dangling link) but cannot be read freezes weekly."""
    path = marker_path(content_root, profile)
    if not os.path.lexists(path):
        return None
    try:
        marker = read_marker(path)
    except FreezeMarkerError:
        return path
    return path if WEEKLY in marker.sources else None


def refusal_text(profile: str, path: Path) -> str:
    return (
        f"{profile}'s weekly pipeline has moved to the backend (freeze marker: {path}); this "
        "profile's --pipeline (weekly), --pack and prompt-mode paths on the host are retired - "
        "work against the workspace copy instead. `--pipeline --source journey` is not affected."
    )


def guard_weekly(content_root: Path, profile: str) -> None:
    """Raise :class:`WeeklyFrozen` (naming the marker) when ``profile``'s weekly pipeline moved."""
    path = weekly_frozen_by(content_root, profile)
    if path is not None:
        raise WeeklyFrozen(refusal_text(profile, path))
