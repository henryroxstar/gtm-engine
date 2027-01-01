"""Tolerant ledger readers: one file, refused rather than read as empty when unreadable."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from ..keyed_hash import SINGLE_TENANT_SCOPE
from .index import LedgerIndex
from .model import Suppression, _hash_scope, _norm_reason, has_key

__all__ = [
    "LedgerFormatError",
    "_Scan",
    "_norm_header",
    "ledger_entry",
    "_scan",
    "_read_entries",
    "_readable_source",
    "load",
    "load_index",
]


class LedgerFormatError(ValueError):
    """A ledger file this reader cannot fully read. Never treated as an empty ledger: an unreadable
    file may hold an opt-out, so the caller stops and the file is left exactly as it was."""


class _Scan(NamedTuple):
    entries: list[Suppression]
    #: Data rows that produced no entry (no address, no person, no domain), or every row of a file
    #: whose header has no ``email`` column (headerless, semicolon-delimited).
    unparsed: int
    header_ok: bool


def _norm_header(cells: Iterable[str]) -> list[str]:
    return [c.replace("\ufeff", "").strip().lower() for c in cells]


def ledger_entry(row: dict[str, str]) -> Suppression:
    """One stored row as the entry every reader matches: a ledger file's CSV row, or a ``tenant_suppression``
    row read by the hosted path. The one place a stored row is normalised, so the hosted reader and the file
    reader cannot read one row two ways (PRD-081 GE-R13; D12 found them disagreeing). ``None`` reads as empty."""
    return Suppression(
        email=(row.get("email") or "").strip().lower(),
        reason=_norm_reason(row.get("reason")),
        date=(row.get("date") or "").strip(),
        note=(row.get("note") or "").strip(),
        name=(row.get("name") or "").strip(),
        company_domain=(row.get("company_domain") or "").strip().lower(),
        from_company=(row.get("from_company") or "").strip(),
        email_hash=(row.get("email_hash") or "").strip(),
        person_hash=(row.get("person_hash") or "").strip(),
        key_id=(row.get("key_id") or "").strip(),
    )


def _scan(path: Path) -> _Scan:
    """Read a ledger tolerantly (BOM, header case and spacing) and say what could not be read."""
    if not path.exists():
        return _Scan([], 0, True)
    with path.open(newline="", encoding="utf-8-sig") as fh:
        table = [r for r in csv.reader(fh) if any(c.strip() for c in r)]
    if not table:
        return _Scan([], 0, True)
    header = _norm_header(table[0])
    if "email" not in header or "reason" not in header:
        return _Scan([], len(table), False)
    out: list[Suppression] = []
    unparsed = 0
    for cells in table[1:]:
        entry = ledger_entry(dict(zip(header, cells, strict=False)))
        if entry.email.startswith("#"):
            continue
        # A row with neither key is a comment or a blank line, not an exclusion.
        if has_key(entry):
            out.append(entry)
        else:
            unparsed += 1
    return _Scan(out, unparsed, True)


def _read_entries(path: Path) -> list[Suppression]:
    return _scan(path).entries


def _readable_source(path: Path) -> list[Suppression]:
    """The entries of a file about to be merged or folded; refuses a file it cannot read in full."""
    scan = _scan(path)
    if scan.unparsed or not scan.header_ok:
        raise LedgerFormatError(
            f"{path}: {scan.unparsed} row(s) could not be read"
            + ("" if scan.header_ok else " (the header lacks an `email` or `reason` column)")
            + "; nothing was merged and the file was left as it was. Open it, fix the header or the "
            "row, and run again."
        )
    return scan.entries


def load(path: Path) -> dict[str, Suppression]:
    """Read the ledger, keyed by lower-cased email. Missing file is an empty ledger.

    Kept address-keyed for the callers that want exactly that (the compliance preflight
    consumes the keys as a set of addresses). New call sites that need to *match a row*
    want :func:`load_index`, which also honours the person key.
    """
    return {e.email: e for e in _read_entries(path) if e.email}


def load_index(path: Path) -> LedgerIndex:
    """Read the ledger into a :class:`LedgerIndex` — person key first, address fallback.

    One file. A gate wants :func:`load_suppression_index`, which also reads the C1 workspace ledger.
    """
    root = next((p for p in Path(path).absolute().parents if p.name == "content"), None)
    scope = _hash_scope(root) if root is not None else SINGLE_TENANT_SCOPE
    return LedgerIndex(_read_entries(path), scope=scope)
