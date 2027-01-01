"""The file half of a company delete (PRD-075 A1-R9, A1-R13.7, A1-R21).

**One writer, two adapters.** The hosted API route (``backend/routers/profile_delete.py``) and the
operator CLI (``agent.onboard_cli delete-company``) both call the functions here for everything that
touches files; each wraps them in its own steps (the API: the ``deleting_at`` marker, rows, sessions,
R2; the CLI: the box's timers). A static contract (``tests/contracts/test_one_writer_two_adapters.py``)
holds both to these names.

This module is on :data:`tests.lint.destructive_reachability.DESTRUCTIVE_MODULES`: its purpose is
removal, no skill may reach it, and ``agent.permissions.DESTRUCTIVE_COMMANDS`` denies every Bash call
that names it. It has no command line of its own.

What it does, in the order a delete runs them:

1. :func:`plan` (read-only): what would be removed, what stays. A ``dry_run`` stops here.
2. :func:`retain_optouts` (A1-R13.7): before anything is removed, the company's opt-outs and its
   pending opt-out candidates are written where they outlive it, and **verified by re-read**. Where
   they cannot be proven kept, it raises :class:`SuppressionRetentionFailed` and nothing has been
   touched. On a hosted workspace they go to the workspace ledger; on an operator box (which has none,
   A1-R13.4) to a ledger file the operator names.
3. :func:`retain_spend` (§R2): the workers' ``content/<p>/costs.jsonl`` (they have no database) is
   copied row by row into ``content/_system/costs.jsonl`` and verified by re-read, because the
   workspace's month-to-date spend is the sum of ``*/costs.jsonl``: without the copy, deleting a
   company and onboarding the same name again would cut this month's spend out of the cap check.
   Refuses with :class:`SpendRetentionFailed` before anything is removed.
4. :func:`remove_files`: ``profiles/<p>/``, ``profiles/.staging/<p>/`` and ``content/<p>/`` except its
   ``.lock``, confined to the roots it is given. A symlink, or a path that resolves outside its root,
   is refused before the first byte is removed. Each removal is retried once; what still fails is
   returned, so the caller can answer "incomplete" and a repeat call resumes (every step here is
   idempotent: an already-missing path is a success).
5. :func:`finish`: ``content/<p>/.lock`` and the folder, while the caller still holds the company
   lock (so a waiter wakes on a stale file and ``profile_lock`` refuses it, never two holders).

Nothing here takes the company lock: the caller holds it across the steps (``profile_lock`` is an
``flock``, and a second open of the same file in one process would block against itself).
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from .paths import _safe_segment
from .profile_delete_reads import (  # noqa: F401 — re-exported: the writer's public names
    RETENTION_DAYS,
    _Cfg,
    company_name,
    enrolment_block,
    kept_list,
    last_enrolled,
    open_send_batches,
    timers_naming,
    vendor_name,
)
from .profile_delete_spend import keep_spend

log = logging.getLogger(__name__)

__all__ = [
    "DeleteRefused",
    "DeleteUnsafe",
    "SuppressionRetentionFailed",
    "SpendRetentionFailed",
    "LockConflict",
    "Plan",
    "Retention",
    "SpendRetention",
    "FileRemoval",
    "plan",
    "retain_optouts",
    "retain_spend",
    "remove_files",
    "finish",
    "last_enrolled",
    "company_name",
    "vendor_name",
    "timers_naming",
    "enrolment_block",
    "open_send_batches",
    "kept_list",
    "RETENTION_DAYS",
]

#: Folders under ``profiles/`` and ``content/`` that are never a company. Deleting one would remove the
#: workspace's audit history (``_system``), its shared opt-out ledger (``_workspace``) or the starter
#: files every new company is copied from (``_template``).
_NOT_COMPANIES = frozenset({"_system", "_workspace", "_template", ".staging"})


_DETECTED = frozenset({"optout_detected", "optout_unreadable"})
#: The row a DNC add leaves in the company's history when the provider took the address but the local
#: ledger write failed (``agent.dnc_ledger_repair.FAILED_EVENT``; a test holds the two equal). The
#: company's history is the only place that gap is recorded, so a delete keeps its addresses.
LEDGER_WRITE_FAILED_EVENT = "dnc.ledger_write_failed"


class DeleteRefused(RuntimeError):
    """A delete this module will not start. ``code`` is the machine word an adapter maps to its copy."""

    code = "delete-refused"


class DeleteUnsafe(DeleteRefused):
    """A path to remove is a symlink, or resolves outside the root it belongs to. Nothing was removed."""

    code = "delete-unsafe"


class SuppressionRetentionFailed(DeleteRefused):
    """The company's opt-outs could not be proven kept (A1-R13.7). Nothing was removed."""

    code = "suppression-retention-failed"


class SpendRetentionFailed(DeleteRefused):
    """The company's metered spend could not be proven kept (§R2). Nothing was removed."""

    code = "spend-retention-failed"


class LockConflict(RuntimeError):
    """:func:`finish` found a ``.lock`` another caller created while the folder was being removed, and
    kept it. Not a :class:`DeleteRefused` on purpose: the files are already gone, and that caller now
    holds the company, so nothing more may be removed or retried under this caller's lock."""

    code = "lock-conflict"


@dataclass(frozen=True)
class Plan:
    """What a delete would remove from the files, and what stays. ``removes`` counts files by area."""

    removes: dict[str, int]
    keeps: list[dict[str, str]]


@dataclass(frozen=True)
class Retention:
    """What :func:`retain_optouts` put where it outlives the company."""

    retained: int  # opt-out rows verified held after the copy (including ones already held)
    candidates: int  # of those, pending detections that were not yet in any ledger
    destination: str  # "workspace" | the path of the ledger file the operator named
    nothing_to_keep: bool = False


@dataclass(frozen=True)
class SpendRetention:
    """What :func:`retain_spend` found and wrote."""

    rows: int  # readable rows in the company's ledger, every one verified held after the copy
    copied: int  # of those, written by this call (the rest were held already)
    skipped: int = 0  # lines that were not rows (a torn append): counted, never copied


@dataclass
class FileRemoval:
    removed: dict[str, int] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)  # paths still present after a retry

    @property
    def complete(self) -> bool:
        return not self.failed


# ── paths ──────────────────────────────────────────────────────────────────────────────────────


def _refuse_reserved(profile: str) -> str:
    try:
        _safe_segment(profile, "profile")
    except ValueError as exc:
        raise DeleteUnsafe(str(exc)) from exc
    if profile in _NOT_COMPANIES or profile.startswith((".", "_")):
        raise DeleteUnsafe(f"{profile!r} is not a company folder and is never deleted")
    return profile


def _company_paths(profile: str, profiles_root: Path, content_root: Path) -> dict[str, Path]:
    _refuse_reserved(profile)
    return {
        "company": Path(profiles_root) / profile,
        "staged": Path(profiles_root) / ".staging" / profile,
        "content": Path(content_root) / profile,
    }


def _check_confined(paths: dict[str, Path], profiles_root: Path, content_root: Path) -> None:
    """Refuse a path that is a symlink or resolves outside its root. Absent paths are fine (a
    resumed delete finds some already gone)."""
    roots = {
        "company": Path(profiles_root),
        "staged": Path(profiles_root),
        "content": Path(content_root),
    }
    for key, path in paths.items():
        # A root may itself be a link (a laptop's Drive-backed ``content/``, RULES.md): what matters is
        # where it resolves, and that nothing between the root and the company leaves it.
        base = roots[key].resolve()
        parent = path.parent
        if not parent.resolve().is_relative_to(base):
            raise DeleteUnsafe(f"{parent} resolves outside {base}; nothing was removed")
        if path.is_symlink():
            raise DeleteUnsafe(f"{path} is a symlink; nothing was removed")
        if path.exists() and not path.resolve().is_relative_to(base):
            raise DeleteUnsafe(f"{path} resolves outside {base}; nothing was removed")
        if path.exists() and not path.is_dir():
            raise DeleteUnsafe(f"{path} is not a folder; nothing was removed")


def _count_files(path: Path) -> int:
    if not path.is_dir() or path.is_symlink():
        return 0
    return sum(len(files) for _, _, files in os.walk(path, followlinks=False))


def _area(parts: tuple[str, ...]) -> str:
    return "prospect_files" if parts and parts[0] == "prospects" else "working_files"


def _count_content(content: Path) -> dict[str, int]:
    out = {"prospect_files": 0, "working_files": 0}
    if not content.is_dir() or content.is_symlink():
        return out
    for dirpath, _dirs, files in os.walk(content, followlinks=False):
        rel = Path(dirpath).relative_to(content).parts
        out[_area(rel)] += len([f for f in files if not (rel == () and f == ".lock")])
    return out


# ── 1. the plan ────────────────────────────────────────────────────────────────────────────────


def plan(
    profile: str,
    *,
    profiles_root: Path,
    content_root: Path,
    email_tool: str = "your email tool",
    hosted: bool = True,
    keep_profile_folders: bool = False,
) -> Plan:
    """What a delete of ``profile`` would remove from the files, and what stays. Changes nothing.

    ``keep_profile_folders`` is the operator VPS's delete (A1-R21): its ``profiles/`` is a git checkout,
    so only ``content/`` is counted and removed there; the next ``git pull`` removes the rest."""
    paths = _company_paths(profile, profiles_root, content_root)
    _check_confined(paths, profiles_root, content_root)
    removes = {
        "company_files": 0 if keep_profile_folders else _count_files(paths["company"]),
        "staged_files": 0 if keep_profile_folders else _count_files(paths["staged"]),
        **_count_content(paths["content"]),
    }
    return Plan(removes=removes, keeps=kept_list(email_tool, hosted=hosted))


# ── 2. the blocks that read files ──────────────────────────────────────────────────────────────


# ── 3. keep the opt-outs ───────────────────────────────────────────────────────────────────────


def _pending_candidates(profile: str, content_root: Path) -> list[Any]:
    """Opt-out detections not (yet) in any ledger, as rows. Every address the sweep detected or could
    not read is kept (a superset of ``agent.dnc_dispatch.open_candidates``), and so is every address of
    an open ``dnc.ledger_write_failed`` row (a DNC add whose local write failed; re-audit item 7): it errs
    toward not contacting, and a row already held is a no-op for ``record``."""
    from .ledgers import Ledgers
    from .optout_sets import optout_key
    from .suppression import Suppression

    found: dict[str, str] = {}
    for row in Ledgers(_Cfg(Path(content_root)), profile).iter_history():
        if not isinstance(row, dict) or row.get("event") not in (
            *_DETECTED,
            LEDGER_WRITE_FAILED_EVENT,
        ):
            continue
        listed = (
            row.get("addresses")
            if row["event"] == LEDGER_WRITE_FAILED_EVENT
            else [row.get("email")]
        )
        for email in listed if isinstance(listed, list) else ():
            if key := optout_key(email):
                found.setdefault(key, str(row.get("ts", ""))[:10])
    return [
        Suppression(
            email=email, reason="dnc-optout", date=date or datetime.now(UTC).date().isoformat()
        )
        for email, date in sorted(found.items())
    ]


def _company_optouts(profile: str, content_root: Path) -> list[Any]:
    """Every workspace-wide row the company holds, in its ledger and in the old spellings."""
    from . import suppression as sup

    sources = sup._company_sources(profile, Path(content_root))  # noqa: SLF001 — same package
    sup._refuse_outside(Path(content_root) / profile, sources, Path(content_root))  # noqa: SLF001
    rows = [e for src in sources for e in sup._readable_if_any(src)]  # noqa: SLF001
    return [e for e in rows if sup.is_workspace_wide(e.reason)]


def _verify_held(destination: Path | None, entries: list[Any], workspace: bool) -> list[Any]:
    """The entries the destination does not hold, read back from disk. An entry with an address counts
    as held only when that address is: a match on the person alone would let the delete remove the only
    copy of a second address (2026-11-05 audit F3)."""
    from . import suppression as sup

    if workspace:
        held = sup.LedgerIndex(sup._workspace_entries(cast("Path", destination)))  # noqa: SLF001
    else:
        held = sup.load_index(destination)  # type: ignore[arg-type]
    return [e for e in entries if not held.holds(e)]


def retain_optouts(
    profile: str,
    *,
    profiles_root: Path,
    content_root: Path,
    elsewhere: Path | None = None,
) -> Retention:
    """Put the company's opt-outs where they outlive it, and prove it by re-read (A1-R13.7).

    On a hosted workspace (the content root is ``<workspaces root>/<ws>/content``) the rows go to the
    workspace ledger; ``elsewhere`` is ignored. On an operator box there is no workspace ledger, so the
    caller names a ledger file in ``elsewhere``: with rows to keep and no file named, this refuses.
    Opt-out rows and pending detections are both kept; company-scoped rows (a competitor, a customer)
    go with the company (D19).

    Raises :class:`SuppressionRetentionFailed` when a source cannot be read, a write fails, or the
    re-read of the destination does not hold every row. Nothing is removed by this function either way.
    """
    from . import suppression as sup
    from .prospect_paths import suppression_ledger

    _refuse_reserved(profile)
    root = Path(content_root)
    try:
        owned = _company_optouts(profile, root)
        candidates = _pending_candidates(profile, root)
    except (sup.LedgerFormatError, OSError, UnicodeDecodeError, ValueError) as exc:
        raise SuppressionRetentionFailed(
            f"could not read {profile!r}'s opt-outs: {type(exc).__name__}: {exc}"
        ) from exc
    entries = [*owned, *candidates]
    try:
        ws_ledger = sup.workspace_ledger_of(root)
    except (
        sup.LedgerFormatError,
        OSError,
    ) as exc:  # a planted link, or a folder that cannot be read
        raise SuppressionRetentionFailed(
            f"the workspace opt-out ledger is not safe to write: {type(exc).__name__}: {exc}"
        ) from exc
    if not entries:
        return Retention(0, 0, "workspace" if ws_ledger else "", nothing_to_keep=True)
    if ws_ledger is None and elsewhere is None:
        raise SuppressionRetentionFailed(
            f"{len(entries)} opt-out(s) would be lost and this machine has no workspace ledger: "
            "name a ledger file to keep them in"
        )
    label = sup.company_label(Path(profiles_root), profile)
    try:
        if ws_ledger is not None:
            sup.record(
                suppression_ledger(profile, root),
                entries,
                workspace=ws_ledger,
                from_company=label,
                company_live=False,
            )
            missing = _verify_held(ws_ledger, entries, workspace=True)
            where = "workspace"
        else:
            assert elsewhere is not None
            sup.record(Path(elsewhere), entries)
            missing = _verify_held(Path(elsewhere), entries, workspace=False)
            where = str(elsewhere)
    except Exception as exc:  # noqa: BLE001 — any failure to keep an opt-out stops the delete
        raise SuppressionRetentionFailed(
            f"could not keep {profile!r}'s opt-outs: {type(exc).__name__}: {exc}"
        ) from exc
    if missing:
        raise SuppressionRetentionFailed(
            f"{len(missing)} of {len(entries)} opt-out(s) are not in {where} after the copy"
        )
    return Retention(len(entries), len(candidates), where)


# ── 3b. keep the spend ─────────────────────────────────────────────────────────────────────────


def retain_spend(profile: str, *, content_root: Path) -> SpendRetention:
    """Copy the company's ``costs.jsonl`` into ``content/_system/costs.jsonl`` and prove it by re-read.

    The MCP workers write only to ``costs.jsonl`` and the workspace's month-to-date spend sums every
    folder's, so a delete that took the file would lower this month's total and let the same name be
    onboarded again under a cap the spend no longer counts against (§R2). The copy, its idempotence and
    its verification are :mod:`gtm_core.profile_delete_spend`'s.

    Raises :class:`SpendRetentionFailed` when the ledger cannot be read, a write fails, or the re-read
    does not hold every row. Nothing is removed by this function either way.
    """
    _refuse_reserved(profile)
    try:
        rows, copied, skipped = keep_spend(profile, Path(content_root))
    except Exception as exc:  # noqa: BLE001 — any failure to keep the spend stops the delete
        raise SpendRetentionFailed(
            f"could not keep {profile!r}'s spend: {type(exc).__name__}: {exc}"
        ) from exc
    return SpendRetention(rows, copied, skipped)


# ── 4. remove the files ────────────────────────────────────────────────────────────────────────


def _rmtree(path: Path) -> None:
    """The one place a folder is removed (a seam: the live tests make it fail on purpose)."""
    shutil.rmtree(path)


def _remove_once(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        _rmtree(path)


def _remove_with_retry(path: Path, attempts: int = 2) -> bool:
    """Remove ``path`` (a file, link or folder), retrying once. True when it is gone."""
    for attempt in range(attempts):
        try:
            _remove_once(path)
        except FileNotFoundError:
            return True
        except OSError as exc:
            log.warning("could not remove %s (attempt %d): %s", path, attempt + 1, exc)
            continue
        if not path.exists() and not path.is_symlink():
            return True
    return not (path.exists() or path.is_symlink())


def remove_files(
    profile: str,
    *,
    profiles_root: Path,
    content_root: Path,
    on_step: Callable[[str], None] | None = None,
    keep_profile_folders: bool = False,
) -> FileRemoval:
    """Remove the company's live folder, its staged draft and its ``content`` folder (except
    ``.lock``), confined to the roots given.

    Raises :class:`SpendRetentionFailed` before removing anything when the company's spend cannot be
    proven kept (:func:`retain_spend`). Refuses before removing anything when a path is a symlink or resolves outside its root
    (:class:`DeleteUnsafe`). Idempotent: a path already gone is counted as removed, so a repeat call
    after a partial failure resumes. ``on_step`` is called with ``"company"``, ``"staged"`` and
    ``"content"`` just before each is removed (the live tests interrupt a delete there).
    """
    paths = _company_paths(profile, profiles_root, content_root)
    _check_confined(paths, profiles_root, content_root)
    # The callers keep the spend before this (and answer 409 if they cannot); this is the catch-up for
    # a row a worker appended since, and the guarantee for a caller that did not.
    retain_spend(profile, content_root=content_root)
    result = FileRemoval(
        removed={"company_files": 0, "staged_files": 0, "prospect_files": 0, "working_files": 0}
    )
    counts = {
        "company": _count_files(paths["company"]),
        "staged": _count_files(paths["staged"]),
    }
    content = paths["content"]
    content_counts = _count_content(content)
    for step in () if keep_profile_folders else ("company", "staged"):
        if on_step:
            on_step(step)
        if paths[step].exists():
            if _remove_with_retry(paths[step]):
                result.removed[f"{step}_files"] = counts[step]
            else:
                result.failed.append(str(paths[step]))
    if on_step:
        on_step("content")
    if content.is_dir():
        for child in sorted(content.iterdir()):
            if child.name == ".lock":
                continue
            if not _remove_with_retry(child):
                result.failed.append(str(child))
        if not result.failed:
            result.removed.update(content_counts)
    return result


def content_residue(profile: str, *, content_root: Path) -> list[str]:
    """What ``content/<p>/`` still holds besides its ``.lock``, by name. Empty means the folder is clean.

    The company delete checks this after removing the files and before removing the rows: a writer
    that does not take the company lock (the hosted opt-out poll, a late intake) can land a file in
    between, and once the rows are gone a repeat call answers 404, so the residue (third-party PII in
    ``history.jsonl``) could never be removed (2026-11-05 audit F1)."""
    _refuse_reserved(profile)
    folder = Path(content_root) / profile
    if folder.is_symlink():
        raise DeleteUnsafe(f"{folder} is a symlink")
    try:
        return sorted(p.name for p in folder.iterdir() if p.name != ".lock")
    except FileNotFoundError:
        return []


def finish(profile: str, *, content_root: Path) -> bool:
    """Remove ``content/<p>/.lock`` and the folder, while the caller holds the lock. True when the
    folder is gone. A folder that is not empty (something wrote into it meanwhile) is left with its
    ``.lock`` in place, and False says so: the caller reports "incomplete" and a repeat call removes it.

    The ``.lock`` is moved aside, not unlinked: it is the same file, so the caller's ``flock`` still
    holds it, and if ``rmdir`` then fails it is linked back. Unlinked, the next caller would create and
    lock a fresh one while this caller still holds the company: two holders (2026-11-05 audit F5).

    One brief window remains: while ``rmdir`` runs, ``.lock`` is absent, so a new caller of
    ``profile_lock`` can create and lock a fresh one (which is also what makes ``rmdir`` fail). Putting
    the old file back uses ``os.link``, which never replaces, so that caller's file is detected and
    kept, not overwritten; the moved-aside file is dropped and :class:`LockConflict` is raised, so the
    caller reports the delete incomplete and removes nothing more. A ``.<p>.lock.finishing`` left by a crash is swept first: it can
    only be this company's, from an earlier ``finish``, since ``finish`` runs under the company lock."""
    _refuse_reserved(profile)
    folder = Path(content_root) / profile
    if folder.is_symlink():
        raise DeleteUnsafe(f"{folder} is a symlink")
    aside: Path | None = Path(content_root) / f".{profile}.lock.finishing"
    aside.unlink(missing_ok=True)  # a crash between the move and its cleanup left it
    if content_residue(profile, content_root=content_root):
        return False  # visibly not empty: the lock is never moved
    lock = folder / ".lock"
    try:
        os.replace(lock, aside)
    except FileNotFoundError:
        aside = None  # no lock, or no folder: nothing to put back
    try:
        folder.rmdir()
    except FileNotFoundError:
        pass
    except OSError as exc:
        if aside is not None:
            _put_lock_back(aside, lock, profile)  # a file landed after the check
        if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
            return False
        raise
    if aside is not None:
        aside.unlink(missing_ok=True)
    return True


def _put_lock_back(aside: Path, lock: Path, profile: str) -> None:
    """Link the moved-aside ``.lock`` back (the same file, so the caller's ``flock`` still holds it).
    Never overwrites: a ``.lock`` a new caller created meanwhile is kept, the aside file is dropped,
    and :class:`LockConflict` says so."""
    conflict = LockConflict(
        f"content/{profile}/.lock was re-created by another caller while the folder was being removed; kept it"
    )
    try:
        os.link(aside, lock)
    except FileExistsError:
        aside.unlink(missing_ok=True)
        raise conflict from None
    except OSError:
        # A filesystem without hard links (EPERM/ENOTSUP): move it back unless a new lock is there.
        if lock.exists():
            aside.unlink(missing_ok=True)
            raise conflict from None
        os.replace(aside, lock)
        return
    aside.unlink(missing_ok=True)
