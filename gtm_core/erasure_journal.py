"""The deletion journal of one erasure id (R16), beside the erasure log (PRD-116 ER-R3).

Split out of :mod:`gtm_core.erasure_subject`, which re-exports :func:`deletion_journal`.
"""

from __future__ import annotations

import json
from pathlib import Path

from gtm_core.append_only import _cut_torn_tail, held, jsonl_lines


def deletion_journal(erasure_log: Path, erasure_id: str) -> Path:
    """Where one erasure id's deletions are recorded before each happens (R16, verify fix
    2026-11-16): beside the erasure log, outside the tree and the restore set like the log itself
    (``GE-R11``), so a resumed run's receipt lists what a stopped run already deleted. Each line is a
    deletion as the receipt lists it: its company and a keyed hash of its path, never its name."""
    return erasure_log.parent / f"{erasure_id}.deleted.jsonl"


def journal_rows(journal: Path) -> list[tuple[str, dict[str, str | None]]]:
    """Each deletion ``journal`` records, as ``(kind, entry)``. A torn final line is cut first,
    under the append lock: a record is written and fsynced before its deletion, so the deletion of a
    torn one never ran, and left in place it would refuse every later append. Any other line that
    cannot be read raises: listing less than was deleted is a false receipt."""
    if not journal.is_file():
        return []
    with held(journal, create=False, nofollow=True):
        _cut_torn_tail(journal)
        text = journal.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in jsonl_lines(text) if line.strip()]
    return [
        (str(row["kind"]), {k: row[k] for k in ("company", "path_hash") if k in row})
        for row in rows
    ]
