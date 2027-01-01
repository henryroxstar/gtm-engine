"""An erasure's write to one ledger: readable rows out, one hashed kept row in, atomically."""

from __future__ import annotations

import csv
import os
from collections.abc import Iterable, Sequence
from pathlib import Path

from .. import fsio
from .model import (
    HASH_COLUMNS,
    PROVIDER_DNC_REASONS,
    Suppression,
    _norm_reason,
    email_key,
    person_key,
    row_person_key,
)
from .read import _norm_header
from .writer import _row_of, ledger_lock

__all__ = [
    "erase_from_ledger",
]


def erase_from_ledger(
    path: Path,
    *,
    emails: Iterable[str],
    name: str,
    domain: str,
    kept: Sequence[Suppression],
    columns: Sequence[str],
    keep_open: frozenset[str] = frozenset(),
    lock_timeout: float | None = None,
) -> tuple[int, int]:
    """An erasure's write to one ledger (PRD-081 GE-R3): remove every readable row for the person and
    hold each row of ``kept`` — one per address the erasure removes (:func:`erased_row`), and one per
    further name and domain with no address (verify finding C2) — unless a row already holds its
    digest: the address's, or for a row with no address the name's. Returns ``(removed, added)``.
    Under :func:`ledger_lock`, one atomic rewrite, idempotent.

    The person is any of ``emails`` (:func:`email_key`) or the person key, as a gate matches them; the
    caller passes every address it removes anywhere, so no address of the person loses its row. A
    provider opt-out row (:data:`PROVIDER_DNC_REASONS`) for an address in ``keep_open`` stays readable:
    an opt-out the provider list does not hold yet is the mirror's source and is finished after it
    lands. ``kept=()`` only removes (a company ledger on a hosted workspace, where the workspace ledger
    holds the kept rows for every company).
    """
    keys = ({email_key(e) for e in emails} | {person_key(name, domain)}) - {""}
    with ledger_lock(path, lock_timeout):
        if path.exists():
            with path.open(newline="", encoding="utf-8-sig") as fh:
                table = [r for r in csv.reader(fh) if any(c.strip() for c in r)]
        else:
            table = []
        header = _norm_header(table[0]) if table else list(columns)
        rows = [dict(zip(header, cells, strict=False)) for cells in table[1:]]

        def is_person(row: dict[str, str]) -> bool:
            address = email_key(row.get("email") or "")
            open_optout = _norm_reason(row.get("reason")) in PROVIDER_DNC_REASONS and (
                address[2:] in keep_open
            )
            return bool({address, row_person_key(row)} & keys) and not open_optout

        kept_rows = [r for r in rows if not is_person(r)]
        held = {(r.get(c) or "").strip() for r in kept_rows for c in HASH_COLUMNS[:2]} - {""}
        fresh: list[Suppression] = []
        for k in dict.fromkeys(kept):  # held by its address digest, or with no address its name's
            if (k.email_hash or k.person_hash) not in held:
                fresh.append(k)
                held |= {k.email_hash, k.person_hash} - {""}
        if fresh:
            header += [c for c in HASH_COLUMNS if c not in header]
            kept_rows += [_row_of(k) for k in fresh]
        removed = len(rows) - (len(kept_rows) - len(fresh))
        if removed or fresh:
            is_new = not path.exists()
            fsio.atomic_write_csv(path, header, kept_rows)
            if is_new:
                os.chmod(path, 0o600)  # an opt-out ledger is PII: owner-only
        return removed, len(fresh)
