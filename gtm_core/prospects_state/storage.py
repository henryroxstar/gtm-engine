"""Ledger file mechanics — paths, load, snapshots, atomic write, and restore.

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from gtm_core.paths import _safe_segment, resolve_content_root
from gtm_core.prospects_lock import ledger_lock

from .scope import LedgerFitRefused, _is_second_product

__all__ = [
    "SNAPSHOT_DIRNAME",
    "SNAPSHOT_KEEP",
    "_utc_stamp",
    "latest_path",
    "_snapshot_dir",
    "load_latest",
    "snapshot",
    "_prune_snapshots",
    "_atomic_write",
    "restore",
]


SNAPSHOT_DIRNAME = ".snapshots"

SNAPSHOT_KEEP = 30


def _utc_stamp() -> str:
    # microsecond resolution so back-to-back snapshots never collide on filename
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S-%fZ")


def latest_path(profile: str, content_root: Path | None = None) -> Path:
    root = content_root or resolve_content_root()
    # ``profile`` reaches here straight from --profile; guard it as a bare segment
    # before it is joined (CLAUDE.md tenant boundary). Every other path in this
    # module derives from this one.
    return root / _safe_segment(profile, "profile") / "prospects" / "latest.json"


def _snapshot_dir(profile: str, content_root: Path | None = None) -> Path:
    return latest_path(profile, content_root).parent / SNAPSHOT_DIRNAME


def load_latest(profile: str, content_root: Path | None = None) -> dict:
    """Return the current latest.json as a dict, or an empty skeleton if absent.

    Raises on a present-but-corrupt file rather than returning an empty skeleton —
    silently treating a corrupt cumulative file as empty is exactly how a merge
    would then "shrink" it to just the current run.
    """
    p = latest_path(profile, content_root)
    if not p.exists():
        return {"kind": "prospects", "profile": profile, "items": []}
    with p.open(encoding="utf-8") as f:
        data = json.load(f)
    # Fail loud on a valid-JSON-but-wrong-shape file rather than letting a later
    # .get()/iteration throw an opaque error mid-merge (same intent as raising on
    # a corrupt file: a malformed cumulative file must never be treated as empty).
    if not isinstance(data, dict):
        raise ValueError(f"latest.json must be a JSON object, got {type(data).__name__}: {p}")
    if not isinstance(data.get("items", []), list):
        raise ValueError(f'latest.json "items" must be a JSON array: {p}')
    return data


def snapshot(profile: str, content_root: Path | None = None) -> Path | None:
    """Copy the current latest.json into the snapshots dir. No-op if absent."""
    src = latest_path(profile, content_root)
    if not src.exists():
        return None
    snap_dir = _snapshot_dir(profile, content_root)
    snap_dir.mkdir(parents=True, exist_ok=True)
    dest = snap_dir / f"latest-{_utc_stamp()}.json"
    shutil.copy2(src, dest)
    _prune_snapshots(snap_dir)
    return dest


def _prune_snapshots(snap_dir: Path, keep: int = SNAPSHOT_KEEP) -> None:
    snaps = sorted(snap_dir.glob("latest-*.json"))
    for old in snaps[:-keep]:
        old.unlink(missing_ok=True)


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".latest-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def restore(
    profile: str,
    snapshot_file: str | None = None,
    content_root: Path | None = None,
    product: str | None = None,
) -> Path:
    """Restore latest.json from a snapshot (newest by default).

    Replaces the whole shared ledger, so a run for a second product may not do it.
    """
    if _is_second_product(profile, product):
        raise LedgerFitRefused(
            f"a run for {product!r} may not restore the shared ledger: it would replace the "
            "default product's rows wholesale."
        )
    snap_dir = _snapshot_dir(profile, content_root)
    if snapshot_file:
        src = Path(snapshot_file)
        if not src.is_absolute():
            src = snap_dir / snapshot_file
    else:
        snaps = sorted(snap_dir.glob("latest-*.json"))
        if not snaps:
            raise FileNotFoundError(f"no snapshots in {snap_dir}")
        src = snaps[-1]
    dest = latest_path(profile, content_root)
    with ledger_lock(dest):
        # snapshot the (possibly bad) current file first, so restore is itself reversible
        snapshot(profile, content_root)
        shutil.copy2(src, dest)
    return src
