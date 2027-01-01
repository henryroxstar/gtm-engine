"""Path resolution for gtm_core — stdlib-only, env-overridable.

The content and profiles roots can be overridden via environment variables so the
same code runs on the VPS (defaults to repo-relative paths) and locally (operator
sets GTM_CONTENT_ROOT / GTM_PROFILES_ROOT to a home directory path).

  GTM_CONTENT_ROOT   — absolute path to the content/ state tree (default: <repo>/content)
  GTM_PROFILES_ROOT  — absolute path to profiles/ (default: <repo>/profiles)

One path here is deliberately NOT env-overridable: the GDPR erasure log
(:func:`resolve_erasure_log`), because it is the witness an erasure is verified against and must sit
outside the restore set (``GE-R11``).

PathConfig is the minimal config duck-type consumed by gtm_core.ledger_cli and
gtm_core.radar. agent.config.Config is a strict superset — any code that accepts
PathConfig also accepts Config.
"""

from __future__ import annotations

import errno
import logging
import os
import stat
import struct
import uuid
from dataclasses import dataclass
from pathlib import Path


def find_repo_root() -> Path:
    """Parent of the gtm_core/ package directory = repo root.

    Public because callers outside gtm_core need it: ``backend/services/runs/executor.py`` and
    ``backend/services/team_bundles.py`` both already imported this exact name, and it did not
    exist — every call raised ``ImportError`` at runtime (see tests/unit/test_paths_public_api.py).
    """
    return Path(__file__).resolve().parents[1]


def _repo_root_default() -> Path:
    """The in-package alias. One implementation, two names — never a second copy."""
    return find_repo_root()


def clean_env_var(var_name: str) -> str | None:
    """Return stripped os.getenv(var_name), or None if unset, blank, or an unexpanded placeholder."""
    val = os.getenv(var_name)
    if not val:
        return None
    val = val.strip().strip("\"'")
    if not val or val.startswith("$") or (val.startswith("%") and val.endswith("%")):
        return None
    return val


_clean_env_path = clean_env_var


def resolve_content_root(repo_root: Path | None = None) -> Path:
    """Return the content root, honouring GTM_CONTENT_ROOT env override."""
    override = clean_env_var("GTM_CONTENT_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return (_repo_root_default() if repo_root is None else repo_root).resolve() / "content"


def resolve_profiles_root(repo_root: Path | None = None) -> Path:
    """Return the profiles root, honouring GTM_PROFILES_ROOT env override."""
    override = clean_env_var("GTM_PROFILES_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return (_repo_root_default() if repo_root is None else repo_root).resolve() / "profiles"


def template_knowledge_dir(repo_root: Path | None = None) -> Path:
    """The ``_template`` knowledge starters new companies are built from.

    The hosted image carries them at ``scaffold/``, outside the ``profiles`` volume: Docker fills a
    named volume from the image only while it is empty, so the copy under ``profiles/`` stays at the
    first deploy's version (#1079). A checkout has no ``scaffold/`` and reads the tree itself.
    """
    root = (_repo_root_default() if repo_root is None else repo_root).resolve()
    shipped = root / "scaffold" / "_template" / "knowledge"
    return shipped if shipped.is_dir() else root / "profiles" / "_template" / "knowledge"


def resolve_workspaces_root(repo_root: Path | None = None) -> Path:
    """Base dir for per-workspace, isolated ``{profiles,content}`` trees (the
    multi-tenant backend). Honours ``GTM_WORKSPACES_ROOT``; defaults to
    ``<repo>/data/workspaces``.

    The single-tenant VPS/cockpit path does NOT use this — it keeps the shared
    ``GTM_CONTENT_ROOT`` / ``GTM_PROFILES_ROOT``. Only the backend binds a run to
    one workspace's subtree here so a tenant can never read another's files.
    """
    override = clean_env_var("GTM_WORKSPACES_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    base = (_repo_root_default() if repo_root is None else repo_root).resolve()
    return base / "data" / "workspaces"


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except (AttributeError, TypeError, ValueError):
        return False
    return True


def workspace_of(content_root: Path) -> str | None:
    """The workspace id when ``content_root`` is a hosted workspace's content root, else ``None``.

    One home for "is this a hosted (C1) workspace tree?". Three callers ask it, each for a
    tenant-boundary decision: :func:`gtm_core.suppression._is_hosted_root` (whether a gate must also
    read another company's opt-outs), ``gtm_core.ledger_verify`` (which workspace an erasure must
    be recorded for, and which tree a restore brings back) and, through :func:`inside_workspace`,
    :func:`gtm_core.email_compliance.one_click_required` (whether a tenant's sequence must carry the
    one-click unsubscribe header — always, for a hosted tenant). Hosted means
    ``<workspaces_root>/<workspace_id>/content``, decided so that a process whose
    ``GTM_WORKSPACES_ROOT`` differs from the server's still fails closed. Either:

    - the holder's parent is this process's :func:`resolve_workspaces_root`; or
    - it has the server's shape, ``<...>/workspaces/<uuid>/content``. The UUID check is what keeps a
      single-tenant checkout at ``~/workspaces/<repo>/content`` from reading as hosted: ``<repo>`` is
      not a workspace, and treating it as one is a live defect in both callers.

    The shape is checked on the path as given (``..`` folded) BEFORE anything is resolved, then on
    the resolved path: a ``content`` that is a link to a folder with another name is still hosted
    (red team F5). Never raises — a path it cannot read as hosted is simply not hosted.
    """
    root = Path(content_root)
    for shape in (Path(os.path.normpath(root.absolute())), root.resolve()):
        if shape.name != "content":
            continue
        holder = shape.parent
        if holder.parent.name == "workspaces" and _is_uuid(holder.name):
            return holder.name
        if holder.parent == resolve_workspaces_root().resolve():
            return holder.name
    return None


def inside_workspace(path: Path) -> str | None:
    """The workspace id when ``path`` is anywhere inside a hosted workspace tree, else ``None``.

    :func:`workspace_of` answers for a content root of the exact hosted shape. A check a hosted run
    could dodge by pointing ``GTM_CONTENT_ROOT`` at a folder below its content root, or anywhere else
    in the workspace tree it may write, asks this instead: is the path, or any parent of it, a
    workspace folder — that is, does :func:`workspace_of` read ``<that folder>/content`` as hosted?
    Asking ``workspace_of`` keeps one home for the rule. Both readings of the path are tried (as
    given with ``..`` folded, then resolved). Never raises — a path it cannot read as inside a
    workspace is simply not inside one.
    """
    raw = Path(path)
    try:
        shapes = (Path(os.path.normpath(raw.absolute())), raw.resolve())
    except (OSError, RuntimeError, ValueError):
        return None
    for shape in shapes:
        for node in (shape, *shape.parents):
            try:
                found = workspace_of(node / "content")
            except (OSError, RuntimeError, ValueError):
                found = None
            if found is not None:
                return found
    return None


def resolve_erasure_log_root(repo_root: Path | None = None) -> Path:
    """Base dir for the GDPR erasure logs: ``<repo>/data/erasure``, one directory per workspace.

    Deliberately NOT under ``resolve_content_root()`` or ``resolve_workspaces_root()``, and
    deliberately not env-overridable: ``GE-R11`` needs the log kept **outside the restore set** (the
    nightly backup covers the database and the ``workspaces`` volume), and the log is the independent
    witness ``gtm_core.ledger_redaction`` checks a recorded redaction against, so a path a tenant or
    environment could redirect would be no witness at all. A hosted deployment mounts this directory
    itself; the erasure writer (``GE-R3``) creates it.
    """
    return (_repo_root_default() if repo_root is None else repo_root).resolve() / "data" / "erasure"


def resolve_erasure_log(workspace_id: str, repo_root: Path | None = None) -> Path:
    """This workspace's erasure log: ``<erasure_log_root>/<workspace_id>/erasure-log.jsonl``.

    ``workspace_id`` is guarded as a bare path segment, like every other workspace-scoped path here:
    one workspace's erasures must never be readable as another's witness.
    """
    root = resolve_erasure_log_root(repo_root)
    return root / _safe_segment(workspace_id, "workspace_id") / "erasure-log.jsonl"


def workspace_tree(workspace_id: str, repo_root: Path | None = None) -> Path:
    """Isolated filesystem root for one workspace: ``<workspaces_root>/<workspace_id>``.

    ``workspace_id`` is guarded as a bare path segment (no separators, ``..`` or
    NUL) — it is a server-issued UUID, never free-form tenant input, but the guard
    is the tenant-boundary backstop.
    """
    return resolve_workspaces_root(repo_root) / _safe_segment(workspace_id, "workspace_id")


#: A default POSIX ACL with no named entries: owner rwx, group nothing, other nothing, in the kernel's xattr
#: layout (version 2, then tag/perm/id entries, the same layout ``put_acl`` in ``gtm_launch.c`` writes).
_OWNER_ONLY_DEFAULT_ACL = struct.pack("<I", 2) + b"".join(
    struct.pack("<HHI", tag, perm, 0xFFFFFFFF)
    for tag, perm in ((0x01, 7), (0x04, 0), (0x20, 0))  # USER_OBJ, GROUP_OBJ, OTHER
)


def close_workspaces_root(root: Path) -> None:
    """Make every workspace tree under ``root`` owner-only from the moment it exists (P2-5).

    The root is traverse-only (``0711``), so a tree's own top directory is the only thing between one
    workspace's run and another's files. Many backend paths ``mkdir(parents=True)`` under a workspace and
    any of them may be the one that creates its tree, at the backend's umask (``755``); the launcher only
    hands a tree to its identity at its first run. A default ACL on the root replaces the umask for what
    is created directly below it, so whichever path makes a tree, the kernel makes it ``700`` (and what
    is made inside it ``700``/``600``). ``--provision`` later rewrites every entry's ACLs, so the hand-over
    is unchanged. A tree made before this was set, still the backend's and so never provisioned, is closed
    here too, unless it carries an access ACL: the launcher writes one on a tree's top directory first and
    hands the directory over last, so a backend-owned tree with an ACL is being provisioned right now, and
    a chmod would set its mask to nothing for good. Writes nothing new: no path here creates a tree, so a
    deleted one stays deleted.

    On Linux a filesystem without ACLs raises ``OSError``, and the boot refuses (provisioning needs ACLs too).
    Off Linux there is no POSIX ACL to set and no launcher to run (it is Linux-only), so no hosted stack can
    be there: the ACL is skipped with a warning and only the existing trees are closed. Raising there would
    refuse every hardened boot on a laptop and protect nothing.
    """
    if hasattr(os, "setxattr"):
        os.setxattr(root, "system.posix_acl_default", _OWNER_ONLY_DEFAULT_ACL)
    else:
        logging.getLogger(__name__).warning(
            "no POSIX ACLs on this platform: new workspace trees under %s are not made private",
            root,
        )
    me = os.getuid()
    for entry in root.iterdir():
        try:
            st = entry.lstat()
            if not (stat.S_ISDIR(st.st_mode) and st.st_uid == me and st.st_mode & 0o077):
                continue
            if _has_access_acl(entry):
                continue
            os.chmod(entry, stat.S_IMODE(st.st_mode) & 0o700)
        except FileNotFoundError:  # a workspace deleted while this walks the root
            continue


def _has_access_acl(path: Path) -> bool:
    """Whether ``path`` carries an access ACL beyond its mode bits (a minimal one is folded into the mode)."""
    if not hasattr(os, "getxattr"):
        return False
    try:
        os.getxattr(path, "system.posix_acl_access", follow_symlinks=False)
    except OSError as exc:
        if exc.errno in (errno.ENODATA, errno.ENOTSUP):
            return False
        raise
    return True


def workspace_profiles_root(workspace_id: str, repo_root: Path | None = None) -> Path:
    """This workspace's isolated profiles/ tree (brand/ICP/knowledge)."""
    return workspace_tree(workspace_id, repo_root) / "profiles"


def workspace_content_root(workspace_id: str, repo_root: Path | None = None) -> Path:
    """This workspace's isolated content/ state tree (ledgers, accounts, outputs)."""
    return workspace_tree(workspace_id, repo_root) / "content"


#: 2 GiB — the workspace byte budget's code default, matching ``deploy/docker-compose.yml``.
DEFAULT_MAX_WORKSPACE_BYTES = 2 * 1024 * 1024 * 1024


def max_workspace_bytes() -> int:
    """The workspace byte budget (``GTM_MAX_WORKSPACE_BYTES``).

    Read here, not at a call site, because ``backend``'s direct-env-read budget is full
    (``tests/lint/test_env_read_ratchet.py``) and one name has to have one home. Two callers answer
    from it: a tenant run refuses to START over the budget (``agent/tenant_identity.py`` TI-R16), and
    the GDPR Art. 20 archive answers ``413 export_archive_too_large`` over it (PRD-106 ``PC-R6``) —
    an HTTP status cannot be changed once the first byte of the tar is on the wire, so the archive
    has to know the budget before it opens the stream. An unparseable value falls back to the
    default rather than refusing every export.
    """
    raw = os.getenv("GTM_MAX_WORKSPACE_BYTES")
    try:
        return int(raw) if raw else DEFAULT_MAX_WORKSPACE_BYTES
    except ValueError:
        return DEFAULT_MAX_WORKSPACE_BYTES


def _safe_segment(value: str, label: str) -> str:
    """Reject path segments that could escape the profile directory.

    Knowledge filenames and product slugs flow in from PROFILE.md and skill
    arguments. The tenant boundary (CLAUDE.md) makes directory traversal the
    highest-risk error, so a segment must be a bare name — no separators, no
    ``..``, no NUL, and no unexpanded environment variable placeholders. Raises
    ValueError otherwise.
    """
    if (
        not value
        or "/" in value
        or "\\" in value
        or "\x00" in value
        or value in (".", "..")
        or value.startswith("$")
        or (value.startswith("%") and value.endswith("%"))
        # The hosted workspace's shared opt-out folder (PRD-075 A1-R13.4) is never a tenant segment.
        or value == "_workspace"
    ):
        raise ValueError(f"unsafe {label}: {value!r}")
    return value


#: Public alias: this segment guard is used across modules, so it carries a public name for
#: those callers; the underscore spelling stays for the callers that already import it.
safe_segment = _safe_segment


#: Directory under a profile that holds temporary, run-scoped targeting overlays.
#: One subdirectory per experiment; see :mod:`gtm_core.experiments`.
EXPERIMENTS_DIRNAME = "experiments"


def resolve_knowledge_file(
    profiles_root: Path,
    profile: str,
    filename: str,
    product: str | None = None,
    overlay: str | None = None,
) -> Path:
    """Resolve a profile knowledge file, honouring overlay- and product-level overrides.

    Resolution order (first existing file wins):
      1. ``profiles/<profile>/experiments/<overlay>/<filename>`` — a temporary,
         run-scoped experiment. Most specific, so it wins outright.
      2. ``profiles/<profile>/products/<product>/<filename>`` — if ``product`` is
         given AND that file exists (the product overrides the profile default).
      3. ``profiles/<profile>/knowledge/<filename>`` — the profile-level fallback,
         returned whether or not it exists so callers get a stable path to read
         or to report as missing.

    Pass ``product`` only when the run is bound to a specific product (e.g.
    Product A vs. Product B, which have different ICPs and scan configs). Omit
    it for profiles whose products share one knowledge pack — those always resolve
    to the profile level, so no per-product files are needed.

    Pass ``overlay`` only when the operator explicitly asked for that experiment.
    It is deliberately an argument and never an environment variable: an experiment
    that could be bound ambiently would outlive the run that asked for it, and a
    week of work would quietly be done against targeting nobody chose that morning.
    **This function does not validate the overlay** — it is a path resolver. Whether
    the experiment exists, has expired, or contains a file it may not override is
    decided once at admission by :func:`gtm_core.experiments.admit`, before any
    model call; resolving is what happens afterwards.

    This is the single source of truth for the overlay→product→profile fallback;
    skills reach it via ``python -m gtm_core.resolve_knowledge`` and Python callers
    import it directly.
    """
    prof_seg = _safe_segment(profile, "profile")
    if (
        prof_seg == "template"
        and not (profiles_root / prof_seg).is_dir()
        and (profiles_root / "_template").is_dir()
    ):
        prof_seg = "_template"
    base = profiles_root / prof_seg
    name = _safe_segment(filename, "filename")
    if overlay is not None:
        staged = base / EXPERIMENTS_DIRNAME / _safe_segment(overlay, "overlay") / name
        if staged.is_file():
            return staged
    if product is not None:
        candidate = base / "products" / _safe_segment(product, "product") / name
        if candidate.is_file():
            return candidate
    return base / "knowledge" / name


def resolve_role_rubric(
    profiles_root: Path,
    profile: str,
    role: str,
    product: str | None = None,
    overlay: str | None = None,
) -> Path:
    """Resolve compiled rubric_<role>.toml path for a profile."""
    return resolve_knowledge_file(
        profiles_root, profile, f"rubric_{role}.toml", product=product, overlay=overlay
    )


@dataclass(frozen=True)
class PathConfig:
    """Minimal config duck-type for gtm_core CLI tools (ledger_cli, radar).

    Contains only the path/profile fields needed by stdlib-only modules.
    agent.config.Config is a superset of this contract and is accepted wherever
    PathConfig is documented.
    """

    content_root: Path
    profiles_root: Path
    default_profile: str

    @classmethod
    def from_env(cls, repo_root: Path | None = None) -> PathConfig:
        """Build from environment, honouring GTM_CONTENT_ROOT / GTM_PROFILES_ROOT."""
        root = None if repo_root is None else repo_root.resolve()
        c_root = resolve_content_root(root)
        p_root = resolve_profiles_root(root)
        from gtm_core.active_profile import read_active_marker

        marker_profile = read_active_marker(c_root, p_root)
        return cls(
            content_root=c_root,
            profiles_root=p_root,
            default_profile=_clean_env_path("ACTIVE_PROFILE")
            or _clean_env_path("GTM_PROFILE")
            or marker_profile
            or "template",
        )


def resolve_vfs(
    workspace_id: str | None = None,
    profile: str | None = None,
    backend: str = "local",
    repo_root: Path | None = None,
):
    """Return a VFS instance scoped to the workspace or content root.

    Honours GTM_VFS_BACKEND env var (default: "local").
    """
    from gtm_core.vfs import get_vfs

    env_backend = clean_env_var("GTM_VFS_BACKEND") or backend
    if workspace_id:
        root = workspace_content_root(workspace_id, repo_root)
        prefix = f"workspaces/{workspace_id}"
    else:
        root = resolve_content_root(repo_root)
        prefix = f"profiles/{profile}" if profile else "content"

    return get_vfs(root=root, backend=env_backend, prefix=prefix)


if __name__ == "__main__":
    # `python -m gtm_core.paths` prints the resolved content root. Skills need this at runtime
    # (the GTM_CONTENT_ROOT override makes it non-static), and `python -c "..."` is denied by the
    # least-privilege policy as raw code exec — so this module entry point is the approved route.
    print(resolve_content_root())
