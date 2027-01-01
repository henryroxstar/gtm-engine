"""Keep a deleted company's metered spend (§R2): the copy half of :func:`gtm_core.profile_delete.retain_spend`.

The MCP workers (judge, vision, tts, higgsfield, rocketreach, apollo) have no database; their only
record of a spend is ``content/<p>/costs.jsonl``, and the workspace's month-to-date spend
(:func:`gtm_core.metering.workspace_jsonl_month_total`) sums ``*/costs.jsonl``. Rows are copied
verbatim (the hash-chain link is recomputed by the one chained appender) into
``content/_system/costs.jsonl``, which that glob already includes, tagged ``retained_from`` /
``retained_line_sha256`` / ``retained_nth``. A row already held under that key is not written again, so
a repeat or a resumed delete adds nothing, two identical spends stay two, and a row a late worker
appended since the last call is picked up. Every failure raises (the writer wraps it); nothing here
removes anything.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace

log = logging.getLogger(__name__)


#: The workspace-wide folder the spend moves to. ``*/costs.jsonl`` already sums it (it is a folder
#: under ``content/`` like any other), so a retained row counts exactly as it did in the company's.
_SPEND_HOME = "_system"
_SPEND_OMIT = ("prev_sha256",)  # the chain link is recomputed in the new ledger


def _spend_rows(path: Path) -> tuple[list[tuple[tuple[str, int], dict]], int]:
    """``(rows, unreadable)``: ``((line sha256, nth identical line), record)`` for each readable row of a
    ledger, and how many lines were not. A line that is not a JSON object (a torn append, or any other
    JSON) adds nothing to any total (the readers skip it), so it is not copied; it is counted, because a
    delete that removes the ledger loses it for good. A blank line is not a line."""
    seen: dict[str, int] = {}
    rows: list[tuple[tuple[str, int], dict]] = []
    unreadable = 0
    with path.open("r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                log.warning("skipped an unreadable line in %s while keeping its spend", path)
                unreadable += 1
                continue
            if not isinstance(record, dict):
                unreadable += 1
                continue
            digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
            nth = seen.get(digest, 0)
            seen[digest] = nth + 1
            rows.append(((digest, nth), record))
    return rows, unreadable


def _spend_held(dest: Path, profile: str) -> dict[tuple[str, int], dict]:
    """The rows of ``dest`` that came from ``profile``, by the key :func:`_spend_rows` gives them."""
    held: dict[tuple[str, int], dict] = {}
    if not dest.exists():
        return held
    for _key, row in _spend_rows(dest)[0]:
        if row.get("retained_from") == profile and "retained_line_sha256" in row:
            held[(str(row["retained_line_sha256"]), int(row.get("retained_nth", 0)))] = row
    return held


def _retained_form(profile: str, key: tuple[str, int], record: dict) -> dict:
    kept = {k: v for k, v in record.items() if k not in _SPEND_OMIT}
    kept.setdefault("ts", "")  # a row with no time is in no month; the copy must not put it in one
    return {
        **kept,
        "retained_from": profile,
        "retained_line_sha256": key[0],
        "retained_nth": key[1],
    }


def _spend_destination(root: Path) -> Path:
    """``<content root>/_system/costs.jsonl``, refusing a link on the way (nothing is written through it)."""
    home = root / _SPEND_HOME
    if home.is_symlink() or (home.exists() and not home.resolve().is_relative_to(root.resolve())):
        raise OSError(f"{home} is a link or leaves the content folder")
    dest = home / "costs.jsonl"
    if dest.is_symlink():
        raise OSError(f"{dest} is a link")
    return dest


def _spend_unproven(wanted: dict, held: dict) -> list:
    """The keys whose row is not in ``held`` exactly as it was meant to be written."""
    return [
        key
        for key, row in wanted.items()
        if {k: v for k, v in held.get(key, {}).items() if k not in _SPEND_OMIT} != row
    ]


def keep_spend(profile: str, root: Path) -> tuple[int, int, int]:
    """``(rows in the company's ledger, rows written now, lines that were not rows)``, every row
    verified held by re-read. Raises when the ledger cannot be read, a write fails, a link is in the way, or the re-read does
    not hold a row."""
    from .ledgers import Ledgers
    from .runtime_state import hosted_single_store

    if hosted_single_store():
        return 0, 0, 0

    src = root / profile / "costs.jsonl"
    if src.is_symlink():
        raise OSError(f"{src} is a link")
    if not src.is_file():
        return 0, 0, 0
    readable, unreadable = _spend_rows(src)
    wanted = {key: _retained_form(profile, key, rec) for key, rec in readable}
    dest = _spend_destination(root)
    todo = [key for key in wanted if key not in _spend_held(dest, profile)]
    ledger = Ledgers(SimpleNamespace(content_root=root), _SPEND_HOME)
    for key in todo:
        ledger._append_jsonl(dest, wanted[key])  # noqa: SLF001 — the one chained appender
    missing = _spend_unproven(wanted, _spend_held(dest, profile))
    if missing:
        raise OSError(
            f"{len(missing)} of {len(wanted)} spend row(s) are not in {_SPEND_HOME}/costs.jsonl "
            "after the copy"
        )
    return len(wanted), len(todo), unreadable
