"""Secret-path matching and glob detection shared by Bash and built-in read tools (PRD-112 R1/R1b).

Pure text-only policy: never touches the filesystem, never calls ``os.stat`` or ``glob.glob``.
A single compiled regex (:data:`_SECRET_PATH_RE`) feeds both the shell operand check and the
``Read``/``Grep``/``Glob``/``NotebookRead`` built-in checks (imported by identity, never copied).
"""

from __future__ import annotations

import fnmatch
import posixpath
import re

from .word_unquote import _expand_braces, _raw_words, _unquote_word

__all__ = [
    "SECRET_BASENAMES",
    "_SECRET_PATH_ALTERNATIVES",
    "_SECRET_PATH_EXCEPTIONS",
    "_SECRET_PATH_RE",
    "_is_secret_path",
    "_raw_words",
    "_unquote_word",
    "is_secret_glob",
    "is_secret_path",
    "is_secret_path_or_glob",
]

#: Committed, non-secret templates that must stay readable (they carry no real values).
_SECRET_PATH_EXCEPTIONS: frozenset[str] = frozenset(
    {".env.example", ".env.sample", ".env.template"}
)

#: Top-level regex alternatives that define secret material paths (R1 + R1b).
#: Kept as a tuple so T-A7 can prove every alternative is covered by :data:`SECRET_BASENAMES`.
_SECRET_PATH_ALTERNATIVES: tuple[str, ...] = (
    r"(^|/)\.env(\.[\w.-]+)?$",  # .env, .env.local, .env.prod, ...
    r"\.pem$",  # TLS / private keys
    r"\.key$",  # private keys
    r"(^|/)id_(rsa|ed25519|dsa|ecdsa)[^/]*$",  # SSH private keys
    r"(^|/)\.doppler(/|$)",  # Doppler local config
    r"(^|/)secrets?(/|$)",  # secrets/ or secret/ directories
    r"(^|/)\.aws(/|$)",  # AWS credentials and config
    r"(^|/)\.ssh(/|$)",  # SSH directory (all files, not only id_*)
    r"(^|/)\.netrc$",  # netrc credentials
    r"(^|/)\.git-credentials$",  # git credential store
    r"(^|/)\.config/gh(/|$)",  # GitHub CLI auth hosts/config
    r"(^|/)\.docker/config\.json$",  # Docker registry auth
    r"(^|/)\.kube/config$",  # Kubernetes credentials
    r"(^|/)\.pypirc$",  # PyPI credentials
    r"(^|/)\.npmrc$",  # npm credentials
    r"(^|/)\.config/doppler(/|$)",  # XDG Doppler config
    r"^/proc/[^/]+/environ$",  # process environment file
)

#: Single compiled secret-path pattern imported by both Bash and Read/Grep/Glob checks (T-A6).
_SECRET_PATH_RE: re.Pattern[str] = re.compile(
    "|".join(_SECRET_PATH_ALTERNATIVES),
    re.IGNORECASE,
)

#: Closed list of canonical secret names/shapes paired with :data:`_SECRET_PATH_RE` (T-A7).
#: Single-component entries drive glob matching (:func:`is_secret_glob`); multi-component entries
#: pin the directory/path alternatives in :data:`_SECRET_PATH_ALTERNATIVES`.
SECRET_BASENAMES: tuple[str, ...] = (
    ".env",
    ".env.local",
    ".env.prod",
    "server.pem",
    "private.key",
    "id_rsa",
    "id_ed25519",
    "id_dsa",
    "id_ecdsa",
    ".doppler",
    "secrets",
    "secret",
    ".aws",
    ".ssh",
    ".netrc",
    ".git-credentials",
    ".config/gh/hosts.yml",
    ".docker/config.json",
    ".kube/config",
    ".pypirc",
    ".npmrc",
    ".config/doppler",
    "/proc/self/environ",
)

_SINGLE_COMPONENT_SECRETS: tuple[str, ...] = tuple(
    name.lower() for name in SECRET_BASENAMES if "/" not in name
)
#: Multi-component secret shapes as ``(parent_dir, leaf_name)`` pairs for glob matching inside
#: directories like ``~/.docker/``, ``~/.kube/``, and ``/proc/<pid>/``.
_MULTI_COMPONENT_SECRETS: tuple[tuple[str, str], ...] = tuple(
    posixpath.split(name.lower()) for name in SECRET_BASENAMES if "/" in name
)
#: Directory components where ANY file inside is secret material (used for ancestor-glob checks).
_SECRET_DIR_COMPONENTS: tuple[str, ...] = (".aws", ".ssh", "secrets", "secret", ".doppler")
#: Two-component secret directory pairs where ANY file inside is secret material.
_SECRET_TWO_PART_DIRS: tuple[tuple[str, str], ...] = (
    (".config", "gh"),
    (".config", "doppler"),
)
#: Two-component ``(dir, file)`` secret pairs checked against ancestor-globbed paths.
_SECRET_DIR_FILE_PAIRS: tuple[tuple[str, str], ...] = (
    (".docker", "config.json"),
    (".kube", "config"),
)
_PROC_DIR_RE = re.compile(r"^/proc/[^/]+$")

_HOME_PREFIX_RE = re.compile(r"^(?:~[A-Za-z0-9._-]*|\$HOME|\$\{HOME\})(?=/|$)")
_WIN_SEP_RE = re.compile(r"(?<=[A-Za-z0-9_.-])\\(?=[A-Za-z0-9_~.$*-])")
_SECRET_LEAF_HINTS: frozenset[str] = frozenset(
    {"credentials", "config", "config.json", "config.yaml", "hosts.yml", "known_hosts", "environ"}
)


def _normalize_candidate(path: str) -> str:
    """Normalise a candidate path purely from text: expand ~/$HOME, posix-normalise, case-fold.

    Backslashes are converted to ``/`` only when acting as an interior path separator
    (``deploy\\.env``), never when leading a regex escape (``\\.env``).
    POSIX preserves a double leading slash (``//proc/...``); we collapse any run of leading
    slashes to a single ``/`` so ``//proc/self/environ`` matches ``/proc/self/environ``.
    """
    s = path.strip()
    if not s:
        return ""
    s = _WIN_SEP_RE.sub("/", s)
    s = _HOME_PREFIX_RE.sub("/__home__", s)
    norm = posixpath.normpath(s).lower()
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    return norm


def _is_exempt_template(norm_lower: str) -> bool:
    """Committed template files that carry no real secrets stay readable."""
    base = posixpath.basename(norm_lower)
    if base in _SECRET_PATH_EXCEPTIONS:
        return True
    return norm_lower == "deploy/.env.dev.example" or norm_lower.endswith(
        "/deploy/.env.dev.example"
    )


def is_secret_path(path: str) -> bool:
    """True when ``path`` names secret material we refuse to read or touch."""
    if not path:
        return False
    norm = _normalize_candidate(path)
    if not norm or _is_exempt_template(norm):
        return False
    return _SECRET_PATH_RE.search(norm) is not None


#: Backwards-compatible alias kept for callers/tests importing ``_is_secret_path``.
_is_secret_path = is_secret_path


def _parent_matches_secret_dir(parent: str, expected_parent: str) -> bool:
    if not parent:
        return False
    if expected_parent == "/proc/self":
        return _PROC_DIR_RE.fullmatch(parent) is not None
    return parent == expected_parent or parent.endswith(f"/{expected_parent}")


def _has_glob(part: str) -> bool:
    return any(ch in part for ch in "*?[")


def _glob_matches_name(target: str, pattern: str, *, allow_dot_wildcard: bool = True) -> bool:
    """Match ``pattern`` against ``target`` while avoiding pure-wildcard matches and respecting
    leading-dot semantics (a dotfile requires the pattern to start with ``.`` or ``[``).

    When ``allow_dot_wildcard=False`` (ancestor components), a bare dot-wildcard like ``.*``
    (e.g. ``find -regex '.*\\.tmp'``) is rejected so regex metacharacters do not masquerade as
    secret directory globs while ``.aws*`` / ``.ss?`` / ``.dock*`` still match.
    """
    wild = "*?[]" if allow_dot_wildcard else ".*?[]"
    if not pattern or not any(ch not in wild for ch in pattern):
        return False
    if target.startswith(".") and not pattern.startswith((".", "[")):
        return False
    return fnmatch.fnmatchcase(target, pattern)


def _ancestor_dot_wildcard_ok(part: str, norm: str, leaf: str) -> bool:
    """Allow dot-anchored ancestor wildcards (``.???``, ``.*``) when under home, using ``?``/``[``,
    or paired with a wildcard/secret leaf (keeps regex ``.*/foo`` safe)."""
    if "?" in part or "[" in part:
        return True
    return (
        norm.startswith("/__home__/")
        or leaf in _SECRET_LEAF_HINTS
        or not any(ch not in "*?[]" for ch in leaf)
    )


def _ancestor_glob_matches_secret(norm: str) -> bool:  # noqa: C901, PLR0912
    """True when an ancestor glob component in ``norm`` can match a secret directory or ``/proc``."""
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return False
    leaf = parts[-1]
    # 1. Single-component secret directories (`~/.aws*/credentials`, `~/.???/*`, `~/.*/credentials`).
    for part in parts[:-1]:
        if _has_glob(part):
            allow_dot = _ancestor_dot_wildcard_ok(part, norm, leaf)
            if any(
                _glob_matches_name(d, part, allow_dot_wildcard=allow_dot)
                for d in _SECRET_DIR_COMPONENTS
            ):
                return True
    # 2. Two-component secret directories (`~/.config/g?/hosts.yml`, `~/.config/??/hosts.yml`).
    for idx in range(len(parts) - 1):
        first, second = parts[idx], parts[idx + 1]
        if not (_has_glob(first) or _has_glob(second)):
            continue
        for d1, d2 in _SECRET_TWO_PART_DIRS:
            m1 = (
                first == d1
                if not _has_glob(first)
                else _glob_matches_name(
                    d1, first, allow_dot_wildcard=_ancestor_dot_wildcard_ok(first, norm, leaf)
                )
            )
            m2 = (
                second == d2
                if not _has_glob(second)
                else (
                    fnmatch.fnmatchcase(d2, second)
                    if first == d1 and idx + 1 < len(parts) - 1
                    else _glob_matches_name(d2, second, allow_dot_wildcard=False)
                )
            )
            if m1 and m2:
                return True
    # 3. Two-component (dir, file) secret pairs (`~/.????/config`, `~/.??????/config.json`).
    if len(parts) >= 2:
        p_dir, p_leaf = parts[-2], parts[-1]
        if _has_glob(p_dir):
            allow_dot = _ancestor_dot_wildcard_ok(p_dir, norm, p_leaf)
            for s_dir, s_leaf in _SECRET_DIR_FILE_PAIRS:
                if _glob_matches_name(s_dir, p_dir, allow_dot_wildcard=allow_dot) and (
                    p_leaf == s_leaf
                    or not any(ch not in "*?[]" for ch in p_leaf)
                    or _glob_matches_name(s_leaf, p_leaf)
                ):
                    return True
    # 4. `/proc/<pid>/environ` with globbed `/pro?/...`, `/*/self/environ`, `/*/*/environ`, `/pro?/self/*`.
    if norm.startswith("/") and len(parts) == 3:
        p_proc, _p_pid, p_leaf = parts
        proc_specific = p_proc == "proc" or (
            _has_glob(p_proc) and _glob_matches_name("proc", p_proc)
        )
        proc_any = proc_specific or (_has_glob(p_proc) and fnmatch.fnmatchcase("proc", p_proc))
        leaf_specific = p_leaf == "environ" or (
            _has_glob(p_leaf) and _glob_matches_name("environ", p_leaf)
        )
        leaf_any = leaf_specific or (
            proc_specific and _has_glob(p_leaf) and not any(ch not in "*?[]" for ch in p_leaf)
        )
        if proc_any and leaf_any and (_has_glob(p_proc) or _has_glob(_p_pid) or _has_glob(p_leaf)):
            return True
    return False


def _leaf_glob_matches_secret(parent: str, base: str, word: str) -> bool:
    if not _has_glob(base):
        # Glob sits in an ancestor component (e.g. `*/.env`, `~/.aws*/credentials`).
        return is_secret_path(word)
    if parent and is_secret_path(parent):
        # Any glob inside a secret directory (`~/.aws/cred*`, `~/.ssh/id_*`, `secrets/*`).
        return True
    # Multi-component leaf globs (`~/.docker/config.*`, `~/.docker/*`, `~/.kube/conf*`, `/proc/self/env*`).
    if any(
        _parent_matches_secret_dir(parent, sp) and fnmatch.fnmatchcase(sl, base)
        for sp, sl in _MULTI_COMPONENT_SECRETS
    ):
        return True
    if not any(ch not in "*?[]" for ch in base):
        # Pure wildcard (`*`, `**`, `?`): avoids false positives on `ls *` or `Glob **/*`.
        return False
    return any(_glob_matches_name(name, base) for name in _SINGLE_COMPONENT_SECRETS)


def _has_space_outside_braces(word: str) -> bool:
    """True when whitespace occurs at brace depth 0 (prose like ``fix {a, b}`` vs ``{ ,.env}``)."""
    depth = 0
    for ch in word:
        if ch == "{":
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
        elif depth == 0 and ch in (" ", "\t", "\n"):
            return True
    return False


def _brace_glob_matches_secret(word: str) -> bool | None:
    """Expand brace groups/sequences in ``word``; return bool if handled, else ``None``."""
    if not ("{" in word and "}" in word and ("," in word or ".." in word)):
        return None
    if word.startswith('{"') and '":' in word:
        return False
    if _has_space_outside_braces(word):
        return None
    expanded, truncated = _expand_braces(word)
    if truncated:
        return True
    if len(expanded) > 1 or expanded[0] != word:
        return any(
            is_secret_path(cand) or is_secret_glob(cand)
            for cand in expanded
            if " " not in cand and "\t" not in cand and "\n" not in cand
        )
    return None


def is_secret_glob(word: str) -> bool:
    """True when ``word`` contains glob or brace metacharacters and can match a secret file (R1)."""
    if not word or "\n" in word:
        return False
    if (brace_hit := _brace_glob_matches_secret(word)) is not None:
        return brace_hit
    if " " in word or "\t" in word or not _has_glob(word):
        return False
    norm = _normalize_candidate(word)
    if not norm or _is_exempt_template(norm):
        return False
    if _ancestor_glob_matches_secret(norm):
        return True
    parent, base = posixpath.split(norm)
    return _leaf_glob_matches_secret(parent, base, word)


def is_secret_path_or_glob(path: str) -> bool:
    """True when ``path`` is either a literal secret path or a glob that can match one."""
    return is_secret_glob(path) or is_secret_path(path)
