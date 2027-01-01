"""Re-derive and verify the suppression cache columns on a build output."""

from __future__ import annotations

import csv
from pathlib import Path

from .. import fsio
from .index import LedgerIndex
from .model import Suppression

__all__ = [
    "_as_index",
    "apply",
    "verify",
]


def _as_index(ledger: LedgerIndex | dict[str, Suppression]) -> LedgerIndex:
    """Accept either shape, so existing callers passing ``load()`` keep working."""
    return ledger if isinstance(ledger, LedgerIndex) else LedgerIndex(ledger.values())


def apply(target: Path, ledger: LedgerIndex | dict[str, Suppression]) -> tuple[int, int]:
    """Re-derive the ``suppression`` cache columns on a build output.

    Idempotent: running twice produces a byte-identical file. Additive: a row not in the ledger
    keeps whatever it had, so a hand-set value is never clobbered by a ledger that has not caught
    up yet. Returns ``(marked, total_rows)``.
    """
    with target.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    for col in ("suppression", "suppression_date"):
        if col not in fieldnames:
            fieldnames.append(col)

    index = _as_index(ledger)
    marked = 0
    for row in rows:
        hit = index.match(row)
        if hit:
            row["suppression"] = hit.reason
            row["suppression_date"] = hit.date
            marked += 1

    # Atomic: this rewrites a send list, so a crash mid-write must leave the previous
    # complete file rather than a truncated one.
    fsio.atomic_write_csv(target, fieldnames, rows)
    return marked, len(rows)


def verify(target: Path, ledger: LedgerIndex | dict[str, Suppression]) -> list[str]:
    """Findings where a build output disagrees with the ledger.

    This is the guard that would have caught the 2026-08-11 loss the moment it happened, rather
    than one send later. A row present in both the ledger and the target, but not marked
    suppressed in the target, is a person about to be emailed again.
    """
    index = _as_index(ledger)
    if not target.exists():
        return [f"target-missing: {target.name}"]
    with target.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    if rows and "suppression" not in rows[0]:
        return [
            f"suppression-column-missing: {target.name} has no `suppression` column at all — "
            f"the file was rebuilt and every local exclusion was dropped "
            f"({len(index)} in the ledger)."
        ]

    findings: list[str] = []
    for row in rows:
        hit = index.match(row)
        if hit and not (row.get("suppression") or "").strip():
            email = (row.get("email") or "").strip().lower()
            findings.append(
                f"suppressed-row-sendable: {target.name}: {email} is suppressed in the ledger "
                f"({hit.reason}) but is sendable in this file"
            )
    return findings
