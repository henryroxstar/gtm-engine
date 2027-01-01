"""The C1 workspace/company gate loaders and the one symlink refusal rule."""

from __future__ import annotations

import csv
from pathlib import Path

from .index import LedgerIndex
from .model import Suppression, _hash_scope, _norm_domain, email_key
from .read import LedgerFormatError, _read_entries, _scan

__all__ = [
    "WorkspaceLedgerUnreadable",
    "CompanyLedgerUnreadable",
    "WorkspaceLedgerUnsafe",
    "refuse_unsafe_read",
    "refuse_unsafe_workspace_ledger",
    "_is_hosted_root",
    "workspace_ledger_of",
    "_workspace_entries",
    "_company_entries",
    "load_suppression_entries",
    "load_suppression_index",
    "scoped_entries",
    "match_scoped",
    "company_label",
]


class WorkspaceLedgerUnreadable(LedgerFormatError):
    """The C1 workspace ledger exists but cannot be read. A gate refuses rather than read the company
    ledger alone: another company's opt-out would be missing from the answer."""


class CompanyLedgerUnreadable(LedgerFormatError):
    """A company ledger exists but a gate cannot read all of it (a header without ``email``/``reason``,
    a row with values and no key, an unreadable file). A gate refuses rather than read it as empty: the
    unread row may be an opt-out (PRD-075 A1-R13.6)."""


class WorkspaceLedgerUnsafe(WorkspaceLedgerUnreadable):
    """The workspace ledger folder or file is a symlink or resolves outside its workspace's content root.
    Neither written nor read: a planted link would send one workspace's opt-outs (its PII) into another's.
    A subclass of :class:`WorkspaceLedgerUnreadable`, so every gate that refuses on that refuses here.
    Also raised for the two other files an MCP tool answers a workspace from (PRD-081 GE-R21): the company
    ledger ``check_suppression`` reads and the history ledger ``radar_check`` scans. The MCP container
    mounts every workspace, so a link planted at either would answer from another workspace's tree."""


def refuse_unsafe_read(content_root: Path, path: Path, *, what: str) -> Path:
    """Return ``path``, or raise :class:`WorkspaceLedgerUnsafe` when its folder or the file is a symlink or
    resolves outside ``content_root``. ``what`` names the file in the message (``"the company ledger"``).
    The one symlink rule for every file a workspace is answered from; the test is on the path as given,
    so a link at any ancestor that leaves the root is caught by resolution, a link at the file or its
    folder by ``is_symlink`` even when it points back inside."""
    base = Path(content_root).resolve()
    for p in (path.parent, path):
        try:
            unsafe = p.is_symlink() or not p.resolve().is_relative_to(base)
        except OSError as exc:  # cannot even look: refuse, as for a ledger that cannot be read
            raise WorkspaceLedgerUnreadable(f"{p}: {type(exc).__name__}: {exc}") from exc
        if unsafe:
            raise WorkspaceLedgerUnsafe(
                f"{p} is a symlink or resolves outside {base}; {what} is neither written "
                "nor read. Replace it with a plain folder and file."
            )
    return path


def refuse_unsafe_workspace_ledger(content_root: Path, ledger: Path) -> Path:
    """Return ``ledger`` (``<content_root>/_workspace/suppression.csv``), or raise
    :class:`WorkspaceLedgerUnsafe` when its folder or the file is a symlink or resolves outside
    ``content_root``. Called by :func:`gtm_core.prospect_paths.workspace_suppression_ledger`, so every
    workspace-ledger write, fold and read passes through it. The rule itself is :func:`refuse_unsafe_read`."""
    return refuse_unsafe_read(content_root, ledger, what="the workspace ledger")


def _is_hosted_root(root: Path) -> bool:
    """Whether ``root`` is a hosted (C1) workspace's content root, decided so that a process whose
    ``GTM_WORKSPACES_ROOT`` differs from the server's still fails closed. Either of:

    - it holds the reserved ``_workspace`` entry (a folder, a file or a link): a workspace ledger may hold
      another company's opt-out, and ``_workspace`` can never be a company slug, so no C2/C3 root has it;
    - :func:`gtm_core.paths.workspace_of` names its workspace — this process's own
      ``GTM_WORKSPACES_ROOT``, or the server's ``<…>/workspaces/<uuid>/content`` shape, which covers a
      fresh workspace whose first opt-out has not created ``_workspace`` yet. The UUID check there is what
      keeps a laptop repo at ``~/workspaces/<repo>/content`` from reading as hosted, and that question has
      one home because ``gtm_core.ledger_verify`` asks it too (D7).

    The marker is checked on the path as given (``..`` folded) BEFORE anything is resolved, as is the
    shape: a ``content`` that is a link to a folder with another name is still hosted (red team F5)."""
    from ..paths import workspace_of
    from ..prospect_paths import WORKSPACE_DIRNAME

    marker = root / WORKSPACE_DIRNAME
    try:
        if marker.is_symlink() or marker.exists():
            return True
    except OSError as exc:  # cannot even look: refuse, as for a ledger that cannot be read
        raise WorkspaceLedgerUnreadable(f"{marker}: {type(exc).__name__}: {exc}") from exc
    return workspace_of(root) is not None


def workspace_ledger_of(content_root: Path) -> Path | None:
    """The workspace ledger for ``content_root`` when it is a hosted (C1) workspace's content root, else
    ``None`` (C2/C3). Hosted is decided by :func:`_is_hosted_root`, never by this process's environment
    alone. Raises :class:`WorkspaceLedgerUnsafe` for a planted link."""
    from ..prospect_paths import workspace_suppression_ledger

    root = Path(content_root)
    return workspace_suppression_ledger(root) if _is_hosted_root(root) else None


def _workspace_entries(path: Path) -> list[Suppression]:
    """Every row of a workspace ledger. Absent is empty; present and unreadable refuses."""
    try:
        path.stat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise WorkspaceLedgerUnreadable(f"{path}: {type(exc).__name__}: {exc}") from exc
    try:
        scan = _scan(path)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise WorkspaceLedgerUnreadable(f"{path}: {type(exc).__name__}: {exc}") from exc
    if not scan.header_ok:
        raise WorkspaceLedgerUnreadable(f"{path}: the header has no `email` column")
    if scan.unparsed:
        # A row no key can match may still be someone's opt-out: refuse, as for an unreadable file.
        raise WorkspaceLedgerUnreadable(f"{path}: {scan.unparsed} row(s) have no usable key")
    return scan.entries


def _company_entries(path: Path) -> list[Suppression]:
    """Every row of a company ledger, for a gate. Absent is empty; present and not fully readable raises
    :class:`CompanyLedgerUnreadable` (the mirror of :func:`_workspace_entries`)."""
    try:
        path.stat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise CompanyLedgerUnreadable(f"{path}: {type(exc).__name__}: {exc}") from exc
    try:
        scan = _scan(path)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise CompanyLedgerUnreadable(f"{path}: {type(exc).__name__}: {exc}") from exc
    if not scan.header_ok:
        raise CompanyLedgerUnreadable(f"{path}: the header lacks an `email` or `reason` column")
    if scan.unparsed:
        raise CompanyLedgerUnreadable(f"{path}: {scan.unparsed} row(s) have no usable key")
    return scan.entries


def load_suppression_entries(
    profile: str, content_root: Path | None = None, *, own_only: bool = False
) -> list[Suppression]:
    """Every exclusion a gate for ``profile`` must honour (PRD-075 A1-R13.6): the workspace ledger's rows
    (C1 only) first, then the company's. Raises :class:`WorkspaceLedgerUnreadable` on C1 rather than
    return the company rows alone, and :class:`CompanyLedgerUnreadable` (both :class:`LedgerFormatError`)
    rather than read a company ledger it cannot read in full as empty.

    ``own_only`` returns the company's rows alone. It is for accounting, never for excluding: the wave
    gate's count of this company's own identifiable opt-outs (``wave_gate.optout_reconciliation``)."""
    from ..paths import resolve_content_root
    from ..prospect_paths import suppression_ledger

    root = Path(content_root) if content_root is not None else resolve_content_root()
    ws = None if own_only else workspace_ledger_of(root)
    shared = _workspace_entries(ws) if ws is not None else []
    return [*shared, *_company_entries(suppression_ledger(profile, root))]


def load_suppression_index(profile: str, content_root: Path | None = None) -> LedgerIndex:
    """The one gate loader: company ∪ workspace on C1, the company ledger on C2/C3.

    Workspace rows are indexed first, so a person held by both resolves to the workspace-wide row.
    """
    from ..paths import resolve_content_root

    root = Path(content_root) if content_root is not None else resolve_content_root()
    return LedgerIndex(load_suppression_entries(profile, root), scope=_hash_scope(root))


def scoped_entries(
    profile: str, content_root: Path, *, workspace: Path | None
) -> list[tuple[str, Suppression]]:
    """One ``(scope, entry)`` per address for a listing: ``"workspace"`` rows win over the company's own.

    ``workspace`` is the workspace ledger, passed by a caller that knows it is on C1 (or ``None``)."""
    from ..prospect_paths import suppression_ledger

    pairs = [("workspace", e) for e in (_workspace_entries(workspace) if workspace else [])]
    pairs += [("company", e) for e in _read_entries(suppression_ledger(profile, content_root))]
    seen: set[str] = set()
    out: list[tuple[str, Suppression]] = []
    for scope, entry in pairs:
        hashed = entry.email_hash or entry.person_hash
        key = (
            email_key(entry.email)
            or entry.person
            or hashed
            or f"d:{_norm_domain(entry.company_domain)}"
        )
        if key not in seen:
            seen.add(key)
            out.append((scope, entry))
    return out


def match_scoped(
    row: dict[str, str], content_root: Path, profile: str | None = None
) -> tuple[str, Suppression] | None:
    """``(scope, entry)`` for the ledger row covering ``row`` on a hosted workspace: the workspace ledger
    first (``"workspace"``), then ``profile``'s own ledger when one is named (``"company"``). For readers
    outside the gates, such as MCP ``check_suppression`` (PRD-075 A1-R13.6). Both ledgers pass
    :func:`refuse_unsafe_read` (PRD-081 GE-R21): the MCP mount holds every workspace, so a link planted
    at the company ledger would answer from another workspace's opt-outs; it raises instead."""
    from ..paths import safe_segment
    from ..prospect_paths import suppression_ledger, workspace_suppression_ledger

    root = Path(content_root)
    scope = _hash_scope(root)
    shared = _workspace_entries(workspace_suppression_ledger(root))
    if hit := LedgerIndex(shared, scope=scope).match(row):
        return "workspace", hit
    if profile:
        ledger = suppression_ledger(safe_segment(profile, "profile"), root)
        refuse_unsafe_read(root, ledger, what="the company ledger")
        if hit := LedgerIndex(_company_entries(ledger), scope=scope).match(row):
            return "company", hit
    return None


def company_label(profiles_root: Path | None, profile: str) -> str:
    """The company's display name for a workspace row's ``from_company``: ``brand_name`` in a fenced
    config block of its ``PROFILE.md``, else the slug. Never raises: a missing name must not stop an
    opt-out being recorded."""
    import re

    if profiles_root is not None:
        try:
            text = (Path(profiles_root) / profile / "PROFILE.md").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
        # Only inside PROFILE.md's fenced config blocks (its front matter), never a prose line. A file
        # with no fenced block at all is a bare ``key: value`` file, all of it config.
        blocks = re.findall(r"^```[^\n]*\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
        config = "\n".join(blocks) if blocks else text
        m = re.search(r"^\s*brand_name:\s*(?P<v>[^#\n]+?)\s*(?:#.*)?$", config, re.MULTILINE)
        if m and not m.group("v").startswith("<"):
            return m.group("v").strip().strip("\"'")
    return profile
