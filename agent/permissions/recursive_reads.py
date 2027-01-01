"""Recursive secret-reading checks for operator and hosted shell classification (PRD-112 R1c).

Split out of ``agent/permissions/refusal.py`` to keep both modules concise and readable (§R10).
Pure text-only policy: never touches the filesystem, never spawns a subprocess, never raises.
"""

from __future__ import annotations

import re

from ..shell_programs import (
    COMMAND_INTRODUCERS,
    WRAPPER_PROGRAMS,
    doppler_command_start,
    redirect_width,
    runner_target,
    skip_wrapper_operands,
)
from ..shell_sed import iter_sed_cmds, sed_scripts
from .recursive_archives import (
    SECRET_ROOTS,
    _check_tar,
    _check_zip,
    _excludes_env,
    _first_secret_root,
    _is_cwd_only_root,
    _is_secret_root,
    _matches_secret_leaf,
    _rg_ag_secret_root,
    _split_find_roots,
)
from .secret_paths import is_secret_path_or_glob

__all__ = [
    "SECRET_ROOTS",
    "cd_secret_root_refusal",
    "find_pipe_xargs_refusal",
    "find_subst_secret_refusal",
    "recursive_secret_refusal",
]

_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_GREP_NAMES: frozenset[str] = frozenset({"grep", "egrep", "fgrep", "ggrep"})
_GREP_VALUE_FLAGS: frozenset[str] = frozenset(
    "-e -f -m -A -B -C -d -D --regexp --file --max-count --after-context --before-context "
    "--context --include --exclude --exclude-dir --exclude-from --label --directories --devices".split()
)
_RG_IGNORE_OFF_LONG: frozenset[str] = frozenset(
    "--no-ignore --no-ignore-vcs --no-ignore-dot --no-ignore-global --no-ignore-parent "
    "--no-ignore-files --hidden --unrestricted".split()
)
_AG_IGNORE_OFF_LONG: frozenset[str] = frozenset(
    {"--unrestricted", "--hidden", "--skip-vcs-ignores", "--all-text"}
)
_FIND_EXEC_FLAGS: frozenset[str] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_NAME_FLAGS: frozenset[str] = frozenset({"-name", "-iname"})


def _outer_program_and_args(
    tokens: list[str], *, stop_at: frozenset[str] = frozenset()
) -> tuple[str, list[str]] | None:
    """Find the outer program and its arguments past assignments, redirects, runners, and wrappers
    WITHOUT unwrapping ``find -exec`` (or any program in ``stop_at``)."""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if width := redirect_width(tokens, i):
            i += width
            continue
        if _ASSIGNMENT_RE.fullmatch(tok) or tok in COMMAND_INTRODUCERS:
            i += 1
            continue
        prog = tok.rsplit("/", 1)[-1]
        if prog not in stop_at and (target := runner_target(tokens, i)) is not None:
            if tokens[target] in ("-m", "--module") or tokens[target].startswith("--module="):
                return ("python", tokens[target:])
            i = target
            continue
        if prog in WRAPPER_PROGRAMS and prog not in stop_at:
            if prog == "doppler" and tokens[i + 1 : i + 2] != ["run"]:
                return (prog, tokens[i + 1 :])
            i = doppler_command_start(tokens, i) if prog == "doppler" else i + 1
            i = skip_wrapper_operands(tokens, i, prog)
            continue
        return (prog, tokens[i + 1 :])
    return None


def _check_rg(args: list[str]) -> str | None:
    for tok in args:
        if tok == "--":
            break
        if tok in _RG_IGNORE_OFF_LONG or tok.split("=", 1)[0] in _RG_IGNORE_OFF_LONG:
            return f"rg {tok}"
        if (
            tok.startswith("-")
            and not tok.startswith("--")
            and any(ch in ("u", ".") for ch in tok[1:])
        ):
            return f"rg {tok}"
    return _rg_ag_secret_root("rg", args)


def _check_ag(args: list[str]) -> str | None:
    for tok in args:
        if tok == "--":
            break
        if tok in _AG_IGNORE_OFF_LONG or tok.split("=", 1)[0] in _AG_IGNORE_OFF_LONG:
            return f"ag {tok}"
        if (
            tok.startswith("-")
            and not tok.startswith("--")
            and any(ch in ("u", "U", "a") for ch in tok[1:])
        ):
            return f"ag {tok}"
    return _rg_ag_secret_root("ag", args)


def _grep_short_cluster(tok: str, next_arg: str) -> tuple[bool, bool, bool]:
    """Inspect a short flag cluster like ``-rn``, ``-drecurse``, ``-nf``.
    Returns ``(recursive, has_explicit_pattern, consumed_next)``."""
    recursive = False
    explicit = False
    consumed_next = False
    for idx, ch in enumerate(tok[1:]):
        if ch in ("r", "R"):
            recursive = True
        elif ch == "d":
            d_rest = tok[idx + 2 :]
            if d_rest == "recurse":
                recursive = True
            elif not d_rest:
                if next_arg == "recurse":
                    recursive = True
                consumed_next = True
            break
        elif ch in ("e", "f"):
            explicit = True
            consumed_next = idx + 2 == len(tok)
            break
        elif ch in ("m", "A", "B", "C", "D"):
            consumed_next = idx + 2 == len(tok)
            break
    return recursive, explicit, consumed_next


def _check_grep(
    prog: str, args: list[str], *, confined: bool = False, allow_cwd_exclude: bool = True
) -> str | None:  # noqa: C901, PLR0912
    recursive = False
    has_env_exclude = False
    has_explicit_pattern = False
    positionals: list[str] = []
    i = 0
    after_dd = False
    while i < len(args):
        tok = args[i]
        if not after_dd and tok == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd and tok.startswith("-") and tok != "-":
            flag, eq, val = tok.partition("=")
            if flag in ("--recursive", "--dereference-recursive"):
                recursive = True
            elif flag in ("-d", "--directories"):
                d_val = val if eq else (args[i + 1] if i + 1 < len(args) else "")
                recursive = recursive or d_val == "recurse"
                i += 1 if eq else 2
                continue
            elif flag == "--include":
                inc = val if eq else (args[i + 1] if i + 1 < len(args) else "")
                if is_secret_path_or_glob(inc):
                    return f"{prog} --include={inc}"
                i += 1 if eq else 2
                continue
            elif flag == "--exclude":
                exc = val if eq else (args[i + 1] if i + 1 < len(args) else "")
                has_env_exclude = has_env_exclude or _excludes_env(exc)
                i += 1 if eq else 2
                continue
            elif flag in ("-e", "-f", "--regexp", "--file"):
                has_explicit_pattern = True
                i += 1 if eq else 2
                continue
            elif flag in _GREP_VALUE_FLAGS:
                i += 1 if eq else 2
                continue
            elif not tok.startswith("--"):
                nxt = args[i + 1] if i + 1 < len(args) else ""
                rec, exp, used_nxt = _grep_short_cluster(tok, nxt)
                recursive = recursive or rec
                has_explicit_pattern = has_explicit_pattern or exp
                if used_nxt:
                    i += 2
                    continue
            i += 1
            continue
        positionals.append(tok)
        i += 1

    if not recursive:
        return None
    eff_exclude = has_env_exclude and allow_cwd_exclude
    roots = positionals if has_explicit_pattern else positionals[1:]
    if not roots:
        return None if eff_exclude else f"{prog} -r (cwd)"
    hit = _first_secret_root(roots, has_env_exclude=eff_exclude, confined=confined)
    return f"{prog} -r {hit}" if hit is not None else None


def _find_secret_root_if_unfiltered(
    args: list[str], *, confined: bool = False, moved_root: str | None = None
) -> str | None:
    """Return a secret root string when ``find`` walks a secret root without a safe positive
    non-secret ``-name`` filter (shared by ``find -exec`` and ``find ... | xargs``)."""
    roots, expr = _split_find_roots(args)
    if not roots:
        roots = [moved_root] if moved_root is not None else ["."]
    elif moved_root is not None:
        roots = [_resolve_under_dir(moved_root, r) for r in roots]
    has_or = any(tok in ("-o", "-or", ",") for tok in expr)

    # Track negated groups `! ( ... )` / `-not ( ... )` and stop before the first `-exec*`.
    negated_stack: list[bool] = []
    pending_not = False
    name_filters: list[str] = []
    i = 0
    while i < len(expr):
        tok = expr[i]
        if tok in _FIND_EXEC_FLAGS:
            break
        if tok in ("!", "-not"):
            pending_not = not pending_not
            i += 1
            continue
        if tok == "(":
            negated_stack.append(pending_not)
            pending_not = False
            i += 1
            continue
        if tok == ")":
            if negated_stack:
                negated_stack.pop()
            pending_not = False
            i += 1
            continue
        if tok in _FIND_NAME_FLAGS and i + 1 < len(expr):
            is_negated = pending_not or any(negated_stack)
            pending_not = False
            pat = expr[i + 1]
            if not is_negated:
                if _matches_secret_leaf(pat):
                    return roots[0]
                name_filters.append(pat)
            i += 2
            continue
        pending_not = False
        i += 1

    # Only exempt via positive `-name` when no `-o`/`-or` disjunction can widen the match set.
    if not has_or and name_filters and all(any(ch not in "*?[]" for ch in p) for p in name_filters):
        return None
    return next((r for r in roots if _is_secret_root(r, confined=confined)), None)


def _check_find(
    args: list[str], *, confined: bool = False, moved_root: str | None = None
) -> str | None:
    """Refuse ``find`` invoking ``-exec``/``-execdir``/``-ok``/``-okdir`` over a secret root
    unless every matched file is constrained by a non-negated, non-secret ``-name`` filter."""
    if not any(tok in _FIND_EXEC_FLAGS for tok in args):
        return None
    root = _find_secret_root_if_unfiltered(args, confined=confined, moved_root=moved_root)
    return f"find {root} -exec" if root is not None else None


def find_pipe_xargs_refusal(
    segment_tokens: list[list[str]], *, confined: bool = False
) -> str | None:
    """Refuse ``find <secret_root> ... | ... | xargs|read|cpio|pax`` anywhere downstream."""
    stop_xargs = frozenset({"xargs"})
    moved_root: str | None = None
    for idx in range(len(segment_tokens) - 1):
        outer = _outer_program_and_args(segment_tokens[idx])
        if outer is None:
            continue
        if outer[0] in ("cd", "pushd"):
            moved_root = _cd_secret_target(
                segment_tokens[idx], confined=confined, prev_root=moved_root
            )
            continue
        if outer[0] not in ("find", "gfind"):
            continue
        root = _find_secret_root_if_unfiltered(outer[1], confined=confined, moved_root=moved_root)
        if root is None:
            continue
        for j in range(idx + 1, len(segment_tokens)):
            nxt_outer = _outer_program_and_args(segment_tokens[j], stop_at=stop_xargs)
            if nxt_outer is None:
                continue
            if nxt_outer[0] in ("xargs", "cpio", "pax"):
                return f"find {root} | {nxt_outer[0]}"
            if nxt_outer[0] == "read":
                return f"find {root} | while read"
    return None


def _cd_secret_target(
    tokens: list[str], *, confined: bool, prev_root: str | None = None
) -> str | None:
    """Return the destination when ``tokens`` runs ``cd``/``pushd`` into a non-cwd secret root,
    resolving chained relative ``cd`` destinations against ``prev_root``."""
    outer = _outer_program_and_args(tokens)
    if outer is None or outer[0] not in ("cd", "pushd"):
        return None
    dests = [t for t in outer[1] if not t.startswith("-")]
    dest = dests[0] if dests else "~"
    if prev_root is not None and not dest.startswith(("/", "~", "$HOME", "${HOME}")):
        dest = _resolve_under_dir(prev_root, dest)
    if _is_secret_root(dest, confined=confined) and not _is_cwd_only_root(dest):
        return dest
    return None


def _resolve_under_dir(base_dir: str, tok: str) -> str:
    """Join a relative token onto ``base_dir`` textually (leaving absolute/home/flags untouched)."""
    if not tok or tok.startswith(("-", "/", "~", "$HOME", "${HOME}")):
        return tok
    return f"{base_dir.rstrip('/')}/{tok}"


def find_subst_secret_refusal(
    inner_token_lists: list[list[list[str]]], *, confined: bool = False
) -> str | None:
    """Refuse ``$(find <secret_root> ...)`` / `` `find <secret_root> ...` `` command substitutions."""
    for seg_toks in inner_token_lists:
        moved_root: str | None = None
        for toks in seg_toks:
            outer = _outer_program_and_args(toks)
            if outer is None:
                continue
            if outer[0] in ("cd", "pushd"):
                moved_root = _cd_secret_target(toks, confined=confined, prev_root=moved_root)
                continue
            if outer[0] in ("find", "gfind"):
                if root := _find_secret_root_if_unfiltered(
                    outer[1], confined=confined, moved_root=moved_root
                ):
                    return f"$(find {root})"
    return None


def _cd_relative_operand_hit(base_dir: str, prog: str, toks: list[str]) -> str | None:
    """Check operands, redirects, glued short flags (``-iconfig``), and ``sed r`` args under ``base_dir``."""
    for tok in toks:
        clean = (
            tok.lstrip("0123456789<>")
            if tok[:1] in "<>" or (tok[:1].isdigit() and "<" in tok)
            else tok
        )
        if not clean or clean in (".", ".."):
            continue
        if clean.startswith("-"):
            if not clean.startswith("--") and len(clean) > 2:
                for k in range(2, min(len(clean), 6)):
                    joined = _resolve_under_dir(base_dir, clean[k:])
                    if is_secret_path_or_glob(joined):
                        return joined
            continue
        joined = _resolve_under_dir(base_dir, clean)
        if is_secret_path_or_glob(joined):
            return joined
    if prog in ("sed", "gsed"):
        for script in sed_scripts(toks[1:]):
            for op, arg in iter_sed_cmds(script):
                if op in ("r", "R") and arg:
                    joined = _resolve_under_dir(base_dir, arg)
                    if is_secret_path_or_glob(joined):
                        return joined
    return None


def _cd_recursive_hit(moved_root: str, prog: str, args: list[str], *, confined: bool) -> str | None:
    """Check recursive readers after ``cd <moved_root>`` with relative paths resolved under it."""
    if prog in _GREP_NAMES:
        resolved = [
            _resolve_under_dir(moved_root, t) if idx > 0 and not t.startswith("-") else t
            for idx, t in enumerate(args)
        ]
        if _check_grep(prog, args, confined=confined, allow_cwd_exclude=False) or _check_grep(
            prog, resolved, confined=confined, allow_cwd_exclude=False
        ):
            return f"cd {moved_root} && {prog} -r"
    if prog in ("tar", "gtar"):
        resolved = [
            _resolve_under_dir(moved_root, t) if idx > 0 and not t.startswith("-") else t
            for idx, t in enumerate(args)
        ]
        if _check_tar(args, confined=confined, allow_cwd_exclude=False) or _check_tar(
            resolved, confined=confined, allow_cwd_exclude=False
        ):
            return f"cd {moved_root} && tar -c"
    if prog == "zip":
        resolved = [
            _resolve_under_dir(moved_root, t) if idx > 0 and not t.startswith("-") else t
            for idx, t in enumerate(args)
        ]
        if _check_zip(args, confined=confined, allow_cwd_exclude=False) or _check_zip(
            resolved, confined=confined, allow_cwd_exclude=False
        ):
            return f"cd {moved_root} && zip -r"
    if prog in ("rg", "ag"):
        return f"cd {moved_root} && {prog}"
    if prog in ("find", "gfind"):
        if _check_find(args, confined=confined, moved_root=moved_root):
            return f"cd {moved_root} && find -exec"
    return None


def cd_secret_root_refusal(
    segment_tokens: list[list[str]], *, confined: bool = False
) -> str | None:
    """Refuse ``cd <secret_root>`` followed by secret reads (``cd /proc/self && cat environ``,
    ``cd ~/.kube && cat config``) or recursive reads (``cd ~ && grep -r '' .config``)."""
    moved_root: str | None = None
    prev_root: str | None = None
    dir_stack: list[str | None] = []
    for toks in segment_tokens:
        outer = _outer_program_and_args(toks)
        if outer is None:
            continue
        prog, args = outer
        if prog == "popd":
            prev_root = moved_root
            moved_root = dir_stack.pop() if dir_stack else None
            continue
        if prog in ("cd", "pushd"):
            if prog == "cd" and args[:1] == ["-"]:
                moved_root, prev_root = prev_root, moved_root
                continue
            if prog == "pushd":
                dir_stack.append(moved_root)
            prev_root = moved_root
            moved_root = _cd_secret_target(toks, confined=confined, prev_root=moved_root)
            continue
        if moved_root is None:
            continue
        if hit := _cd_relative_operand_hit(moved_root, prog, toks):
            return f"cd {moved_root} && {prog} {hit}"
        if hit := _cd_recursive_hit(moved_root, prog, args, confined=confined):
            return hit
    return None


def recursive_secret_refusal(
    segment: str, tokens: list[str], program: str, *, confined: bool = False
) -> str | None:
    """Return the offending construct when ``segment`` runs an unguarded recursive read (R1c)."""
    outer = _outer_program_and_args(tokens)
    if outer is None:
        return None
    outer_prog, outer_args = outer
    if outer_prog in ("find", "gfind"):
        return _check_find(outer_args, confined=confined)
    if outer_prog == "rg":
        return _check_rg(outer_args)
    if outer_prog == "ag":
        return _check_ag(outer_args)
    if outer_prog in _GREP_NAMES:
        return _check_grep(outer_prog, outer_args, confined=confined)
    if outer_prog in ("tar", "gtar"):
        return _check_tar(outer_args, confined=confined)
    return _check_zip(outer_args, confined=confined) if outer_prog == "zip" else None
