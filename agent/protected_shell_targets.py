"""Write-program operand target extractors for :mod:`agent.protected_shell` (PRD-089 OP-R3).

Pure-text argument scanners for copy-like commands (``cp``, ``mv``, ``install``, ``ln``,
``rsync``), in-place editors (``sed``, ``gsed``, ``perl``), and ``truncate``.
"""

from __future__ import annotations

import posixpath
import re

from .shell_substitutions import has_dir_contents_source

_COPY_VAL_OPTS: dict[str, frozenset[str]] = {
    **dict.fromkeys(("cp", "mv", "ln"), frozenset({"-S", "--suffix"})),
    "install": frozenset({"-g", "-m", "-o", "-S", "--group", "--mode", "--owner", "--suffix"}),
    "rsync": frozenset(
        "-e -f -T --rsh --chmod --exclude --exclude-from --include --include-from "
        "--filter --compare-dest --copy-dest --link-dest --log-file --temp-dir --suffix".split()
    ),
}


def _scan_copy_short(
    tok: str,
    args: list[str],
    i: int,
    val_opts: frozenset[str],
    has_t: bool,
    target_dir: str | None,
    no_target_dir: bool,
) -> tuple[str | None, bool, int]:
    for j, ch in enumerate(tok[1:], 1):
        if has_t and ch == "T":
            no_target_dir = True
        elif (has_t and ch == "t") or f"-{ch}" in val_opts:
            val: str | None = tok[j + 1 :] or None
            if val is None and i + 1 < len(args):
                i += 1
                val = args[i]
            if has_t and ch == "t" and val is not None:
                target_dir = val
            break
    return target_dir, no_target_dir, i


_PROTECTED_COPY_PARENT_RE = re.compile(
    r"(?:^|/)(?:_cockpit|_system|content(?:/[^/]+)?|profiles(?:/[^/]+)?|data(?:/erasure(?:/[^/]+)?)?)$"
)


def _resolve_copy_dests(
    prog: str,
    operands: list[str],
    target_dir: str | None,
    no_target_dir: bool,
    *,
    remove_sources: bool = False,
    cwd_prefix: str = "",
) -> list[str]:
    targets: list[str] = []
    dir_target: str | None = None
    srcs: list[str] = []
    if target_dir is not None:
        base_dir = target_dir.rstrip("/")
        dir_target, srcs = target_dir, operands
        targets.extend(f"{base_dir}/{posixpath.basename(s.rstrip('/'))}" for s in operands)
    elif len(operands) >= 2 and not no_target_dir:
        dest = operands[-1]
        dest_leaf = posixpath.basename(dest.rstrip("/")).casefold()
        norm_dest = posixpath.normpath(
            apply_cd_prefix(dest, cwd_prefix).replace("\\", "/")
        ).casefold()
        is_dir = (
            dest in (".", "..")
            or dest.endswith(("/", "/.", "/.."))
            or len(operands) > 2
            or dest_leaf in ("_cockpit", "_system")
            or bool(_PROTECTED_COPY_PARENT_RE.search(norm_dest))
        )
        if is_dir:
            dest_dir = dest.rstrip("/")
            dir_target, srcs = dest, operands[:-1]
            targets.extend(f"{dest_dir}/{posixpath.basename(s.rstrip('/'))}" for s in operands[:-1])
        else:
            targets.append(dest)
    elif operands:
        targets.append(operands[-1])
        if no_target_dir and len(operands) >= 2:
            norm_dest = posixpath.normpath(
                apply_cd_prefix(operands[-1], cwd_prefix).replace("\\", "/")
            ).casefold()
            if _PROTECTED_COPY_PARENT_RE.search(norm_dest):
                targets.append(f"{operands[-1].rstrip('/')}/*")
    if dir_target is not None and srcs:
        norm_dir = posixpath.normpath(
            apply_cd_prefix(dir_target, cwd_prefix).replace("\\", "/")
        ).casefold()
        if _PROTECTED_COPY_PARENT_RE.search(norm_dir) and any(
            has_dir_contents_source(s) for s in srcs
        ):
            targets.append(f"{dir_target.rstrip('/')}/*")
    if prog == "mv" or remove_sources:
        targets.extend(operands if target_dir is not None else operands[:-1])
    return targets


def copy_like_targets(prog: str, args: list[str], *, cwd_prefix: str = "") -> list[str]:
    """Return destination (and ``mv`` / ``rsync --remove-source-files`` source) operands."""
    val_opts = _COPY_VAL_OPTS.get(prog, frozenset())
    has_t = prog != "rsync"
    operands: list[str] = []
    target_dir: str | None = None
    no_target_dir = remove_sources = after_dash = False
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if after_dash or not tok.startswith("-") or tok == "-":
            operands.append(tok)
        elif tok == "--":
            after_dash = True
        elif tok.startswith("--"):
            flag, sep, val = tok.partition("=")
            if has_t and flag == "--no-target-directory":
                no_target_dir = True
            elif not has_t and flag == "--remove-source-files":
                remove_sources = True
            elif has_t and len(flag) >= 8 and "--target-directory".startswith(flag):
                if sep:
                    target_dir = val
                elif i + 1 < n:
                    i += 1
                    target_dir = args[i]
            elif not sep and i + 1 < n and flag in val_opts:
                i += 1
        else:
            target_dir, no_target_dir, i = _scan_copy_short(
                tok, args, i, val_opts, has_t, target_dir, no_target_dir
            )
        i += 1
    return _resolve_copy_dests(
        prog,
        operands,
        target_dir,
        no_target_dir,
        remove_sources=remove_sources,
        cwd_prefix=cwd_prefix,
    )


def _skip_sed_bracket(script: str, start: int, m: int) -> int:
    k = start + 1
    if k < m and script[k] in "^!":
        k += 1
    if k < m and script[k] == "]":
        k += 1
    while k < m and script[k] != "]":
        if script[k] == "[" and script[k + 1 : k + 2] in (":", "=", "."):
            end = script.find(f"{script[k + 1]}]", k + 2)
            if end != -1:
                k = end + 2
                continue
        k += 1
    return k + 1 if k < m else m


def _skip_sed_delimited(script: str, start: int, delim: str) -> int:
    """Return index just past ``delim`` in ``script[start:]``, honoring escapes and ``[...]``."""
    k, m = start, len(script)
    while k < m:
        if script[k] == "\\" and k + 1 < m:
            k += 2
            continue
        if delim != "[" and script[k] == "[":
            k = _skip_sed_bracket(script, k, m)
            continue
        if script[k] == delim:
            return k + 1
        k += 1
    return m


def _read_sed_w_file(script: str, start: int) -> tuple[str, int]:
    """Read filename argument after a ``sed`` ``w`` / ``W`` command until `;`, `}`, newline."""
    k, m = start, len(script)
    while k < m and script[k] in " \t":
        k += 1
    end = k
    while end < m and script[end] not in ";}\r\n":
        end += 1
    return script[k:end].strip(), end


def _consume_sed_cmd(script: str, i: int, n: int, targets: list[str]) -> int:
    """Scan one ``sed`` command past whitespace/addresses and record any ``w``/``W`` target."""
    cmd = script[i]
    i += 1
    if cmd in ("s", "y") and i < n:
        delim = script[i]
        i = _skip_sed_delimited(script, _skip_sed_delimited(script, i + 1, delim), delim)
        if cmd == "s":
            while i < n and script[i] not in ";}\r\n":
                if script[i] in ("w", "W"):
                    fname, i = _read_sed_w_file(script, i + 1)
                    if fname:
                        targets.append(fname)
                    return i
                i += 1
        return i
    if cmd in ("w", "W"):
        fname, i = _read_sed_w_file(script, i)
        if fname:
            targets.append(fname)
        return i
    while i < n and script[i] not in ";}\r\n":
        i += 1
    return i


def _extract_sed_w_targets(script: str) -> list[str]:
    """Extract output filenames from ``sed`` ``w`` / ``W`` commands and ``s/.../.../w file``."""
    targets: list[str] = []
    i, n = 0, len(script)
    while i < n:
        while i < n and script[i] in " \t\r\n;{}0123456789,$!+~":
            i += 1
        if i < n and script[i] == "/":
            i = _skip_sed_delimited(script, i + 1, "/")
            while i < n and script[i] in "IM":
                i += 1
        elif i < n and script[i] == "\\" and i + 1 < n:
            i = _skip_sed_delimited(script, i + 2, script[i + 1])
            while i < n and script[i] in "IM":
                i += 1
        elif i < n:
            i = _consume_sed_cmd(script, i, n, targets)
    return targets


def _scan_sed_short(
    prog: str, tok: str, args: list[str], i: int, sed_scripts: list[str]
) -> tuple[bool, bool, bool, int]:
    """Scan a short-option cluster for ``sed``/``gsed``/``perl`` without misreading suffixes/files."""
    inplace = saw_expr = saw_loop = False
    expr_opts = ("e", "E") if prog == "perl" else ("e", "f")
    n = len(args)
    for j, ch in enumerate(tok[1:], 1):
        if ch == "i":
            inplace = True
            if prog in ("sed", "gsed") and tok == "-i" and i + 1 < n and args[i + 1] == "":
                i += 1
            break  # in sed/perl `-i<suffix>`, anything after `i` is backup extension, not flags
        if ch in expr_opts:
            saw_expr = True
            inline = tok[j + 1 :]
            if inline:
                if prog in ("sed", "gsed") and ch == "e":
                    sed_scripts.append(inline)
            elif i + 1 < n:
                i += 1
                if prog in ("sed", "gsed") and ch == "e":
                    sed_scripts.append(args[i])
            break  # `-fmy.cf` / `-es/a/b/` owns remainder of token; `-f file` consumed next token
        if prog == "perl" and ch in ("p", "n"):
            saw_loop = True
    return inplace, saw_expr, saw_loop, i


def sed_perl_inplace_targets(prog: str, args: list[str]) -> list[str]:
    """Return file operands for ``-i`` / ``--in-place`` and ``sed`` ``w`` write targets."""
    inplace = saw_expr = saw_loop = after_dash = False
    operands: list[str] = []
    sed_scripts: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if not after_dash and tok == "--":
            after_dash = True
        elif not after_dash and tok.startswith("--") and len(tok) > 2:
            flag, sep, val = tok.partition("=")
            if len(flag) >= 5 and "--in-place".startswith(flag):
                inplace = True
            elif len(flag) >= 5 and ("--expression".startswith(flag) or "--file".startswith(flag)):
                saw_expr = True
                if not sep and i + 1 < n:
                    i += 1
                    val = args[i]
                if prog in ("sed", "gsed") and flag.startswith("--e"):
                    sed_scripts.append(val)
        elif not after_dash and tok.startswith("-") and len(tok) > 1:
            in_i, expr_i, loop_i, i = _scan_sed_short(prog, tok, args, i, sed_scripts)
            inplace = inplace or in_i
            saw_expr = saw_expr or expr_i
            saw_loop = saw_loop or loop_i
        else:
            operands.append(tok)
        i += 1
    if prog in ("sed", "gsed") and not saw_expr and operands:
        sed_scripts.append(operands[0])
    targets: list[str] = (
        (operands if (inplace and (saw_expr or (prog == "perl" and saw_loop))) else operands[1:])
        if inplace
        else []
    )
    if prog in ("sed", "gsed"):
        for script in sed_scripts:
            targets.extend(_extract_sed_w_targets(script))
    return targets


def truncate_targets(args: list[str]) -> list[str]:
    """Return file operands for ``truncate``."""
    targets: list[str] = []
    after_dash = False
    it = iter(args)
    for tok in it:
        if not after_dash and tok == "--":
            after_dash = True
        elif not after_dash and tok in ("-s", "--size", "-r", "--reference"):
            next(it, None)
        elif after_dash or not tok.startswith("-") or tok == "-":
            targets.append(tok)
    return targets


def tee_targets(args: list[str]) -> list[str]:
    """Return file operands for ``tee``, respecting ``--`` end-of-options markers."""
    targets: list[str] = []
    after_dash = False
    for tok in args:
        if not after_dash and tok == "--":
            after_dash = True
        elif after_dash or not tok.startswith("-"):
            targets.append(tok)
    return targets


_FIND_NAME_FLAGS = frozenset(
    {"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-lname", "-ilname"}
)
_FIND_REGEX_FLAGS = frozenset({"-regex", "-iregex"})
_FIND_PRE_PATH_FLAGS = frozenset({"-H", "-L", "-P", "-E", "-s", "-X", "-x", "-d"})
_FIND_LOGIC_OPS = frozenset({"!", "-not", "-o", "-or", "-prune"})
_PROTECTED_FIND_ROOT_RE = re.compile(
    r"(?:^|/)(?:_cockpit|_system|content|content/[^/]+|profiles|profiles/[^/]+|data|data/erasure(?:/[^/]+)?)$"
)
_NON_OUTPUT_SHORT_O = frozenset(
    "grep egrep fgrep rg ag ack ugrep pytest py.test unzip pg_ctl "
    "ssh scp sftp rsync mount umount ps lsof stat git diff ls find xargs".split()
)


def uses_short_o_output(prog: str, args: list[str]) -> bool:
    """True when ``prog`` interprets ``-o`` as a file output option rather than match/override."""
    if prog in _NON_OUTPUT_SHORT_O:
        return False
    if prog in ("uv", "python", "python3"):
        return not any(t.rsplit("/", 1)[-1].casefold() in _NON_OUTPUT_SHORT_O for t in args[:6])
    return True


def advance_cd(prog: str, args: list[str], cwd: str, cwd_stack: list[str]) -> str:
    """Update pure-text directory tracking across ``cd``/``pushd``/``popd`` without reading disk."""
    if prog in ("cd", "pushd"):
        idx = 0
        while (
            idx < len(args)
            and args[idx] != "--"
            and args[idx].startswith("-")
            and len(args[idx]) > 1
        ):
            idx += 1
        if idx < len(args) and args[idx] == "--":
            idx += 1
        if idx < len(args):
            if prog == "pushd":
                cwd_stack.append(cwd)
            return resolve_cd_path(cwd, args[idx])
    if prog == "popd" and cwd_stack:
        return cwd_stack.pop()
    return cwd


def _regex_to_glob(expr: str) -> str:
    """Convert a POSIX/GNU ``find -regex`` pattern into a conservative glob pattern."""
    s = expr.lstrip("^").rstrip("$")
    s = s.replace(".*", "*").replace(".+", "?*")
    s = re.sub(r"\\([._\-/])", r"\1", s)
    s = re.sub(
        r"\\\(([^()]*\\\|[^()]*)\\\)", lambda m: "{" + m.group(1).replace("\\|", ",") + "}", s
    )
    s = re.sub(r"\(([^()]*\|[^()]*)\)", lambda m: "{" + m.group(1).replace("|", ",") + "}", s)
    s = re.sub(r"([^\[\]\\])\?", r"{\1,}", s)
    s = re.sub(r"([^\[\]\\])\+", r"\1*", s)
    return s.replace("\\(", "").replace("\\)", "")


def _find_search_paths(find_words: list[str]) -> tuple[list[str], int]:
    """Extract search roots before the primary expression, defaulting to ``['.']`` when omitted."""
    search_paths: list[str] = []
    i, n = 1, len(find_words)  # skip leading `find`/`gfind`
    while i < n:
        tok = find_words[i]
        if tok == "-D" and i + 1 < n:
            i += 2
        elif tok == "-f" and i + 1 < n:
            search_paths.append(find_words[i + 1])
            i += 2
        elif tok in _FIND_PRE_PATH_FLAGS or tok.startswith("-O"):
            i += 1
        else:
            break
    while i < n and not find_words[i].startswith(("-", "(", "!")):
        search_paths.append(find_words[i])
        i += 1
    return (search_paths or ["."]), i


def _is_protected_find_root(sp: str, cwd_prefix: str) -> bool:
    """True when ``sp`` (resolved pure-text against ``cwd_prefix``) enters a protected directory."""
    eff = apply_cd_prefix(sp, cwd_prefix)
    norm_sp = posixpath.normpath(eff.replace("\\", "/")).casefold()
    return bool(_PROTECTED_FIND_ROOT_RE.search(norm_sp))


def find_pattern_targets(find_words: list[str], *, cwd_prefix: str = "") -> list[str]:
    """Extract search paths + ``-name``/``-path``/``-regex`` predicate targets from a ``find`` call."""
    search_paths, i = _find_search_paths(find_words)
    patterns: list[str] = []
    has_logic_op = False
    n = len(find_words)
    while i < n:
        tok = find_words[i]
        if tok in _FIND_LOGIC_OPS:
            has_logic_op = True
            i += 1
        elif tok in _FIND_NAME_FLAGS and i + 1 < n:
            patterns.append(find_words[i + 1])
            i += 2
        elif tok in _FIND_REGEX_FLAGS and i + 1 < n:
            patterns.append(_regex_to_glob(find_words[i + 1]))
            i += 2
        else:
            i += 1
    if not patterns or has_logic_op:
        return [
            f"{sp.rstrip('/')}/*" for sp in search_paths if _is_protected_find_root(sp, cwd_prefix)
        ]
    out: list[str] = []
    for pat in patterns:
        out.append(pat)
        clean_pat = pat.lstrip("/")
        for sp in search_paths:
            if sp and sp != ".":
                out.append(f"{sp.rstrip('/')}/{clean_pat}")
            if _is_protected_find_root(sp, cwd_prefix):
                out.append(f"{sp.rstrip('/')}/**/{clean_pat}")
                if "_cockpit" in pat.casefold() or "_system" in pat.casefold():
                    out.append(f"{sp.rstrip('/')}/*")
    return out


def xargs_placeholder(args: list[str]) -> str | None:
    """Return replacement placeholder string for ``xargs -I<r>`` / ``-J<r>``, or ``None``."""
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok == "--" or not tok.startswith("-"):
            return None
        if tok in ("-I", "-J") and i + 1 < n:
            return args[i + 1]
        if len(tok) > 2 and tok[:2] in ("-I", "-J"):
            return tok[2:]
        if tok in ("-L", "-n", "-P", "-R", "-S", "-s", "-d", "-E", "-a") and i + 1 < n:
            i += 2
            continue
        i += 1
    return None


def resolve_cd_path(cwd_prefix: str, target: str) -> str:
    """Resolve a pure-text ``cd <target>`` update relative to ``cwd_prefix``."""
    clean = target.replace("\\", "/").strip()
    if not clean or clean == "-":
        return ""
    if clean.startswith("/"):
        norm = posixpath.normpath(clean)
        return "" if norm == "." else norm
    combined = f"{cwd_prefix}/{clean}" if cwd_prefix else clean
    norm = posixpath.normpath(combined)
    return "" if norm == "." else norm


def apply_cd_prefix(dest: str, cwd_prefix: str) -> str:
    """Prepend ``cwd_prefix`` to a relative destination path without touching the disk."""
    if not cwd_prefix or not dest or dest.startswith(("/", "~")):
        return dest
    return f"{cwd_prefix.rstrip('/')}/{dest}"
