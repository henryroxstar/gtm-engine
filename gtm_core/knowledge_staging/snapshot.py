"""Topic snapshots, restore and the txt/css provenance validators.

Split from knowledge_staging.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import os
import shutil
from datetime import date, datetime
from pathlib import Path

from ..paths import _safe_segment
from .paths import _TXT_PROVENANCE_PREFIX, _utc_stamp, live_path, resolve_product_topic

__all__ = [
    "snapshot_dir",
    "snapshot_topic",
    "restore",
    "_require_valid_txt",
    "_stamp_txt_provenance",
    "_require_valid_css",
]


def snapshot_dir(content_root: Path, profile: str) -> Path:
    return content_root / _safe_segment(profile, "profile") / ".snapshots" / "knowledge"


def snapshot_topic(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    topic: str,
    *,
    now: datetime | None = None,
) -> Path | None:
    """Snapshot the current live file before overwriting. Returns destination or None if absent."""
    target = live_path(profiles_root, profile, topic)
    if not target.exists():
        return None
    snap_dir = snapshot_dir(content_root, profile)
    snap_dir.mkdir(parents=True, exist_ok=True)
    dest = snap_dir / Path(topic).parent / f"{Path(topic).name}.{_utc_stamp(now)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, dest)
    return dest


def restore(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    topic: str,
    *,
    snapshot_file: str | Path | None = None,
    now: datetime | None = None,
    product: str | None = None,
) -> Path:
    """Restore a live topic file from a snapshot (newest by default), snapshotting live first."""
    topic = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    snap_dir = snapshot_dir(content_root, profile)
    if snapshot_file:
        src = Path(snapshot_file)
        if not src.is_absolute():
            src = snap_dir / snapshot_file
        if not src.is_file():
            raise FileNotFoundError(f"snapshot file {src} not found")
    else:
        topic_name = Path(topic).name
        search_dir = snap_dir / Path(topic).parent
        if Path(topic).suffix:
            snaps = sorted(p for p in search_dir.glob(f"{topic_name}.*") if p.is_file())
        else:
            snaps = sorted(
                p
                for p in list(search_dir.glob(f"{topic_name}.md.*"))
                + list(search_dir.glob(f"{topic_name}.[0-9]*"))
                if p.is_file()
            )
        if not snaps:
            raise FileNotFoundError(f"no snapshots for {topic} in {snap_dir}")
        src = snaps[-1]

    target = live_path(profiles_root, profile, topic)
    snapshot_topic(profiles_root, content_root, profile, topic, now=now)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_target = target.parent / f".{target.name}.tmp.{_utc_stamp(now)}"
    try:
        shutil.copy2(src, tmp_target)
        os.replace(tmp_target, target)
    finally:
        if tmp_target.exists():
            tmp_target.unlink(missing_ok=True)
    return src


def _require_valid_txt(text: str, topic: str) -> None:
    """Validate a .txt staged candidate before promoting (refuses null bytes and blank files)."""
    if "\x00" in text:
        raise ValueError(f"staged candidate for {topic!r} contains null bytes")
    non_comment_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not non_comment_lines:
        raise ValueError(
            f"staged candidate for {topic!r} is empty (no active non-comment entries) — refusing to blank the live file"
        )


def _stamp_txt_provenance(text: str, *, today: date, source: str | None) -> str:
    """Prepend the ``.txt`` analogue of the ``refreshed:`` provenance comment."""
    body = text.lstrip("\n")
    while body.startswith(_TXT_PROVENANCE_PREFIX):
        _, _, body = body.partition("\n")
    header = f"{_TXT_PROVENANCE_PREFIX} {today.isoformat()}"
    if source:
        header += f"  source: {source}"
    return f"{header}\n{body}"


def _require_valid_css(text: str, topic: str) -> None:
    """Validate a .css staged candidate before promoting (refuses null bytes or missing :root)."""
    if "\x00" in text:
        raise ValueError(f"staged candidate for {topic!r} contains null bytes")
    if ":root" not in text:
        raise ValueError(
            f"staged candidate for {topic!r} does not contain a ':root' CSS block — "
            "refusing to overwrite live stylesheet"
        )
