"""Confine a tenant run's file tools and read-only shell to its own workspace (MM9, first layer).

On the multi-tenant backend every workspace's tree lives in the SAME container under
``data/workspaces/<id>/``, and a run's working directory is the shared repo checkout. The permission
policy used to ask only "is this program allowed?", never "where?" — so one tenant's run (or an
instruction smuggled into untrusted research text, §R5) could read or overwrite another's files.

A :class:`Confinement` says where a run may READ (its own content and profile trees, plus the repo's
read-only directories skills legitimately consult) and WRITE (its own content tree only). The policy
decides by where a path RESOLVES — symlinks followed, ``..`` collapsed, ``~`` expanded — never by how it
is spelled. :func:`refusal` is pure; ``None`` confinement (the single-tenant VPS, the cockpit) changes
nothing, which ``tests/agent/test_permissions_golden.py`` pins against a recorded decision set.

**What this is not.** The shell is a denylist: ``agent/shell_paths.py`` refuses executing or sourcing
scripts that resolve inside the tenant's own ``content/`` or ``profiles/`` trees (``WRITABLE_SCRIPT_EXEC``),
refuses inline interpreter evaluation (``perl -e``, ``ruby -e``, ``node -e``/``-p``, ``awk`` ``system(``/``getline``),
and refuses loader/interpreter env injections (``PYTHONPATH``, ``NODE_OPTIONS``, ``BASH_ENV``, ``LD_PRELOAD``).
However, an unmodelled compiled binary that opens a bare filename itself cannot be stopped by path parsing
alone — an OS-level second layer (``GTM_TENANT_LAUNCHER=1``, a per-run operating-system user so the kernel
refuses the open) closes the rest, and until it is enabled on the host SECURITY-SELF-ASSESSMENT §6 item 20
says "partially confined", not closed.

``WebFetch`` is not path-confined; the exfiltration leg is closed by never letting another workspace's
bytes into the run's context in the first place.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from gtm_core.confine import within_any_root

from . import ledger_guard

if TYPE_CHECKING:
    from .denial_log import ConfineDenial

__all__ = [
    "Confinement",
    "check_read",
    "check_write",
    "check_write_tree",
    "denial_record",
    "names_a_link",
    "refusal",
    "resolve",
    "OUTSIDE",
    "prepare_workspace_cwd",
    "UNRESOLVABLE",
    "WRITABLE_SCRIPT_EXEC",
    "RESOURCE_EXHAUSTION",
    "ROLE_PATH_DENIED",
    "ROLE_WRITE_SUBTREES",
]

OUTSIDE = "path_outside_workspace"
UNRESOLVABLE = "path_unresolvable"
WRITABLE_SCRIPT_EXEC = "writable_script_exec_refused"
RESOURCE_EXHAUSTION = "resource_exhaustion_refused"
ROLE_PATH_DENIED = "role_path_denied"

ROLE_WRITE_SUBTREES: dict[str, tuple[str, ...]] = {
    "sales_prospecting": ("accounts", "prospects", "leads", "dossiers", "knowledge-staging"),
    "solution_design": (
        "solutions",
        "architecture",
        "plans",
        "poc",
        "launches",
        "offers",
        "knowledge-staging",
    ),
    "marketing_content": (
        "campaigns",
        "social",
        "editorial",
        "carousels",
        "seo",
        "web-copy",
        "cro",
        "comparisons",
        "teardowns",
        "partnerships",
        "knowledge-staging",
    ),
}

#: PI-R3.2: the only dotfile subtree a role may write under its profile. The former blanket dotfile
#: allowance let a role plant ``.git`` / ``.ssh`` / ``.env`` under its own tree; run artifacts (.runs)
#: are the one legitimate dotfile tree, so it is named explicitly rather than opening all dotfiles.
_ROLE_ALLOWED_DOTFILE_SUBTREES: frozenset[str] = frozenset({".runs"})

#: The repo directories a skill legitimately reads. Strict first: anything else in the checkout is the
#: platform's own code and every other tenant's tree, and is refused until a staging run proves a need.
REPO_READ_DIRS = ("plugin", "packs", "schemas")

# Until 2026-11-15 `.claude` and `CLAUDE.md` were linked here too; a tenant run loads no project settings
# from its tree since PRD-078 TI-R22 (agent/session.py build_agent_options), so nothing read them.


def prepare_workspace_cwd(workspace_id: str, repo_root: Path) -> Path:
    """Make ``data/workspaces/<id>/`` a place a run can WORK IN, and return it.

    A skill's paths are repo-relative (``content/<p>/…``, ``profiles/<p>/…``, ``plugin/…``). Run
    from the repo root they land in the shared checkout, which the confinement refuses — a tenant
    run that could not save a single file (client issue #415). Run from the workspace tree they
    land in that workspace's own content/profiles, and the repo's read-only dirs are reached
    through links that resolve INTO those dirs (the policy follows symlinks, so the read roots do
    not change). Idempotent; never re-points an existing link.
    """
    from gtm_core.paths import workspace_tree

    tree = workspace_tree(workspace_id, repo_root)
    tree.mkdir(parents=True, exist_ok=True)
    repo = Path(repo_root).resolve()
    for name in REPO_READ_DIRS:
        if not (repo / name).exists():
            continue
        target, link = repo / name, tree / name
        try:
            if link.is_symlink() and Path(os.readlink(link)) != target:
                link.unlink()  # a link left by an earlier checkout location: re-point it
            if not link.exists() and not link.is_symlink():
                os.symlink(target, link)
        except (FileExistsError, FileNotFoundError):
            pass  # another run starting in this workspace made (or re-pointed) the link first
    return tree


_READ_TOOLS = frozenset({"Read", "Grep", "Glob", "LS", "NotebookRead"})
_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_PATH_KEYS = ("file_path", "path", "notebook_path")
_GLOB_CHARS = "*?[{"

#: What a tenant may never WRITE even inside its own content tree: the ledgers that audit and bound it
#: (a forged or erased ``denials.jsonl`` hides its own refusals; ``costs.jsonl`` is the spend its caps
#: read) and the reserved ``_system`` profile that holds the onboarding spend the platform meters.
LEDGER = "ledger_write_refused"
# dispatch-intents.jsonl (F4): a tenant that could edit it could forge "never sent" over a real send and
# re-enable a duplicate, or forge "sent" over a failure and silence a legitimate one.
# suppression.csv (PRD-075 A1-R13.9): a tenant that could edit it could erase an opt-out and be sent
# to a person who asked to be left alone; only gtm_core.suppression.record writes it.
# The whole class (the file names, ``_system``/``_workspace``, the fold's siblings) and the questions a
# glob or a folder raise live in ``agent/ledger_guard.py``; PRD-075 A1 Cut 3 (D9) extended them to the
# shell, where ``sed -i`` on a glob, ``mv`` of the folder or ``find -delete`` change a ledger unnamed.
_LEDGER_NAMES = ledger_guard.LEDGER_FILE_NAMES
_RESERVED_PARTS = ledger_guard.RESERVED_DIRS
NOT_FOR_TENANTS = "tool_not_available_to_tenants"
_TENANT_BLOCKED_TOOLS = frozenset({"Monitor"})  # runs a shell command; not parsed, so not offered


@dataclass(frozen=True)
class Confinement:
    """Where one workspace's run may read and write, and the directory relative paths resolve from
    (its own workspace tree, see :func:`prepare_workspace_cwd`)."""

    read_roots: tuple[Path, ...]
    write_roots: tuple[Path, ...]
    cwd: Path
    workspace_id: str | None = None
    role_bundle: str | None = None
    profile_name: str | None = None

    @classmethod
    def for_workspace(
        cls,
        workspace_id: str,
        repo_root: Path,
        *,
        role_bundle: str | None = None,
        profile_name: str | None = None,
    ) -> Confinement:
        """The roots for ``workspace_id``: its own content and profiles trees, the repo's read-only
        directories, and write access to its content tree only."""
        from gtm_core.paths import (
            workspace_content_root,
            workspace_profiles_root,
            workspace_tree,
        )

        content = workspace_content_root(workspace_id, repo_root).resolve()
        profiles = workspace_profiles_root(workspace_id, repo_root).resolve()
        repo = Path(repo_root).resolve()
        repo_dirs = tuple((repo / d).resolve() for d in REPO_READ_DIRS)
        return cls(
            read_roots=(content, profiles, *repo_dirs),
            write_roots=(content,),
            cwd=workspace_tree(workspace_id, repo_root).resolve(),
            workspace_id=workspace_id,
            role_bundle=role_bundle,
            profile_name=profile_name,
        )


def resolve(token: str, cwd: Path) -> Path | None:
    """Where ``token`` lands, symlinks followed, or ``None`` when it cannot be known statically.

    A token the shell would still expand (``$VAR``, a command substitution) has no static answer. A
    glob resolves its fixed PREFIX (everything before the first wildcard) — the wildcard cannot leave
    that directory unless a ``..`` follows it, which is refused outright.
    """
    if not token or "\x00" in token or "$" in token or "`" in token:
        return None
    wild = [token.index(c) for c in _GLOB_CHARS if c in token]
    if wild:
        cut = min(wild)
        if ".." in token[cut:].split("/"):
            return None
        token = token[:cut]
    try:
        p = Path(os.path.expanduser(token))
        if not p.is_absolute():
            p = cwd / p
        return p.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def names_a_link(token: str, cwd: Path) -> bool:
    """Whether a bare word names a link that already exists (PRD-086 audit RT-F1): a program opens it
    and the kernel follows it, so the shell layer resolves it like any written path."""
    try:
        return bool(token) and not token.startswith("-") and (cwd / token).is_symlink()
    except (OSError, ValueError):
        return False


def _check(token: str, roots: tuple[Path, ...], cwd: Path) -> tuple[str, str] | None:
    target = resolve(token, cwd)
    if target is None:
        return (UNRESOLVABLE, token)
    return None if within_any_root(target, roots) else (OUTSIDE, token)


def check_read(token: str, c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """A place a run may READ: inside its own trees or a read-only repo directory."""
    return _check(token, c.read_roots, cwd)


def check_write(token: str, c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """A place a run may WRITE: inside its own content tree, and never one of its audit/spend ledgers."""
    if bad := _check(token, c.write_roots, cwd):
        return bad
    target = resolve(token, cwd)
    if target is not None and ledger_guard.touches_ledger(token, target, cwd):
        return (LEDGER, token)
    if c.role_bundle and c.role_bundle in ROLE_WRITE_SUBTREES and target is not None:
        allowed_subtrees = ROLE_WRITE_SUBTREES[c.role_bundle]
        for root in c.write_roots:
            if within_any_root(target, (root,)):
                try:
                    rel = target.relative_to(root)
                    parts = rel.parts
                    if parts:
                        # PI-R3.2: a role writes only under its OWN profile tree — never another
                        # top-level directory (another tenant's profile, or a stray dotfile tree).
                        if not c.profile_name or parts[0] != c.profile_name or len(parts) < 2:
                            return (ROLE_PATH_DENIED, token)
                        sub = parts[1]
                        # PI-R3.2: dotfile writes are denied except the named run-artifact tree.
                        if sub in allowed_subtrees or sub in _ROLE_ALLOWED_DOTFILE_SUBTREES:
                            break
                        return (ROLE_PATH_DENIED, token)
                except ValueError:
                    pass
    return None


def check_write_tree(
    token: str, c: Confinement, cwd: Path, only: tuple[str, ...] | None = None
) -> tuple[str, str] | None:
    """A place a whole-folder operation (``mv``, ``ln``, ``find -delete``, an archive extraction, a
    recursive copy) may act on: writable like :func:`check_write`, and not a folder that HOLDS a ledger.

    ``only`` is a ``find``'s ``-name`` patterns: a ledger that cannot match them cannot be reached.
    """
    if bad := _check(token, c.write_roots, cwd):
        return bad
    target = resolve(token, cwd)
    if target is not None and ledger_guard.touches_ledger(token, target, cwd, tree=True, only=only):
        return (LEDGER, token)
    return None


def refusal(
    tool_name: str, tool_input: dict[str, object] | None, confine: Confinement
) -> tuple[str, str] | None:
    """``(reason, offending path)`` when this call leaves the workspace, else ``None``. Pure."""
    inp = tool_input if isinstance(tool_input, dict) else {}
    if tool_name in _READ_TOOLS:
        return _read_tool(tool_name, inp, confine)
    if tool_name in _WRITE_TOOLS:
        targets = [str(inp[k]) for k in _PATH_KEYS if isinstance(inp.get(k), str) and inp[k]]
        if not targets:
            return (UNRESOLVABLE, "")
        for t in targets:
            if bad := check_write(t, confine, confine.cwd):
                return bad
        return None
    if tool_name == "Bash":
        from .shell_paths import bash_refusal

        command = str(inp.get("command", ""))
        if confine.workspace_id:  # PRD-086 HS-R2/HS-R3: the hosted rules first, workspace runs only
            from .hosted_shell import hosted_refusal

            if (found := hosted_refusal(command, confine)) is not None:
                return (found.reason, found.construct)
        return bash_refusal(command, confine)
    if tool_name in _TENANT_BLOCKED_TOOLS or _foreign_mcp_server(tool_name):
        return (NOT_FOR_TENANTS, tool_name)
    return None


def _foreign_mcp_server(tool_name: str) -> bool:
    """True for an MCP tool whose server is not one the platform itself starts for a run.

    MM6, widened: a tenant may call only the servers ``agent/mcp_config.py`` hands it, named in the one
    registry that classifies them (``gtm_core.provider_registry.known_servers``). Anything else — Vibe
    Prospecting (one hosted identity for every caller, so a tenant's lookup cannot be told from another's),
    a copy the plugin ships, a server a project's ``.mcp.json`` declares, a connector added by hand — is
    refused. ``--strict-mcp-config`` (agent/session.py) keeps most of these from starting at all; this is
    the same refusal at the call, and it is an ALLOWlist: a server nobody classified is not callable,
    where the base policy would class-allow it.
    """
    if not tool_name.startswith("mcp__"):
        return False
    from gtm_core.provider_registry import known_servers

    server = tool_name[len("mcp__") :].rpartition("__")[0]
    return server not in known_servers()


def denial_record(
    tool_name: str,
    tool_input: dict[str, object] | None,
    confine: Confinement | None,
    allowed_skills: frozenset[str] | None = None,
) -> ConfineDenial | None:
    """A ``ConfineDenial`` when ``confine`` — not the base policy — is what refused this call, else None.

    The record the permission callback hands its ``on_deny`` sink so ``denials.jsonl`` says WHY: the
    reason code, the path, and the workspace. Read only from that type (like ``GateDenial``), so nothing
    the brain wrote can reach the ledger as if the policy had said it.
    """
    if confine is None:
        return None
    from .denial_log import ConfineDenial
    from .permissions import classify_tool

    if classify_tool(tool_name, tool_input, allowed_skills=allowed_skills) == "deny":
        return None
    found = refusal(tool_name, tool_input, confine)
    if found is None:
        return None
    return ConfineDenial(reason=found[0], path=found[1], workspace_id=confine.workspace_id)


def _read_tool(tool: str, inp: dict, c: Confinement) -> tuple[str, str] | None:
    targets = [str(inp[k]) for k in _PATH_KEYS if isinstance(inp.get(k), str) and inp[k]]
    if not targets:
        if tool in ("Read", "NotebookRead"):
            return None  # nothing to read: the tool itself will refuse
        targets = ["."]  # Grep/Glob/LS with no path search the run's cwd: the whole workspace tree
    for t in targets:
        if bad := check_read(t, c, c.cwd):
            return bad
    # A pattern is searched relative to the path, so it must not climb out of it or name its own root.
    for key in ("pattern", "glob") if tool in ("Glob", "Grep") else ():
        pat = inp.get(key)
        if tool == "Grep" and key == "pattern":
            continue  # a regex, not a path
        if isinstance(pat, str) and pat:
            if ".." in pat.split("/"):
                return (OUTSIDE, pat)
            if pat.startswith(("/", "~")) and (bad := check_read(pat, c, c.cwd)):
                return bad
    return None
