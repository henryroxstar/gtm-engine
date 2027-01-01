"""Person-key backfill (migrate) under the ledger lock, snapshot first."""

from __future__ import annotations

import csv
import os
from pathlib import Path

from .. import fsio
from ..fsio import snapshot_file
from .model import COLUMNS, Suppression
from .read import _read_entries
from .writer import ledger_lock

__all__ = [
    "migrate",
    "_private_snapshot",
    "_migrate",
]


def migrate(ledger_path: Path, source: Path) -> tuple[int, int, int]:
    """Backfill person keys onto ledger rows (see :func:`_migrate`), under the ledger lock so a
    concurrent :func:`record` cannot interleave with the rewrite."""
    with ledger_lock(ledger_path):
        return _migrate(ledger_path, source)


def _private_snapshot(path: Path, *, prefix: str, into: Path | None = None) -> None:
    """Snapshot ``path`` under ``<into or its folder>/.snapshots``, owner-only: a snapshot holds opt-out
    addresses (PII), as the ledger itself does."""
    dest = snapshot_file(path, (into or path.parent) / ".snapshots", prefix=prefix, keep=30)
    if dest is not None:
        os.chmod(dest, 0o600)


def _migrate(ledger_path: Path, source: Path) -> tuple[int, int, int]:
    """Backfill ``name``/``company_domain`` onto ledger rows by joining ``source`` on email.

    Returns ``(matched, unmatched, total)``. The ledger predates the person key, so it
    carries addresses and nothing else; the pooled list carries ``first``/``last``/
    ``company_domain`` for the same people. Joining the two is the only way to recover a
    key for historical rows.

    Idempotent — a row that already has both fields is left alone — and lossless: an
    address the pool no longer knows keeps its email key rather than being dropped, so a
    migration can never *reduce* what the ledger suppresses. Snapshots before writing.
    """
    entries = _read_entries(ledger_path)
    if not entries:
        return 0, 0, 0

    by_email: dict[str, dict[str, str]] = {}
    if source.exists():
        with source.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                email = (row.get("email") or "").strip().lower()
                if email:
                    by_email.setdefault(email, row)

    matched = 0
    out: list[Suppression] = []
    for entry in entries:
        if entry.name and entry.company_domain:
            out.append(entry)
            matched += 1
            continue
        row = by_email.get(entry.email)
        name = ""
        domain = ""
        if row:
            name = (row.get("name") or "").strip() or " ".join(
                p for p in ((row.get("first") or "").strip(), (row.get("last") or "").strip()) if p
            )
            domain = (row.get("company_domain") or "").strip().lower()
        if name and domain:
            matched += 1
            out.append(
                Suppression(
                    email=entry.email,
                    reason=entry.reason,
                    date=entry.date,
                    note=entry.note,
                    name=name,
                    company_domain=domain,
                )
            )
        else:
            out.append(entry)

    _private_snapshot(ledger_path, prefix="suppression")
    fsio.atomic_write_csv(
        ledger_path,
        COLUMNS,
        [
            {
                "email": e.email,
                "name": e.name,
                "company_domain": e.company_domain,
                "reason": e.reason,
                "date": e.date,
                "note": e.note,
            }
            for e in out
        ],
    )
    return matched, len(out) - matched, len(out)
