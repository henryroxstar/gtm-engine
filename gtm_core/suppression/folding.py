"""Merge and fold: union ledgers and move old spellings into the canonical file."""

from __future__ import annotations

import csv
import os
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from .. import fsio
from .backfill import _private_snapshot
from .model import (
    WORKSPACE_COLUMNS,
    Suppression,
    _outranks,
    _report,
    is_workspace_wide,
)
from .read import LedgerFormatError, _readable_source, load_index
from .workspace import _workspace_entries, company_label, workspace_ledger_of
from .writer import RecordResult, _workspace_row, _write_reported, record

__all__ = [
    "merge",
    "FOLD_MARKER",
    "FoldResult",
    "FOLDING_SUFFIX",
    "_fold_one",
    "fold",
    "WorkspaceFoldResult",
    "_company_sources",
    "fold_workspace",
    "_refuse_outside",
    "_readable_if_any",
    "workspace_wide_entries",
    "fold_all_workspaces",
]


def merge(src: Path, dest: Path) -> RecordResult:
    """Union ``src`` into ``dest`` (PRD-075 A1-R13.2). ``src`` is only read.

    This is :func:`record` over every row of ``src``: rows only ``dest`` holds survive, a row both hold
    keeps the stronger reason, and the whole thing runs under the ledger lock. It replaces the nightly
    ``cp -p`` that overwrote the operator box's ledger with the laptop's and erased any opt-out
    written on the box.
    """
    result = record(dest, _readable_source(src))
    if result.upgraded:
        _report("merge_upgraded_rows", src=src, dest=dest, upgraded=result.upgraded)
    return result


#: Written beside the canonical ledger when a fold removed something. A record for the operator, never
#: a gate: a stale mirror can bring an old-spelling file back after it, and the next fold handles it.
FOLD_MARKER = ".suppression-folded"


class FoldResult(NamedTuple):
    added: int
    upgraded: int
    removed: int


#: An old ledger file is renamed to ``<name>.folding`` BEFORE it is read, so a writer from an older build
#: that appends afterwards recreates the old path with a fresh file (folded by the next run) instead of
#: having its row deleted unread. A ``.folding`` file left by an interrupted run is folded first.
FOLDING_SUFFIX = ".folding"


def _fold_one(aside: Path, canonical: Path) -> tuple[int, int]:
    """Fold one renamed-aside file into ``canonical`` and delete it. Returns ``(added, upgraded)``.

    The file is deleted only after a re-read proves every row is held *at least as strongly* by the
    canonical file: presence is not enough, because a row held under a weaker reason is an opt-out lost.
    """
    entries = _readable_source(aside)
    result = record(canonical, entries)
    held = load_index(canonical)
    weak = [
        e.email or e.person or e.company_domain
        for e in entries
        if (hit := held.held_by(e)) is None
        or _outranks(e.reason, hit.reason)
        or not held.holds(e)  # held as a person only: the old file is the address's only copy
    ]
    if weak:
        raise RuntimeError(
            f"{aside}: {len(weak)} row(s) not held as strongly by {canonical} after the fold; "
            "the file was left in place"
        )
    _private_snapshot(aside, prefix="suppression-folded", into=canonical.parent)
    aside.unlink()
    return result.added, result.upgraded


def fold(profile: str, content_root: Path) -> FoldResult:
    """Move rows from the old ledger spellings into the canonical file, then remove the old files.

    Re-runnable. Every row goes through :func:`record` (a union with opt-out precedence). A failure
    leaves the renamed-aside file where it is, so the only copy of an opt-out is never deleted, and the
    next run picks it up.
    """
    from ..prospect_paths import (
        legacy_suppression_ledgers,
        misplaced_suppression_ledgers,
        suppression_ledger,
    )

    canonical = suppression_ledger(profile, content_root)
    added = upgraded = removed = 0
    for old in (
        *misplaced_suppression_ledgers(profile, content_root),
        *legacy_suppression_ledgers(profile, content_root),
    ):
        aside = old.with_name(old.name + FOLDING_SUFFIX)
        for source in (aside, old):  # an interrupted run's leftover first, then the live file
            if not source.is_file():
                continue
            if source is old:
                os.replace(old, aside)
            a, u = _fold_one(aside, canonical)
            added, upgraded, removed = added + a, upgraded + u, removed + 1
    if removed and not added:
        _report("fold_removed_without_rows", profile=profile, files_removed=removed)
    if removed:
        fsio.atomic_write_json(
            canonical.parent / FOLD_MARKER,
            {
                "folded_at": datetime.now(UTC).isoformat(),
                "files_removed": removed,
                "rows_added": added,
            },
        )
    return FoldResult(added, upgraded, removed)


class WorkspaceFoldResult(NamedTuple):
    added: int
    upgraded: int
    companies: int
    failed: tuple[str, ...]


def _company_sources(profile: str, content_root: Path) -> list[Path]:
    """Every file that may hold this company's opt-outs: the canonical ledger, the old spellings (D12),
    and a ``.folding`` file an interrupted company fold left behind."""
    from ..prospect_paths import (
        legacy_suppression_ledgers,
        misplaced_suppression_ledgers,
        suppression_ledger,
    )

    old = [
        *misplaced_suppression_ledgers(profile, content_root),
        *legacy_suppression_ledgers(profile, content_root),
    ]
    asides = [o.with_name(o.name + FOLDING_SUFFIX) for o in old]
    return [suppression_ledger(profile, content_root), *old, *asides]


def fold_workspace(
    content_root: Path, *, history: Callable[[dict[str, object]], None] | None = None
) -> WorkspaceFoldResult:
    """The C1 workspace reconcile (PRD-075 A1-R13.4, D25): fold each company's old spellings into its own
    ledger (:func:`fold`), then copy every workspace-wide row from every company's ledger into the workspace
    ledger.

    Re-runnable: rows already held are skipped, a weaker held reason is upgraded, and an old file is deleted
    only once its rows are proven held. A company whose file cannot be read is listed in ``failed`` and the
    others still fold. Reports any rows it had to add: intake writes them, so an addition here means a write
    that intake missed. ``history`` (the caller's ``_system`` history writer: this module stays clear of the
    ledger stack) receives one ``suppression.folded`` event when any old file was folded, with company slugs
    and counts only."""
    from ..paths import safe_segment

    root = Path(content_root)
    ws = workspace_ledger_of(root)
    if ws is None:
        raise ValueError(
            f"{root} is not a hosted workspace content root (<workspaces root>/<workspace>/content); "
            "C2/C3 have no workspace ledger"
        )
    added = upgraded = companies = 0
    failed: list[str] = []
    folded: dict[str, int] = {}
    profiles_root = root.parent / "profiles"
    for company_dir in sorted(root.iterdir()) if root.is_dir() else ():
        profile = company_dir.name
        if not company_dir.is_dir() or profile.startswith((".", "_")):
            continue
        try:
            safe_segment(profile, "profile")
            sources = _company_sources(profile, root)
            _refuse_outside(company_dir, sources, root)
            if removed := fold(profile, root).removed:  # idempotent; deletes only rows proven held
                folded[profile] = removed
            entries = [e for src in sources for e in _readable_if_any(src)]
        except (
            LedgerFormatError,
            RuntimeError,
            OSError,
            UnicodeDecodeError,
            csv.Error,
            ValueError,
        ) as exc:
            failed.append(f"{profile}: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        companies += 1
        label = company_label(profiles_root, profile)
        wide = [_workspace_row(e, label) for e in entries if is_workspace_wide(e.reason)]
        if wide:
            result = _write_reported(ws, wide, WORKSPACE_COLUMNS, None, "workspace")
            added, upgraded = added + result.added, upgraded + result.upgraded
    if added or upgraded:
        _report(
            "workspace_rows_added", workspace=root.parent.name, rows_added=added, upgraded=upgraded
        )
    if failed:
        _report("workspace_fold_failed", workspace=root.parent.name, failed=failed)
    if folded and history is not None:
        history(
            {
                "event": "suppression.folded",
                "workspace": root.parent.name,
                "folded": folded,
                "rows_added": added,
                "upgraded": upgraded,
                "failed": [f.split(":", 1)[0] for f in failed],
            }
        )
    return WorkspaceFoldResult(added, upgraded, companies, tuple(failed))


def _refuse_outside(company_dir: Path, sources: Sequence[Path], root: Path) -> None:
    """Raise if the company folder or any of its ledger files is a symlink or resolves outside the
    workspace: a planted link would copy another workspace's opt-outs (its PII) into this one."""
    base = root.resolve()
    for p in (company_dir, *(s for s in sources if s.exists() or s.is_symlink())):
        if p.is_symlink() or not p.resolve().is_relative_to(base):
            raise ValueError(f"{p} is a symlink or resolves outside the workspace; not read")


def _readable_if_any(path: Path) -> list[Suppression]:
    return _readable_source(path) if path.is_file() else []


def workspace_wide_entries(content_root: Path) -> list[Suppression]:
    """Every workspace-wide row a hosted workspace's tree holds: all of its workspace ledger, and each
    company's own ledger files' :func:`is_workspace_wide` rows (an opt-out written before the workspace
    ledger existed, or one its intake missed). What an account delete keeps as tombstones before the list
    goes (PRD-081 GE-R19, ``backend/services/optout_tombstones.py``). Raises on any file it cannot read in
    full, or one that is a symlink or resolves outside the tree: an opt-out it cannot read is never
    treated as absent, so the caller removes nothing."""
    root = Path(content_root)
    from ..prospect_paths import workspace_suppression_ledger

    entries = list(_workspace_entries(workspace_suppression_ledger(root)))
    for company_dir in sorted(root.iterdir()) if root.is_dir() else ():
        if not company_dir.is_dir() or company_dir.name.startswith((".", "_")):
            continue
        sources = _company_sources(company_dir.name, root)
        _refuse_outside(company_dir, sources, root)
        entries += [e for s in sources for e in _readable_if_any(s) if is_workspace_wide(e.reason)]
    return entries


def fold_all_workspaces(
    workspaces_root: Path,
    *,
    history_for: Callable[[Path], Callable[[dict[str, object]], None]] | None = None,
) -> list[dict[str, object]]:
    """:func:`fold_workspace` over every workspace under ``workspaces_root``; one report per workspace.
    ``history_for(content_root)`` returns that workspace's ``_system`` history writer. Never raises: the
    startup reconcile reports and carries on."""
    reports: list[dict[str, object]] = []
    base = Path(workspaces_root)
    for ws_dir in sorted(base.iterdir()) if base.is_dir() else ():
        content = ws_dir / "content"
        if not content.is_dir():
            continue
        try:
            r = fold_workspace(content, history=history_for(content) if history_for else None)
            reports.append(
                {
                    "workspace": ws_dir.name,
                    "rows_added": r.added,
                    "upgraded": r.upgraded,
                    "failed": list(r.failed),
                }
            )
        except Exception as exc:  # noqa: BLE001 — one workspace must not stop the others
            reports.append({"workspace": ws_dir.name, "rows_added": 0, "error": repr(exc)[:200]})
            _report("workspace_fold_failed", workspace=ws_dir.name, error=type(exc).__name__)
    return reports
