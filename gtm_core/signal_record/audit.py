"""RecordAudit aggregation over a staged signal-record file.

Split from signal_record.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from pathlib import Path

from .record import check_record
from .schema import missing_record_columns

__all__ = [
    "RecordAudit",
    "audit_records",
]


# --- file-level audit ----------------------------------------------------


@dataclass
class RecordAudit:
    rows: int = 0
    checked: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_columns: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.errors = self.errors or []
        self.warnings = self.warnings or []
        self.missing_columns = self.missing_columns or []

    @property
    def failed(self) -> bool:
        return bool(self.errors) or bool(self.missing_columns)


def audit_records(
    rows: list[dict],
    fieldnames: list[str] | tuple[str, ...] | None = None,
    as_of: datetime.date | None = None,
    lane: str | None = None,
    sources_dir: Path | str | None = None,
    profile: str | None = None,
    signal_age_days: int | None = None,
) -> RecordAudit:
    """Audit a whole list's research records.

    When the header predates the record, this returns exactly one file-level finding
    and checks nothing per row — see the module docstring. Re-running research is the
    only fix, and printing it 496 times does not make that clearer.
    """
    names = list(fieldnames) if fieldnames is not None else (list(rows[0]) if rows else [])
    a = RecordAudit(rows=len(rows))
    missing = missing_record_columns(names)
    if missing:
        a.missing_columns = missing
        return a
    for r in rows:
        a.checked += 1
        who = (r.get("email") or r.get("company") or "?").strip()
        for f in check_record(
            r,
            as_of=as_of,
            lane=lane,
            sources_dir=sources_dir,
            profile=profile,
            signal_age_days=signal_age_days,
        ):
            line = f"{f.rule}: {who} — {f.detail}"
            (a.errors if f.level == "block" else a.warnings).append(line)
    return a
