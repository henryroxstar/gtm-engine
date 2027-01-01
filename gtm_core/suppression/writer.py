"""The one writer of a suppression ledger: record, its lock, and the erasure rewrite."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Protocol, cast

from .. import fsio
from ..append_only import LOCK_NAME, LOCK_WAIT_SECONDS, Appender, AppendLockTimeout, held
from .index import LedgerIndex
from .model import (
    COLUMNS,
    COMPANY_REASONS,
    HASH_COLUMNS,
    WORKSPACE_COLUMNS,
    Suppression,
    _norm_reason,
    _outranks,
    _report,
    has_key,
    is_workspace_wide,
)
from .read import LedgerFormatError, _norm_header, _scan
from .workspace import company_label, workspace_ledger_of

__all__ = [
    "record_optouts",
    "_Counts",
    "RecordResult",
    "LedgerLockTimeout",
    "ledger_lock",
    "_company_row_kept",
    "_note_with",
    "record",
    "_workspace_row",
    "_write_reported",
    "_record_into",
    "_row_of",
    "_append_rows",
    "_rewrite_with_upgrades",
    "_header_state",
    "_header_of",
]


def record_optouts(
    profile: str,
    content_root: Path,
    entries: Sequence[Suppression],
    *,
    company_live: bool = True,
    from_company: str | None = None,
    history: Callable[[dict[str, object]], None] | None = None,
    require_company_folder: bool = False,
) -> RecordResult:
    """Opt-out intake (PRD-075 A1-R13.4): :func:`record` into the company ledger and, on C1, the
    workspace ledger, in one call.

    For the writers that hold a content root rather than a workspace id (``dnc_add``, ``dnc_adapter``):
    the workspace ledger is the one :func:`workspace_ledger_of` names for that root, and ``from_company``
    defaults to the company's display name. A company that is not live (D29) records to the workspace
    ledger only, and ``history`` (the caller's ``_system`` history writer: this module stays clear of the
    ledger stack, ``tests/test_preflight_report.py``) receives one event saying so, with no personal data.
    ``require_company_folder`` makes a live-company write raise ``FileNotFoundError`` rather than create a
    missing company folder (the repair sets it); intake leaves it off, since a live company may have none yet.
    """
    from ..prospect_paths import suppression_ledger

    if not company_live and history is None:
        raise ValueError("recording for a company that is not live needs a history writer (D29)")

    root = Path(content_root)
    if company_live and require_company_folder and not (root / profile).is_dir():
        # A repair beside a delete must not bring the folder back holding opt-out data.
        raise FileNotFoundError(f"company folder {profile!r} does not exist; not creating it")
    ws = workspace_ledger_of(root)
    label = from_company or (company_label(root.parent / "profiles", profile) if ws else "")
    result = record(
        suppression_ledger(profile, root),
        entries,
        workspace=ws,
        from_company=label,
        company_live=company_live,
    )
    if history is not None and not company_live:
        history(
            {
                "event": "optout_recorded_workspace_only",
                "profile": profile,
                "rows": result.added + result.upgraded,
                "why": "the company is not live; its opt-outs still reach every company in the workspace",
            }
        )
    return result


class _Counts(NamedTuple):
    added: int
    upgraded: int
    skipped: int


class RecordResult(_Counts):
    """Rows (``added`` can exceed the entries: an address written beside an upgrade), a 3-tuple as
    callers unpack it. ``items`` is per entry (an in-batch upgrade counts): it sums to them (#568)."""

    items = _Counts(0, 0, 0)

    @classmethod
    def counted(cls, rows: tuple[int, int, int], items: tuple[int, int, int]) -> RecordResult:
        result = cls(*rows)
        result.items = _Counts(*items)
        return result


class LedgerLockTimeout(TimeoutError):
    """Another writer held the ledger lock for longer than the bound. Nothing was written; retrying is safe."""


class _PartialWrite(Protocol):
    """The marker a failed ledger write carries: which ledger(s) it DID write before raising.

    Attached to the raised exception below; the router reads it with ``getattr(exc, "written", ())``.
    """

    written: tuple[str, ...]


@contextmanager
def ledger_lock(path: Path, timeout: float | None = None) -> Generator[Appender]:
    """Serialise every writer of the ledger at ``path``: ``record``, the merge and the fold.

    Waits at most ``timeout`` seconds (default :data:`LOCK_WAIT_SECONDS`), then raises.
    """
    wait = LOCK_WAIT_SECONDS if timeout is None else timeout
    try:
        with held(
            path,
            sidecar=path.parent / LOCK_NAME,
            timeout=wait,
            create_mode=0o600,
        ) as writer:
            yield writer
    except AppendLockTimeout as exc:
        raise LedgerLockTimeout(str(exc)) from None


def _company_row_kept(
    hit: Suppression, new: Suppression, held: Sequence[Suppression]
) -> Suppression | None:
    """A domain-only row that keeps a company-wide exclusion when the person row carrying it becomes
    an opt-out, or None if one is already held (the same rule :func:`_rewrite_with_upgrades` applies)."""
    domain = hit.company_domain
    if _norm_reason(hit.reason) not in COMPANY_REASONS or not domain:
        return None
    if any(not e.email and not e.name and e.company_domain == domain for e in held):
        return None
    return Suppression(
        email="",
        company_domain=domain,
        reason=_norm_reason(hit.reason),
        date=hit.date,
        note=f"company-wide; kept when {hit.email or hit.person} became {new.reason}",
    )


def _note_with(note: str, was: str) -> str:
    return "; ".join(p for p in ((note or "").strip(), f"was {was}") if p)


def record(
    path: Path,
    entries: Sequence[Suppression],
    *,
    workspace: Path | None = None,
    from_company: str = "",
    company_live: bool = True,
    lock_timeout: float | None = None,
) -> RecordResult:
    """The one writer of a suppression ledger (PRD-075 A1-R13.8).

    ``workspace`` is the C1 workspace ledger (:func:`gtm_core.prospect_paths.workspace_suppression_ledger`),
    passed explicitly by the caller and never inferred here. With it, every workspace-wide row
    (:func:`is_workspace_wide`) is also written there, in the same call, with only the match keys, reason,
    date and ``from_company``. ``company_live=False`` (a company that is not live, D29) writes the
    workspace ledger only. A failed write to either ledger raises; a retry repairs the gap, because the
    company write is a no-op for rows it already holds. A failed company write still attempts the
    workspace write first, so one broken company file cannot keep an opt-out from every other company;
    when both fail, the company error is raised with the workspace one as its cause. A raised write
    error carries ``written``, the ledgers this call did write (``("workspace",)`` after a company
    failure, ``("company",)`` after a workspace one), absent when nothing was. An entry with no
    usable key (an email, or a ``company_domain``; a name needs its domain) is refused with
    ``ValueError`` before anything is written. Returns the company ledger's result (the workspace
    ledger's when the company is not live).
    """
    entries = list(entries)
    if not company_live and workspace is None:
        raise ValueError(
            "a company that is not live records to the workspace ledger only, and no workspace ledger "
            "was given (there is none on C2/C3)"
        )
    if commented := sum(1 for e in entries if (e.email or "").strip().startswith("#")):
        raise ValueError(
            f"{commented} entr{'y has' if commented == 1 else 'ies have'} an address starting with `#`: the "
            "reader treats such a row as a comment, so no gate could ever match it. Nothing was written."
        )
    if keyless := sum(1 for e in entries if not has_key(e)):
        raise ValueError(
            f"{keyless} entr{'y has' if keyless == 1 else 'ies have'} no usable key (an email, or a "
            "company_domain; a name needs its company_domain): no gate could match it. Nothing was written."
        )
    result = RecordResult(0, 0, 0)
    company_error: Exception | None = None
    wide = [_workspace_row(e, from_company) for e in entries if is_workspace_wide(e.reason)]
    if company_live:
        try:
            result = _write_reported(path, entries, COLUMNS, lock_timeout, "company")
        except Exception as exc:
            # A broken company ledger must not keep an opt-out from every other company: write the
            # workspace ledger anyway, then raise the company failure.
            if workspace is None or not wide:
                raise
            company_error = exc
    if workspace is not None and wide:
        try:
            ws_result = _write_reported(
                workspace, wide, WORKSPACE_COLUMNS, lock_timeout, "workspace"
            )
        except Exception as ws_exc:
            if company_error is None:
                cast(_PartialWrite, ws_exc).written = ("company",) if company_live else ()
                raise
            company_error.add_note(f"the workspace ledger write also failed: {ws_exc}")
            raise company_error from ws_exc
        if not company_live:
            result = ws_result
    if company_error is not None:
        cast(_PartialWrite, company_error).written = ("workspace",)
        raise company_error
    return result


def _workspace_row(entry: Suppression, from_company: str) -> Suppression:
    return Suppression(
        email=entry.email,
        name=entry.name,
        company_domain=entry.company_domain,
        reason=entry.reason,
        date=entry.date or datetime.now(UTC).date().isoformat(),
        from_company=entry.from_company or from_company,
        email_hash=entry.email_hash,
        person_hash=entry.person_hash,
        key_id=entry.key_id,
    )


def _write_reported(
    path: Path,
    entries: Sequence[Suppression],
    columns: Sequence[str],
    lock_timeout: float | None,
    ledger: str,
) -> RecordResult:
    try:
        return _record_into(path, entries, columns, lock_timeout)
    except Exception as exc:
        _report("suppression_write_failed", ledger=ledger, path=path, error=type(exc).__name__)
        raise


def _record_into(
    path: Path,
    entries: Sequence[Suppression],
    columns: Sequence[str],
    lock_timeout: float | None,
) -> RecordResult:
    """:func:`record`'s write to one ledger file, and the body every ledger write shares.

    * **Locked**: the read, the decision and the write happen under :func:`ledger_lock`.
    * **Opt-out precedence**: a person already held under a weaker reason (``eval-disqualified``) who
      now arrives as ``dnc-optout`` is *upgraded in place*, the earlier note kept. The old dedupe
      skipped them, which dropped the opt-out; the provider reconcile and the workspace scope both
      key on the reason. A weaker reason never replaces an opt-out. The same holds inside one batch:
      a person listed twice, weaker first, is written once, as the opt-out.
    * **Raises**: a failed write is the caller's to handle, never swallowed here. So is a ledger this
      reader cannot read (:class:`LedgerFormatError`): appending to it would write a row nobody reads.
    """
    with ledger_lock(path, lock_timeout) as writer:
        scan = _scan(path)
        if not scan.header_ok:
            raise LedgerFormatError(
                f"{path}: the header lacks an `email` or `reason` column; refusing to write to a ledger that "
                "cannot be read back. Fix the header and run again."
            )
        index = LedgerIndex(scan.entries)
        fresh: list[Suppression] = []
        upgrades: dict[tuple[str, str, str], Suppression] = {}
        skipped = added_items = 0
        for entry in entries:
            hit = index.held_by(entry)
            if hit is None:
                fresh.append(entry)
                index.add(entry)
                added_items += 1
                continue
            pending = next((i for i, f in enumerate(fresh) if f is hit), None)
            if not _outranks(entry.reason, hit.reason):
                if not index.holds(entry):
                    # The person is held at this strength, this address is not: write it, or an
                    # address-keyed check (and the delete's and the fold's proof) never finds it.
                    fresh.append(entry)
                    index.add(entry)
                    added_items += 1
                else:
                    skipped += 1
            elif pending is not None:
                stronger = replace(
                    entry,
                    note=_note_with(entry.note, hit.reason),
                    name=entry.name or hit.name,
                    company_domain=entry.company_domain or hit.company_domain,
                )
                fresh[pending] = stronger
                index.supersede(hit, stronger)
                if (company := _company_row_kept(hit, entry, [*scan.entries, *fresh])) is not None:
                    fresh.append(company)
                    index.add(company)
            else:
                upgrades[(hit.email, hit.name, hit.company_domain)] = entry
                if entry.email and entry.email.strip().lower() != hit.email:
                    # Matched by person key: the address that opted out is written too, so an
                    # address-keyed check finds it.
                    fresh.append(entry)
                    index.add(entry)
        items = (added_items, len(entries) - added_items - skipped, skipped)
        if not fresh and not upgrades:
            return RecordResult.counted((0, 0, skipped), items)
        state = _header_state(path)
        header = list(state[0] or columns)
        wants_person = any(
            not e.email and (e.name or e.company_domain) for e in (*fresh, *upgrades.values())
        )
        if state[0] is not None and wants_person:
            # A legacy four-column ledger cannot hold a row that has no address (a person or a company
            # only); widen it, losslessly. A row with an address keeps the file's columns.
            header += [c for c in COLUMNS if c not in header and c in ("name", "company_domain")]
        if any(e.email_hash or e.person_hash for e in fresh):  # a merged kept row keeps its hashes
            header += [c for c in HASH_COLUMNS if c not in header]
        if upgrades or (state[0] is not None and (not state[1] or header != state[0])):
            _rewrite_with_upgrades(path, header, upgrades, fresh)
        else:
            _append_rows(writer, path, header, fresh)
        return RecordResult.counted((len(fresh), len(upgrades), skipped), items)


def _row_of(entry: Suppression) -> dict[str, str]:
    return {
        "email": entry.email.strip().lower(),
        "reason": _norm_reason(entry.reason),
        "date": entry.date,
        "note": entry.note,
        "name": entry.name,
        "company_domain": entry.company_domain,
        "from_company": entry.from_company,
        "email_hash": entry.email_hash,
        "person_hash": entry.person_hash,
        "key_id": entry.key_id,
    }


def _append_rows(
    writer: Appender, path: Path, header: list[str], fresh: Sequence[Suppression]
) -> None:
    is_new = _header_state(path)[0] is None
    buf = io.StringIO(newline="")
    # Append under whatever header the file already has: rewriting a legacy 4-column ledger to add two
    # columns would rewrite rows this call was not asked to touch.
    csv_writer = csv.DictWriter(buf, fieldnames=header, extrasaction="ignore")
    if is_new:
        csv_writer.writeheader()
    for entry in fresh:
        csv_writer.writerow(_row_of(entry))
    writer.append(buf.getvalue(), torn="terminate", fsync=True)


def _rewrite_with_upgrades(
    path: Path,
    header: list[str],
    upgrades: dict[tuple[str, str, str], Suppression],
    fresh: Sequence[Suppression],
) -> None:
    """One atomic rewrite: the upgraded rows change reason, every other row is carried as it was.

    Also normalises a header the reader tolerates (BOM, capitals) so the rewritten file is plain.
    An upgraded row that excluded a whole company keeps doing so: the person's opt-out is the row's
    new reason, and the company exclusion moves to a domain-only row of its own.
    """
    with path.open(newline="", encoding="utf-8-sig") as fh:
        table = [r for r in csv.reader(fh) if any(c.strip() for c in r)]
    names = _norm_header(table[0]) if table else list(header)
    held = [dict(zip(names, cells, strict=False)) for cells in table[1:]]
    company_rows = {
        (r.get("company_domain") or "").strip().lower()
        for r in held
        if not (r.get("email") or "").strip() and not (r.get("name") or "").strip()
    }
    kept: list[dict[str, str]] = []
    for row in held:
        key = (
            (row.get("email") or "").strip().lower(),
            (row.get("name") or "").strip(),
            (row.get("company_domain") or "").strip().lower(),
        )
        if (new := upgrades.get(key)) is not None:
            was = (row.get("reason") or "").strip()
            domain = key[2]
            if _norm_reason(was) in COMPANY_REASONS and domain and domain not in company_rows:
                company_rows.add(domain)
                kept.append(
                    {
                        "company_domain": domain,
                        "reason": _norm_reason(was),
                        "date": (row.get("date") or "").strip(),
                        "note": f"company-wide; kept when {key[0] or key[1]} became {new.reason}",
                    }
                )
            row["reason"] = new.reason
            row["note"] = _note_with(row.get("note") or "", was)
    fsio.atomic_write_csv(path, header, [*held, *kept, *(_row_of(e) for e in fresh)])


def _header_state(path: Path) -> tuple[list[str] | None, bool]:
    """The ledger's column order (BOM and case removed) and whether the file already spells it that
    way. ``(None, True)`` for an absent or blank file."""
    if not path.exists() or not path.read_text(encoding="utf-8-sig").strip():
        return None, True
    with path.open(newline="", encoding="utf-8") as fh:
        raw = next(csv.reader(fh), list[str]())
    clean = _norm_header(raw)
    return (clean or None), raw == clean


def _header_of(path: Path) -> list[str] | None:
    """The ledger's existing column order, or None if the file is absent/blank."""
    return _header_state(path)[0]
