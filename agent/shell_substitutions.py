"""Rewrites a shell command goes through before its places are read (split out of ``shell_paths``).

``normalise_for_paths`` empties the heredoc BODIES the shell never executes (data, not commands) and
drops stream plumbing (``2>&1``);
``extract_substitutions`` pulls ``$( )`` and backtick bodies out as commands of their own and leaves a
placeholder that cannot resolve to a place. Pure; the backslash-newline join already happened in
``shell_normalise.normalise``.
"""

from __future__ import annotations

import re

from .ledger_guard import _BRACE_CAP, TooMany
from .shell_indirection import PY_M_CLUSTER_RE
from .shell_normalise import blank_heredoc_data
from .shell_split import read_until_close, redirect_joins

#: 2>&1, >&2, 2>&-: stream plumbing, not a place (``normalise`` spaces it as ``2>& 1``)
_FD_DUP = re.compile(r"(?<!\d)\d*>&[ \t]*(?:\d+|-)(?![^\s;&|()<>])")
_FD_PREFIX = re.compile(r"(?<![\w\-])\d+(?=[<>])")  # the 2 in 2>file


def normalise_for_paths(command: str) -> str:
    command = blank_heredoc_data(command)  # `command` is already `shell_normalise.normalise`d
    command = _FD_DUP.sub(" ", command)
    command = command.replace("&>>", ">>").replace("&>", ">")
    return _FD_PREFIX.sub("", command)


_SUBST = "$SUBST"  # what a command substitution leaves in the outer command: unresolvable by design


def quote_step(
    ch: str, in_single: bool, in_double: bool, escaped: bool, *, allow_single: bool = True
) -> tuple[bool, bool, bool, bool]:
    """Return ``(in_single, in_double, escaped, opaque)`` after scanning one shell character."""
    if escaped:
        return in_single, in_double, False, True
    if ch == "\\" and not in_single:
        return in_single, in_double, True, True
    if ch == "'" and allow_single and not in_double:
        return not in_single, in_double, False, True
    if ch == '"' and not in_single:
        return in_single, not in_double, False, True
    return in_single, in_double, False, in_single or in_double


def extract_substitutions(
    command: str, *, indexed: bool = False, proc_subst: bool = False
) -> tuple[str, list[str]]:
    """``(outer command with each substitution replaced by a placeholder, the inner commands)``.

    The placeholder contains ``$``, so as an operand of a program that takes files it cannot be resolved
    and the command is refused; as an operand of ``echo`` or a script it is never checked, and the inner
    command is judged on its own. Single quotes suppress substitution, as in the shell; double quotes do not.
    When ``indexed`` is True, placeholders encode each inner index; ``proc_subst`` also lifts
    ``<(...)`` / ``>(...)`` bodies so redirected/copied writes inside them are evaluated in cwd context.
    Quote and backslash tracking matches :func:`agent.shell_split.split_segments`: ``'...'`` inside
    ``"..."`` stays double-quoted, and ``\\`` escapes outside single quotes (including inside double
    quotes, so ``\\"``, ``\\\\``, ``\\$``, and ``\\` `` stay literal).
    """
    outer: list[str] = []
    inner: list[str] = []
    in_single = in_double = escaped = False
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if escaped:
            outer.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            outer.append(ch)
            escaped = True
            i += 1
            continue
        if (
            not in_single
            and not in_double
            and proc_subst
            and ch in "<>"
            and command[i + 1 : i + 2] == "("
        ):
            body, i = read_until_close(command, i + 2, "(", ")")
            inner.append(body)
            outer.append(f"/dev/fd/__GTM_PROC_{len(inner) - 1}__" if indexed else "/dev/fd/procsub")
            continue
        if not in_single and ch == "`":
            body, i = read_until_close(command, i + 1, "", "`")
            inner.append(body)
            outer.append(f"$__GTM_SUB_{len(inner) - 1}__" if indexed else _SUBST)
            continue
        if not in_single and ch == "$" and command[i + 1 : i + 2] == "(":
            body, i = read_until_close(command, i + 2, "(", ")")
            inner.append(body)
            outer.append(f"$__GTM_SUB_{len(inner) - 1}__" if indexed else _SUBST)
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        outer.append(ch)
        i += 1
    return "".join(outer), inner


_BRACE_SEQ_RE = re.compile(r"^(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?$")
_BRACE_RANGE_EXPAND_CAP = 64
_POSIX_CLASS_MAP: dict[str, str] = {
    "[:lower:]": "a-z",
    "[:upper:]": "a-z",
    "[:alpha:]": "a-z",
    "[:digit:]": "0-9",
    "[:alnum:]": "0-9a-z",
    "[:word:]": "0-9a-z_",
    "[:xdigit:]": "0-9a-f",
    "[:space:]": " \t",
    "[:blank:]": " \t",
}
_POSIX_SUB_RE = re.compile(r"\[:[^:\]]+:\]|\[=[^=\]]+=\]|\[\.[^.\]]+\.\]")


def bracket_end(pat: str, i: int) -> int | None:
    """Closing ``]`` index for a glob character class at ``pat[i] == '['``, honoring POSIX classes."""
    j, n = i + 1, len(pat)
    if j < n and pat[j] in "!^":
        j += 1
    if j < n and pat[j] == "]":
        j += 1
    while j < n and pat[j] != "]":
        if pat[j] == "[" and pat[j + 1 : j + 2] in (":", "=", "."):
            close = pat.find(f"{pat[j + 1]}]", j + 2)
            if close != -1:
                j = close + 2
                continue
        j += 1
    return j if j < n else None


def fnmatch_glob(pat: str) -> str:
    """Translate shell ``[^...]`` and POSIX character classes into ``fnmatch`` patterns."""
    out: list[str] = []
    i, n = 0, len(pat)
    while i < n:
        if pat[i] == "[" and (end := bracket_end(pat, i)) is not None:
            inner = pat[i + 1 : end]
            if inner.startswith("^"):
                inner = "!" + inner[1:]
            negated = inner.startswith("!")
            if inner == "[:punct:]":
                out.append("[_.-]")
                i = end + 1
                continue
            if inner in ("[:ascii:]", "[:graph:]", "[:print:]"):
                out.append("?")
                i = end + 1
                continue
            if "[:" in inner or "[=" in inner or "[." in inner:
                inner = _POSIX_SUB_RE.sub(
                    lambda m: _POSIX_CLASS_MAP.get(m.group(0).casefold(), "\x00"),
                    inner,
                )
                if "\x00" in inner:
                    out.append("?" if negated else "*")
                    i = end + 1
                    continue
            out.append(f"[{inner}]")
            i = end + 1
        else:
            out.append(pat[i])
            i += 1
    return "".join(out)


def _expand_seq_items(start_s: str, end_s: str, step_s: str | None) -> list[str] | None:
    if start_s.isalpha() and end_s.isalpha() and len(start_s) == 1 and len(end_s) == 1:
        a, b = ord(start_s), ord(end_s)
        step = max(1, abs(int(step_s))) if step_s else 1
        if abs(b - a) // step + 1 > _BRACE_RANGE_EXPAND_CAP:
            return ["*"]
        signed = step if b >= a else -step
        return [chr(c) for c in range(a, b + (1 if signed > 0 else -1), signed)]
    if start_s.lstrip("-").isdigit() and end_s.lstrip("-").isdigit():
        a, b = int(start_s), int(end_s)
        step = max(1, abs(int(step_s))) if step_s else 1
        if abs(b - a) // step + 1 > _BRACE_RANGE_EXPAND_CAP:
            return ["*"]
        pad = (
            max(len(start_s), len(end_s))
            if (
                (start_s.startswith("0") and len(start_s) > 1)
                or (end_s.startswith("0") and len(end_s) > 1)
            )
            else 0
        )
        signed = step if b >= a else -step
        return [
            f"{v:0{pad}d}" if pad else str(v)
            for v in range(a, b + (1 if signed > 0 else -1), signed)
        ]
    return None


def expand_braces(token: str) -> list[str]:
    """Expand bash/zsh comma braces ``{a,b}`` and sequence ranges ``{a..b}`` / ``{0..9}``."""
    pos = 0
    while (start := token.find("{", pos)) != -1:
        depth, commas, end = 0, [], -1
        for i in range(start, len(token)):
            ch = token[i]
            depth += ch == "{"
            depth -= ch == "}"
            if ch == "," and depth == 1:
                commas.append(i)
            if depth == 0:
                end = i
                break
        if end == -1:
            return [token]
        if commas:
            cuts = [start, *commas, end]
            choices = [token[a + 1 : b] for a, b in zip(cuts, cuts[1:], strict=False)]
        elif (m := _BRACE_SEQ_RE.fullmatch(token[start + 1 : end])) and (
            seq := _expand_seq_items(m.group(1), m.group(2), m.group(3))
        ) is not None:
            choices = seq
        else:
            pos = end + 1
            continue
        out: list[str] = []
        prefix, suffix = token[:start], token[end + 1 :]
        for item in choices:
            out.extend(expand_braces(prefix + item + suffix))
            if len(out) > _BRACE_CAP:
                raise TooMany
        return out
    return [token]


def split_command_ops(command: str) -> list[tuple[str, str]]:
    """Split ``command`` into ``(preceding_op, segment_text)`` preserving operator order."""
    out: list[tuple[str, str]] = []
    cur: list[str] = []
    last_op = ""
    in_single = in_double = escaped = after_redirect = False
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if escaped:
            cur.append(ch)
            escaped = after_redirect = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            cur.append(ch)
            escaped = True
            i += 1
            continue
        joins = redirect_joins(command, i, after_redirect)
        after_redirect = ch in "<>" and not in_single and not in_double
        if not in_single and not in_double and ch in "<>" and command[i + 1 : i + 2] == "(":
            body, nxt = read_until_close(command, i + 2, "(", ")")
            cur.append(command[i:nxt])
            i, after_redirect = nxt, False
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double and not joins:
            op = ""
            if command.startswith(("&&", "||", "|&"), i):
                op = command[i : i + 2]
            elif ch in ";|&\n()":
                op = ch
            if op:
                out.append((last_op, "".join(cur)))
                cur = []
                last_op = op
                i += len(op)
                continue
        cur.append(ch)
        i += 1
    out.append((last_op, "".join(cur)))
    return out


_PRINTF_SPEC_RE = re.compile(r"%([-+ #0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[diouxXeEfFgGaAcspbn]|%)")
_PRINTF_ESC_RE = re.compile(
    r"\\(x[0-9a-fA-F]{1,2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|0[0-7]{1,3}|[0-7]{1,3}|[abefnrtv\\])"
)
_PRINTF_SIMPLE_ESC = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
}


def _decode_printf_escapes(text: str) -> str:
    """Decode POSIX ``printf`` backslash, octal (``\\0NNN``/``\\NNN``), and hex/unicode escapes."""

    def _sub(match: re.Match[str]) -> str:
        esc = match.group(1)
        if esc in _PRINTF_SIMPLE_ESC:
            return _PRINTF_SIMPLE_ESC[esc]
        if esc[0] in ("x", "u", "U"):
            cp = int(esc[1:], 16)
            return chr(cp) if cp <= 0x10FFFF else match.group(0)
        return chr(int(esc, 8))

    return _PRINTF_ESC_RE.sub(_sub, text)


def expand_printf_tokens(args: list[str]) -> list[str]:
    """Evaluate a pure-text ``printf FORMAT [ARGS...]`` invocation into pipeline tokens."""
    idx = 2 if args[:1] == ["-v"] and len(args) > 1 else 0
    if args[idx : idx + 1] == ["--"]:
        idx += 1
    if idx >= len(args):
        return []
    fmt, vals = args[idx], args[idx + 1 :]
    if "%" not in fmt or not vals:
        return [tok for v in (vals or [fmt]) for tok in _decode_printf_escapes(v).split()]
    rendered: list[str] = []
    pos, total, rounds = 0, len(vals), 0
    while (pos < total or rounds == 0) and rounds < 32:
        rounds += 1
        out: list[str] = []
        last = 0
        for m in _PRINTF_SPEC_RE.finditer(fmt):
            out.append(fmt[last : m.start()])
            out.append("%" if m.group(1) == "%" else (vals[pos] if pos < total else ""))
            pos += m.group(1) != "%"
            last = m.end()
        out.append(fmt[last:])
        rendered.append("".join(out))
        if pos == 0:
            break
    joined = _decode_printf_escapes("".join(rendered))
    return [tok for tok in joined.split() if tok]


def has_dir_contents_source(src: str) -> bool:
    """True when ``src`` (after brace expansion) names a directory-contents transfer (``/``, ``/.``, ``/*``)."""
    try:
        alts = expand_braces(src)
    except TooMany:
        return True
    return any(a in (".", "..") or a.endswith(("/", "/.", "/*")) for a in alts)


def json_tool_targets(args: list[str]) -> list[str]:
    """Return output file operands (2nd+ positional arg) for ``python -m json.tool``."""
    pos: list[str] = []
    i, n, after_dash = 0, len(args), False
    while i < n:
        tok = args[i]
        if not after_dash and tok == "--":
            after_dash = True
        elif not after_dash and tok == "--indent" and i + 1 < n:
            i += 2
            continue
        elif after_dash or not tok.startswith("-") or tok == "-":
            pos.append(tok)
        i += 1
    return pos[1:]


_ENV_SPLIT_SHORT = re.compile(r"-[A-Za-z]*S(.*)", re.DOTALL)
_PY_VAL_FLAGS = frozenset({"-W", "-X", "-Q", "--check-hash-based-pycs"})
_PY_GLUED_VAL_PREFIXES = ("-W", "-X", "-Q")
SHELL_INTERPRETERS = frozenset({"bash", "sh", "zsh", "dash", "ash", "ksh", "csh", "tcsh", "fish"})


def split_python_module_call(args: list[str]) -> tuple[str, list[str]] | None:
    """Return ``(module_token, rest_args)`` for ``python [flags] -m MOD [args]``, else ``None``."""
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok in ("-m", "--module"):
            return (args[i + 1], args[i + 2 :]) if i + 1 < n else None
        if tok.startswith("--module="):
            return tok[9:], args[i + 1 :]
        if tok in _PY_VAL_FLAGS and i + 1 < n:
            i += 2
        elif tok.startswith(_PY_GLUED_VAL_PREFIXES) and len(tok) > 2:
            i += 1
        elif m := PY_M_CLUSTER_RE.fullmatch(tok):
            return (
                (m.group(1), args[i + 1 :])
                if m.group(1)
                else ((args[i + 1], args[i + 2 :]) if i + 1 < n else None)
            )
        elif tok.startswith("-") and tok not in ("-", "--"):
            i += 1
        else:
            return None
    return None


def extract_env_split_string(args: list[str]) -> str | None:
    """Extract the command string argument passed to ``env -S`` / ``--split-string``."""
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tok):
            i += 1
            continue
        if tok == "--" or not tok.startswith("-"):
            return None
        if tok.startswith("--split-string="):
            return tok.split("=", 1)[1]
        if tok == "--split-string" and i + 1 < n:
            return args[i + 1]
        if m := _ENV_SPLIT_SHORT.fullmatch(tok):
            return m.group(1) or (args[i + 1] if i + 1 < n else None)
        if tok in ("-u", "--unset", "-C", "--chdir", "-P") and i + 1 < n:
            i += 2
            continue
        i += 1
    return None


def extract_shell_c_command(args: list[str]) -> str | None:
    """Extract command string from ``bash -c 'cmd'`` / ``bash -O extglob -c 'cmd'`` flags."""
    found: str | None = None
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok == "--" or not tok.startswith(("-", "+")) or len(tok) == 1:
            break
        if tok == "--command" and i + 1 < n:
            found = args[i + 1]
            break
        if tok.startswith("--command="):
            found = tok.split("=", 1)[1]
            break
        if not tok.startswith("--") and "c" in tok[1:]:
            pos = tok.index("c", 1)
            if pos + 1 < len(tok):
                found = tok[pos + 1 :]
            elif i + 1 < n:
                nxt = args[i + 1]
                found = args[i + 2] if (nxt == "--" and i + 2 < n) else nxt
            break
        i += 2 if tok in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file") and i + 1 < n else 1
    return found
