"""A DNC add whose local ledger write failed is repaired locally (PRD-075 A1 D-G, audit 7b).

The provider already holds the address, so the add stays *handled*
(:func:`agent.optout_auto_add.outcome_handled`): calling it unhandled would raise a second approval for an
address already on the provider's list. What is missing is the local opt-out ledger row the gates read. The
dispatcher records the gap as a ``dnc.ledger_write_failed`` history row naming the addresses; this module
re-runs :func:`gtm_core.suppression.record_optouts` for every such row that has no
``dnc.ledger_write_repaired`` row yet, and writes one when it succeeds.

**No provider call.** Nothing here reaches a sequencer: it reads history rows and writes the local ledgers,
so the gateless-path fence in CLAUDE.md (``dnc_add``) is not widened.

Where it runs: at the start of every opt-out sweep (:mod:`agent.optout_sweep`, every box) and, on C1, in the
boot opt-out reconcile (``backend.main._reconcile_workspace_optouts``). ``fold_all_workspaces`` covers C1
workspaces only, so on C2/C3 the sweep is the only repair path.

Where the failure row lives: the company's own history when the company is live; the workspace's
``_system`` history when it is not (D29), because the company's history may already be deleted. A ``_system``
row is repaired into the **workspace ledger only** and never recreates the company's folder.

Beside a delete (re-audit item 8): a live company is repaired under its company lock (``LockBusy`` skips it,
the next sweep retries) and only if the caller's liveness test still says live once the lock is held; the
boot pass is handed the database's test by ``backend.main``. A company that is not live, or whose folder has
gone, is repaired into the workspace ledger only. A company **delete** keeps the addresses of its open failure
rows itself (``gtm_core.profile_delete``), because the row lives only in the history the delete removes.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("agent.dnc_ledger_repair")

FAILED_EVENT = "dnc.ledger_write_failed"
REPAIRED_EVENT = "dnc.ledger_write_repaired"
#: The workspace-level history the not-live (D29) failure rows go to.
SYSTEM_PROFILE = "_system"
_NOTE = "mirrored by dnc_add"


def record_failure(
    cfg: Any, ledgers: Any, addresses: list[str], *, company_live: bool, error: str
) -> None:
    """Write the ``dnc.ledger_write_failed`` row for an add whose local write failed. Never raises: the
    dispatcher's own contract is never to raise, and the provider write already succeeded."""
    from agent.ledgers import Ledgers

    row = {
        "event": FAILED_EVENT,
        "skill": "dnc-add",
        "profile": ledgers.profile,
        "addresses": sorted(addresses),
        "company_live": company_live,
        "error": error[:200],
        "failure_id": uuid.uuid4().hex,
    }
    try:
        if company_live:
            ledgers.append_history(row)
        else:
            Ledgers(cfg, SYSTEM_PROFILE).append_history(row)
    except Exception:  # noqa: BLE001 — the add succeeded; the nightly sync still lists it provider-only
        log.exception("dnc_ledger_repair: could not record the failed ledger write")


def _rows(content_root: Path, profile: str) -> list[dict]:
    from agent.ledgers import Ledgers

    if not (Path(content_root) / profile / "history.jsonl").is_file():
        return []
    return [r for r in Ledgers(_Root(content_root), profile).iter_history() if isinstance(r, dict)]


class _Root:
    """The one attribute :class:`agent.ledgers.Ledgers` reads from a config."""

    def __init__(self, content_root: Path) -> None:
        self.content_root = Path(content_root)


def _open(rows: list[dict], done: set[str]) -> list[dict]:
    """Failure rows not yet repaired, with a usable id, a safe profile and at least one address."""
    from gtm_core.paths import _safe_segment

    out: list[dict] = []
    for r in rows:
        if r.get("event") != FAILED_EVENT or r.get("failure_id") in done:
            continue
        addresses = [a for a in r.get("addresses") or [] if isinstance(a, str) and "@" in a]
        try:
            _safe_segment(str(r.get("profile") or ""), "profile")
        except ValueError:
            log.warning("dnc_ledger_repair: a failure row names an unusable profile; skipped")
            continue
        if addresses and isinstance(r.get("failure_id"), str):
            out.append({**r, "addresses": addresses})
    return out


def _repair_one(
    root: Path, row: dict, *, company_live: bool, history: Any, system_history: Any
) -> bool:
    """Re-run the local write for one failure row. No provider call. True when it succeeded."""
    from gtm_core import suppression

    profile = str(row["profile"])
    if company_live and not (root / profile).is_dir():
        # The company went while we were reading: write the workspace ledger and never bring its folder back.
        company_live, history = False, system_history
    entries = [
        suppression.Suppression(email=a, reason="dnc-optout", note=_NOTE) for a in row["addresses"]
    ]
    try:
        result = suppression.record_optouts(
            profile,
            root,
            entries,
            company_live=company_live,
            history=None if company_live else system_history,
            require_company_folder=True,
        )
    except Exception as exc:  # noqa: BLE001 — still failing: the row stays open for the next run
        log.warning(
            "dnc_ledger_repair: repair still failing (%s); retried next run", type(exc).__name__
        )
        return False
    history(
        {
            "event": REPAIRED_EVENT,
            "skill": "dnc-add",
            "profile": profile,
            "repairs": row["failure_id"],
            "addresses": len(entries),
            "rows": result.added + result.upgraded,
            "scope": "company+workspace" if company_live else "workspace",
        }
    )
    return True


def _still_live(profile: str, live_of: Callable[[str], bool] | None) -> bool:
    """The caller's liveness test for ``profile`` (``None``: trust the caller's ``company_live``). A test that
    cannot answer counts as not live: that writes the workspace ledger only and never touches the company."""
    if live_of is None:
        return True
    try:
        return bool(live_of(profile))
    except Exception:  # noqa: BLE001 — cannot tell: stay on the side that touches no company folder
        log.warning(
            "dnc_ledger_repair: could not tell whether %r is live; workspace ledger only", profile
        )
        return False


def _repair_company(
    root: Path,
    profile: str,
    system: Any,
    *,
    company_live: bool,
    live_of: Callable[[str], bool] | None,
) -> int:
    """Repair ``profile``'s open failure rows. A live company is repaired under its company lock (a held
    lock skips it; the next sweep retries) and only when ``live_of`` still says live once the lock is held, so
    a repair beside a delete cannot write a company that is going. Otherwise the workspace ledger only."""
    from agent.ledgers import Ledgers
    from gtm_core.locks import LockBusy, profile_lock

    if not (root / profile / "history.jsonl").is_file():
        return 0
    company = Ledgers(_Root(root), profile)

    def run(live: bool) -> int:
        rows = _rows(root, profile)
        done = {
            str(r.get("repairs"))
            for r in (*_rows(root, SYSTEM_PROFILE), *rows)
            if r.get("event") == REPAIRED_EVENT
        }
        history = company.append_history if live else system.append_history
        return sum(
            _repair_one(
                root,
                row,
                company_live=live,
                history=history,
                system_history=system.append_history,
            )
            for row in _open(rows, done)
            if row["profile"] == profile
        )

    if not company_live:
        return run(False)
    try:
        with profile_lock(root, profile, blocking=False):
            return run(_still_live(profile, live_of))
    except LockBusy:
        log.warning(
            "dnc_ledger_repair: %r is locked by another process; skipped, retried next run", profile
        )
        return 0


def repair_ledger_writes(
    content_root: Path,
    profile: str | None = None,
    *,
    company_live: bool = True,
    live_of: Callable[[str], bool] | None = None,
) -> int:
    """Repair every open failure row in ``profile``'s history (when named) and in the workspace's
    ``_system`` history. Returns the number repaired. Never raises.

    ``company_live=False`` repairs a company row into the workspace ledger only. ``live_of(profile)`` is
    the caller's liveness test (the boot pass passes the database's; ``gtm_core`` and ``agent`` cannot
    import ``backend``): it is asked once the company lock is held, and only when a row is open. A
    ``_system`` row always goes to the workspace ledger only, and is left open on a root with none (C2/C3)."""
    from agent.ledgers import Ledgers
    from gtm_core.suppression import workspace_ledger_of

    root = Path(content_root)
    try:
        system = Ledgers(_Root(root), SYSTEM_PROFILE)
        repaired = 0
        if profile:
            repaired += _repair_company(
                root, profile, system, company_live=company_live, live_of=live_of
            )
        system_rows = _rows(root, SYSTEM_PROFILE)
        done = {str(r.get("repairs")) for r in system_rows if r.get("event") == REPAIRED_EVENT}
        system_open = _open(system_rows, done)
        if system_open and workspace_ledger_of(root) is None:
            log.warning(
                "dnc_ledger_repair: %d _system row(s) need a workspace ledger", len(system_open)
            )
            return repaired
        for row in system_open:
            repaired += _repair_one(
                root,
                row,
                company_live=False,
                history=system.append_history,
                system_history=system.append_history,
            )
        return repaired
    except Exception:  # noqa: BLE001 — a repair must never stop the sweep or boot
        log.exception("dnc_ledger_repair: repair pass failed")
        return 0


def repair_all_workspaces(
    workspaces_root: Path, *, live_of: Callable[[str, str], bool] | None = None
) -> int:
    """:func:`repair_ledger_writes` over every company and the ``_system`` history of every C1 workspace,
    for the boot opt-out reconcile. ``live_of(workspace_id, profile)`` is the database's liveness test,
    passed in by ``backend.main``. Never raises."""
    total = 0
    base = Path(workspaces_root)
    for ws_dir in sorted(base.iterdir()) if base.is_dir() else ():
        content = ws_dir / "content"
        if not content.is_dir():
            continue
        companies = [
            d.name
            for d in sorted(content.iterdir())
            if d.is_dir() and not d.name.startswith((".", "_")) and (d / "history.jsonl").is_file()
        ]
        total += repair_ledger_writes(content)  # the _system rows, once
        bound = None if live_of is None else (lambda p, w=ws_dir.name: live_of(w, p))
        for profile in companies:
            total += repair_ledger_writes(content, profile, live_of=bound)
    return total


def system_history_for(content_root: Path) -> Any:
    """The ``_system`` history writer of the workspace at ``content_root``, for events that belong to no
    company (the boot reconcile's ``suppression.folded``)."""
    from agent.ledgers import Ledgers

    return Ledgers(_Root(content_root), SYSTEM_PROFILE).append_history
