"""Archive and shared root helpers for recursive secret-reading checks (PRD-112 R1c).

Split out of ``agent/permissions/recursive_reads.py`` to keep both modules concise and readable
(§R10). Pure text-only policy: never touches the filesystem, never spawns a subprocess.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re

from .secret_paths import is_secret_path_or_glob

__all__ = [
    "SECRET_ROOTS",
    "_check_tar",
    "_check_zip",
    "_excludes_env",
    "_first_secret_root",
    "_is_cwd_only_root",
    "_is_secret_root",
    "_matches_secret_leaf",
    "_normalise_root",
    "_rg_ag_secret_root",
    "_split_find_roots",
]

#: Closed set of literal root names that can expose repo-root or home secret files (R1c).
SECRET_ROOTS: frozenset[str] = frozenset(
    {".", "..", "/", "~", "~+", "~-", "$HOME", "${HOME}", "$PWD", "${PWD}", "deploy"}
)

#: Leaf filenames of multi-component secret paths (e.g. ``~/.aws/credentials``, ``~/.kube/config``,
#: ``~/.config/gh/hosts.yml``, ``~/.docker/config.json``, ``/proc/self/environ``) that must never
#: qualify as a safe ``find -name`` or ``zip -R`` exemption over a secret root.
_SECRET_LEAF_BASENAMES: tuple[str, ...] = (
    "credentials",
    "config",
    "known_hosts",
    "hosts.yml",
    "config.json",
    "config.yaml",
    "environ",
)

_ZIP_VALUE_FLAGS: frozenset[str] = frozenset("-x -i -b -t -tt -n -P --exclude".split())
_TAR_VALUE_FLAGS: frozenset[str] = frozenset(
    "-f -C -T -X --file --directory --exclude --exclude-from --files-from".split()
)


def _normalise_root(root: str) -> str:
    """Normalise a root path textually without touching the filesystem."""
    r = root.strip()
    if not r:
        return "."
    if r in SECRET_ROOTS or r.startswith(
        ("~/", "~+/", "~-/", "$HOME/", "${HOME}/", "$PWD/", "${PWD}/")
    ):
        return r.rstrip("/") or "/"
    norm = posixpath.normpath(r)
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    return norm


def _is_cwd_only_root(root: str) -> bool:
    """True only when ``root`` refers strictly to the current repo working directory (``.``)."""
    return _normalise_root(root) == "."


def _is_secret_root(root: str, *, confined: bool = False) -> bool:
    """True when ``root`` is in :data:`SECRET_ROOTS`, normalises to one, is absolute, or points
    into home/parent/deploy.

    When ``confined=True`` (a workspace-confined hosted run), ``path_confinement.refusal`` validates
    every absolute path against ``confine.read_roots`` immediately after the base classifier, so an
    absolute path inside the workspace's own content tree is judged there rather than blanket-denied.
    """
    r = root.strip()
    if not r:
        return True
    trimmed = _normalise_root(r)
    if trimmed in SECRET_ROOTS or trimmed.startswith(
        ("~/", "~+/", "~-/", "$HOME/", "${HOME}/", "$PWD/", "${PWD}/", "../", "deploy/")
    ):
        return True
    return trimmed.startswith("/") and not confined


def _excludes_env(pattern: str) -> bool:
    """True when an ``--exclude`` glob covers the full ``.env*`` family (not literal ``.env`` alone)."""
    p = pattern.strip().strip("'\"").lower()
    return bool(p and fnmatch.fnmatchcase(".env", p) and fnmatch.fnmatchcase(".env.local", p))


def _first_secret_root(
    roots: list[str],
    *,
    has_env_exclude: bool,
    confined: bool,
) -> str | None:
    """Return the first root in ``roots`` that exposes secrets (respecting cwd-only ``--exclude``)."""
    for root in roots:
        if _is_secret_root(root, confined=confined):
            if has_env_exclude and _is_cwd_only_root(root):
                continue
            return root
    return None


def _matches_secret_leaf(pattern: str) -> bool:
    """True when a ``find -name``/``-path`` or ``zip -R`` pattern can match a secret file or every leaf."""
    low = pattern.strip().lower()
    if not low:
        return False
    if is_secret_path_or_glob(low):
        return True
    leaf = posixpath.basename(low.rstrip("/"))
    if not leaf or not any(ch not in "*?[]" for ch in leaf):
        return True
    return any(fnmatch.fnmatchcase(name, leaf) for name in _SECRET_LEAF_BASENAMES)


def _tar_parse_bsd_bundle(args: list[str], *, confined: bool) -> tuple[bool, bool, str | None, int]:
    """Parse traditional BSD-style bundled option word (``tar cf - .``, ``tar cCf ~ - ...``)."""
    first = args[0]
    if first.startswith("-") or not re.fullmatch(r"[A-Za-z]+", first):
        return False, False, None, 0
    creating = any(ch in first for ch in ("c", "r", "u"))
    files_from = False
    chdir_secret: str | None = None
    arg_idx = 1
    for ch in first:
        if ch == "C":
            cdir = args[arg_idx] if arg_idx < len(args) else ""
            if _is_secret_root(cdir, confined=confined) and not _is_cwd_only_root(cdir):
                chdir_secret = cdir
            arg_idx += 1
        elif ch == "T":
            files_from = True
            arg_idx += 1
        elif ch in ("f", "b", "X"):
            arg_idx += 1
    return creating, files_from, chdir_secret, arg_idx


def _tar_parse_short_cluster(
    tok: str, next_arg: str, *, confined: bool
) -> tuple[bool, bool, str | None, bool]:
    """Parse a single-dash tar cluster like ``-cf``, ``-cC$HOME``, ``-vC$HOME``, ``-cTf``."""
    creating = False
    files_from = False
    chdir_secret: str | None = None
    consumed_next = False
    for idx, ch in enumerate(tok[1:]):
        if ch in ("c", "r", "u"):
            creating = True
        elif ch == "C":
            tail = tok[idx + 2 :]
            cdir = tail if tail else next_arg
            if not tail:
                consumed_next = True
            if _is_secret_root(cdir, confined=confined) and not _is_cwd_only_root(cdir):
                chdir_secret = cdir
            break
        elif ch == "T":
            files_from = True
            consumed_next = idx + 2 == len(tok)
            break
        elif ch in ("f", "X"):
            consumed_next = idx + 2 == len(tok)
            break
    return creating, files_from, chdir_secret, consumed_next


def _gnu_long_matches(flag: str, full: str, min_len: int) -> bool:
    """True when ``flag`` is ``full`` or a GNU unique prefix of length >= ``min_len``."""
    return len(flag) >= min_len and full.startswith(flag)


def _tar_parse_option(
    args: list[str], i: int, *, confined: bool
) -> tuple[bool, bool, bool, str | None, int]:
    """Parse one option token in ``tar``; return ``(creating, files_from, env_exc, chdir, step)``."""
    tok = args[i]
    flag, eq, val = tok.partition("=")
    if (
        _gnu_long_matches(flag, "--create", 4)
        or _gnu_long_matches(flag, "--append", 5)
        or _gnu_long_matches(flag, "--update", 4)
    ):
        return True, False, False, None, 1
    if flag == "-T" or _gnu_long_matches(flag, "--files-from", 8):
        return False, True, False, None, (1 if eq else 2)
    if flag == "-C" or _gnu_long_matches(flag, "--directory", 5):
        cdir = val if eq else (args[i + 1] if i + 1 < len(args) else "")
        bad = (
            cdir
            if (_is_secret_root(cdir, confined=confined) and not _is_cwd_only_root(cdir))
            else None
        )
        return False, False, False, bad, (1 if eq else 2)
    if flag == "--exclude":
        exc = val if eq else (args[i + 1] if i + 1 < len(args) else "")
        return False, False, _excludes_env(exc), None, (1 if eq else 2)
    if flag in _TAR_VALUE_FLAGS:
        return False, False, False, None, (1 if eq else 2)
    if not tok.startswith("--"):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        c_hit, t_hit, ch_hit, used_nxt = _tar_parse_short_cluster(tok, nxt, confined=confined)
        return c_hit, t_hit, False, ch_hit, (2 if used_nxt else 1)
    return False, False, False, None, 1


def _check_tar(
    args: list[str], *, confined: bool = False, allow_cwd_exclude: bool = True
) -> str | None:
    if not args:
        return None
    creating, files_from, chdir_secret, i = _tar_parse_bsd_bundle(args, confined=confined)
    has_env_exclude = False
    roots: list[str] = []
    while i < len(args):
        tok = args[i]
        if tok == "--":
            roots.extend(args[i + 1 :])
            break
        if tok.startswith("-") and tok != "-":
            c_hit, t_hit, exc_hit, ch_hit, step = _tar_parse_option(args, i, confined=confined)
            creating = creating or c_hit
            files_from = files_from or t_hit
            has_env_exclude = has_env_exclude or exc_hit
            if ch_hit is not None:
                chdir_secret = ch_hit
            i += step
            continue
        roots.append(tok)
        i += 1
    if not creating:
        return None
    if files_from:
        return "tar -T (files-from)"
    if chdir_secret is not None:
        return f"tar -C {chdir_secret}"
    eff_exclude = has_env_exclude and allow_cwd_exclude
    if not roots:
        return None if eff_exclude else "tar -c (cwd)"
    hit = _first_secret_root(roots, has_env_exclude=eff_exclude, confined=confined)
    return f"tar -c {hit}" if hit is not None else None


def _zip_parse_flag(args: list[str], i: int) -> tuple[bool, bool, bool, bool, int]:
    """Parse one option token in ``zip``; return ``(recursive, recurse_pats, reads_stdin, env_exc, step)``."""
    tok = args[i]
    flag, eq, val = tok.partition("=")
    if flag == "--recurse-paths":
        return True, False, False, False, 1
    if flag == "--recurse-patterns":
        return True, True, False, False, 1
    if flag in ("-@", "--names-stdin"):
        return False, False, True, False, 1
    if flag in ("-x", "--exclude"):
        exc = val if eq else (args[i + 1] if i + 1 < len(args) else "")
        return False, False, False, _excludes_env(exc), (1 if eq else 2)
    if flag in _ZIP_VALUE_FLAGS:
        return False, False, False, False, (1 if eq else 2)
    if not tok.startswith("--"):
        rec_r = "r" in tok[1:]
        rec_pat = "R" in tok[1:]
        return (rec_r or rec_pat), rec_pat, ("@" in tok[1:]), False, 1
    return False, False, False, False, 1


def _check_zip(
    args: list[str], *, confined: bool = False, allow_cwd_exclude: bool = True
) -> str | None:
    recursive = False
    recurse_patterns = False
    reads_stdin = False
    has_env_exclude = False
    positionals: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            positionals.extend(args[i + 1 :])
            break
        if tok.startswith("-") and tok != "-":
            rec, rec_pat, stdin_flag, exc_hit, step = _zip_parse_flag(args, i)
            recursive = recursive or rec
            recurse_patterns = recurse_patterns or rec_pat
            reads_stdin = reads_stdin or stdin_flag
            has_env_exclude = has_env_exclude or exc_hit
            i += step
            continue
        positionals.append(tok)
        i += 1
    if reads_stdin:
        return "zip -@ (stdin)"
    if not recursive:
        return None
    eff_exclude = has_env_exclude and allow_cwd_exclude
    # First positional is the output archive (`x.zip`); remaining positionals are roots or `-R` patterns.
    roots = positionals[1:]
    if recurse_patterns:
        if eff_exclude:
            return None
        if not roots or any(_matches_secret_leaf(pat) for pat in roots):
            return "zip -R (cwd)"
        return None
    if not roots:
        return None if eff_exclude else "zip -r (cwd)"
    hit = _first_secret_root(roots, has_env_exclude=eff_exclude, confined=confined)
    return f"zip -r {hit}" if hit is not None else None


_RG_AG_VALUE_FLAGS: frozenset[str] = frozenset(
    "-e -f -g -t -T -m -A -B -C -j -r -M -E --regexp --file --glob --iglob --type --type-not "
    "--max-count --after-context --before-context --context --threads --replace --encoding "
    "--ignore-file --path-to-ignore --color --colors --sort --sortr".split()
)
_EXPLICIT_SECRET_DIR_PARTS: tuple[str, ...] = (
    "/.kube",
    "/.docker",
    "/.config",
    "/.ssh",
    "/.aws",
    "/.gnupg",
    "/.gcp",
    "/secrets",
)


def _is_explicit_search_secret_root(tok: str) -> bool:
    """True when an explicit ``rg``/``ag`` path operand targets home, ``/proc``, or a secret dir."""
    r = tok.strip().rstrip("/")
    if not r:
        return False
    if r in ("~", "~+", "~-", "$HOME", "${HOME}", "/proc", "/etc", "/root"):
        return True
    if r.startswith(
        ("~/", "~+/", "~-/", "$HOME/", "${HOME}/", "/proc/", "/etc/", "/root/", "/var/run/secrets")
    ):
        return True
    return any(part in f"/{r}" for part in _EXPLICIT_SECRET_DIR_PARTS)


def _rg_ag_secret_root(prog: str, args: list[str]) -> str | None:
    """Refuse ``rg``/``ag`` searching explicit home/proc/secret directories (even without ``-u``)."""
    positionals: list[str] = []
    has_explicit = after_dd = False
    i = 0
    while i < len(args):
        tok = args[i]
        if not after_dd and tok == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd and tok.startswith("-") and tok != "-":
            flag, eq, _ = tok.partition("=")
            if flag in ("-e", "-f", "--regexp", "--file", "--files"):
                has_explicit = True
                i += 1 if (eq or flag == "--files") else 2
                continue
            if flag in _RG_AG_VALUE_FLAGS:
                i += 1 if eq else 2
                continue
            if not tok.startswith("--") and len(tok) > 2:
                for idx, ch in enumerate(tok[1:]):
                    if ch in ("e", "f"):
                        has_explicit = True
                        i += 2 if idx + 2 == len(tok) else 1
                        break
                else:
                    i += 1
                continue
            i += 1
            continue
        positionals.append(tok)
        i += 1
    roots = positionals if has_explicit else positionals[1:]
    for root in roots:
        if _is_explicit_search_secret_root(root):
            return f"{prog} {root}"
    return None


_FIND_LEAD_BOOL: frozenset[str] = frozenset({"-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x"})


def _split_find_roots(args: list[str]) -> tuple[list[str], list[str]]:
    """Extract ``find`` start paths past leading POSIX/BSD/GNU flags (``-P``, ``-H``, ``-L``, ``-f``)."""
    roots: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok == "--":
            i += 1
            break
        if tok in _FIND_LEAD_BOOL or (tok.startswith("-O") and len(tok) > 2):
            i += 1
            continue
        if tok == "-D" and i + 1 < n:
            i += 2
            continue
        if tok == "-f" and i + 1 < n:
            roots.append(args[i + 1])
            i += 2
            continue
        if tok.startswith("-") or tok in ("(", "!", ","):
            break
        roots.append(tok)
        i += 1
    while i < n and not (args[i].startswith("-") or args[i] in ("(", "!", ",")):
        roots.append(args[i])
        i += 1
    return roots, args[i:]
