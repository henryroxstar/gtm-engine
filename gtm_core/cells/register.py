"""Sequence registration into the cell map (with pilot-size write-back).

Split from cells.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from gtm_core.paths import _safe_segment

from .identity import BASE_OVERLAY, cells_map_path

__all__ = [
    "register_sequence",
    "register_enrolled_sequence",
]


def _render_sequence_blocks(entries: list[dict]) -> list[str]:
    blocks = []
    for entry in entries:
        lines = [
            "[[sequence]]",
            f"id = {json.dumps(str(entry['id']))}",
            f"csv = {json.dumps(str(entry['csv']))}",
            f"spec = {json.dumps(str(entry['spec']))}",
        ]
        if entry.get("title"):
            lines.append(f"title = {json.dumps(str(entry['title']))}")
        if entry.get("campaign"):
            lines.append(f"campaign = {json.dumps(str(entry['campaign']))}")
        if entry.get("lane"):
            lines.append(f"lane = {json.dumps(str(entry['lane']))}")
        if entry.get("overlay") and entry["overlay"] != BASE_OVERLAY:
            lines.append(f"overlay = {json.dumps(str(entry['overlay']))}")
        # An optional ceiling for the campaign's first load (gtm_core.load_preconditions). Written
        # back when present so re-registering a sequence (send-cards apply does, at every
        # approval) cannot silently drop it. Absent, no line is written: bytes are unchanged.
        if entry.get("pilot_size") is not None:
            lines.append(f"pilot_size = {json.dumps(entry['pilot_size'])}")
        blocks.append("\n".join(lines))
    return blocks


def register_sequence(
    profile: str,
    sequence_id: str,
    csv: str,
    spec: str,
    *,
    title: str = "",
    campaign: str = "",
    lane: str = "",
    overlay: str | None = None,
    pilot_size: int | None = None,
    content_root: Path | None = None,
) -> Path:
    """Register an approved sequence in ``cells.toml``.

    Points ``sequence_id`` at its enrolment CSV (e.g. an ``-enrolled.csv`` holding
    approved members) and spec file. If ``sequence_id`` already exists in ``cells.toml``,
    its entry is updated idempotently; otherwise a new entry is appended.

    Returns the path to ``cells.toml``.
    """
    path = cells_map_path(profile, content_root)
    path.parent.mkdir(parents=True, exist_ok=True)

    entries: list[dict] = []
    if path.is_file():
        try:
            with path.open("rb") as fh:
                doc = tomllib.load(fh)
                entries = doc.get("sequence", [])
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"Corrupt cells.toml at {path}: {exc}") from exc
        except OSError as exc:
            raise ValueError(f"Unreadable cells.toml at {path}: {exc}") from exc

    clean_csv = _safe_segment(csv, "csv")
    new_entry: dict[str, str | int] = {
        "id": str(sequence_id).strip(),
        "csv": clean_csv,
        "spec": str(spec).strip(),
    }
    if title:
        new_entry["title"] = str(title).strip()
    if campaign:
        new_entry["campaign"] = str(campaign).strip()
    if lane:
        new_entry["lane"] = str(lane).strip().lower()
    if overlay and overlay.strip().lower() != BASE_OVERLAY:
        new_entry["overlay"] = overlay.strip().lower()
    if pilot_size is not None:
        new_entry["pilot_size"] = pilot_size

    updated = False
    for i, entry in enumerate(entries):
        if entry.get("id") == str(sequence_id).strip():
            entries[i] = {**entry, **new_entry}
            updated = True
            break
    if not updated:
        entries.append(new_entry)

    blocks = _render_sequence_blocks(entries)

    content = "\n\n".join(blocks) + "\n"
    path.write_text(content, encoding="utf-8")
    return path


register_enrolled_sequence = register_sequence
