"""Linear-time ``sed`` script command scanner shared by operator and hosted classifiers.

Handles POSIX, BSD, and GNU ``sed`` addresses without regex backtracking:
- numeric, ``$``, step (``1~2``), offset (``+1``), and comma-separated ranges (including 16 KB
  ``1,1,...e`` stress inputs in O(N) time);
- ``/regex/`` and alternate-delimiter ``\\<d>regex<d>`` addresses (``\\%pat%``) with POSIX ``[...]``
  bracket expressions (``/[^/]/``) and GNU ``I``/``M`` modifiers;
- negated addresses (``!r``, ``!w``, ``!e``), zero-or-more spaces after ``r``/``R``/``w``/``W``/``e``
  (``1r.env``, ``1eid``, ``/nomatch/!r .env``), and ``s<d>pat<d>repl<d>flags`` ``e``/``w`` flags
  (including numeric-addressed ``1s/.*/pwn/w out`` and ``1s/.*/id/e``).

Pure text-only leaf module: stdlib only, never touches the filesystem or spawns subprocesses.
"""

from __future__ import annotations

__all__ = ["iter_sed_cmds", "sed_runs_exec", "sed_scripts"]


def _skip_bracket(script: str, i: int, no_close: set[str]) -> int:
    """Advance past a POSIX ``[...]`` regex bracket expression in O(N) (no repeated EOF scans)."""
    n = len(script)
    if i < n and script[i] == "^":
        i += 1
    if i < n and script[i] == "]":
        i += 1
    while i < n:
        ch = script[i]
        if ch == "\n":
            return i
        if ch == "[" and i + 1 < n and script[i + 1] in (":", ".", "="):
            marker = script[i + 1]
            if marker not in no_close:
                end = script.find(f"{marker}]", i + 2)
                if end != -1:
                    i = end + 2
                    continue
                no_close.add(marker)
        if ch == "]":
            return i + 1
        i += 1
    return n


def _skip_delimited(
    script: str, i: int, delim: str, *, in_regex: bool = False, no_close: set[str] | None = None
) -> int:
    """Advance past a delimited span starting right after the opening ``delim``."""
    n = len(script)
    if no_close is None:
        no_close = set()
    while i < n:
        ch = script[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if in_regex and ch == "[" and delim != "[":
            i = _skip_bracket(script, i + 1, no_close)
            continue
        if ch == delim:
            return i + 1
        if ch == "\n":
            return i
        i += 1
    return n


def _skip_one_addr(script: str, i: int, no_close: set[str]) -> int:
    """Advance past a single sed address (line number, ``$``, ``/pat/``, ``\\<d>pat<d>``)."""
    n = len(script)
    if i >= n:
        return i
    ch = script[i]
    if ch == "$":
        return i + 1
    if ch.isdigit() or ch in ("+", "~"):
        while i < n and (script[i].isdigit() or script[i] in ("+", "~")):
            i += 1
        return i
    if ch == "/":
        j = _skip_delimited(script, i + 1, "/", in_regex=True, no_close=no_close)
        while j < n and script[j] in ("I", "M"):
            j += 1
        return j
    if ch == "\\" and i + 1 < n and script[i + 1] != "\n":
        j = _skip_delimited(script, i + 2, script[i + 1], in_regex=True, no_close=no_close)
        while j < n and script[j] in ("I", "M"):
            j += 1
        return j
    return i


def _skip_addresses(script: str, i: int, no_close: set[str]) -> int:
    """Skip comma-separated addresses, spaces, and ``!`` negations before a sed command letter."""
    n = len(script)
    while i < n:
        while i < n and script[i] in (" ", "\t"):
            i += 1
        nxt = _skip_one_addr(script, i, no_close)
        if nxt == i:
            break
        i = nxt
        while i < n and script[i] in (" ", "\t"):
            i += 1
        if i < n and script[i] == ",":
            i += 1
            continue
        break
    while i < n and script[i] in (" ", "\t", "!"):
        i += 1
    return i


def _scan_sub_cmd(script: str, i: int, found: list[tuple[str, str]], no_close: set[str]) -> int:
    """Scan ``s<d>pat<d>repl<d>flags`` in O(N) for any POSIX delimiter (not ``\\n`` or ``\\``)."""
    n = len(script)
    if i + 1 >= n:
        return n
    d = script[i + 1]
    if d in ("\n", "\\"):
        while i < n and script[i] not in (";", "{", "}", "\n"):
            i += 1
        return i
    pos = _skip_delimited(script, i + 2, d, in_regex=True, no_close=no_close)
    if pos <= i + 2 or script[pos - 1] != d:
        return pos
    pos = _skip_delimited(script, pos, d, in_regex=False, no_close=no_close)
    if pos > n or script[pos - 1] != d:
        return pos
    # Scan substitution flags until separator.
    while pos < n and script[pos] not in (";", "{", "}", "\n"):
        fch = script[pos]
        if fch == "e":
            found.append(("e", ""))
            pos += 1
            continue
        if fch == "w":
            end = pos + 1
            while end < n and script[end] not in ("\n", ";", "}"):
                end += 1
            found.append(("w", script[pos + 1 : end].strip()))
            return end
        pos += 1
    return pos


def _skip_to_cmd_end(script: str, i: int, no_close: set[str]) -> int:
    """Advance to the next command separator (``;``, ``{``, ``}``, ``\\n``), skipping ``y<d>..<d>``."""
    n = len(script)
    if i < n and script[i] == "y" and i + 1 < n:
        d = script[i + 1]
        if d not in ("\n", "\\"):
            i = _skip_delimited(script, i + 2, d, no_close=no_close)
            i = _skip_delimited(script, i, d, no_close=no_close)
    while i < n and script[i] not in (";", "{", "}", "\n"):
        i += 1
    return i


def iter_sed_cmds(script: str) -> list[tuple[str, str]]:
    """Return ``[(op, arg), ...]`` for every ``r``/``R``/``w``/``W``/``e`` (and ``s///w|e``) in ``script``."""
    found: list[tuple[str, str]] = []
    no_close: set[str] = set()
    i, n = 0, len(script)
    while i < n:
        while i < n and script[i] in (" ", "\t", ";", "{", "}", "\n"):
            i += 1
        if i >= n:
            break
        i = _skip_addresses(script, i, no_close)
        if i >= n:
            break
        cmd = script[i]
        if cmd == "s":
            i = _scan_sub_cmd(script, i, found, no_close)
            continue
        if cmd == "e":
            end = _skip_to_cmd_end(script, i + 1, no_close)
            found.append(("e", script[i + 1 : end].strip()))
            i = end
            continue
        if cmd in ("r", "R", "w", "W"):
            end = i + 1
            while end < n and script[end] not in ("\n", ";", "}"):
                end += 1
            found.append((cmd, script[i + 1 : end].strip()))
            i = end
            continue
        i = _skip_to_cmd_end(script, i, no_close)
    return found


def sed_runs_exec(script: str) -> bool:
    """True when ``script`` uses GNU ``sed`` ``e`` command or ``s///e`` substitution flag."""
    return any(op == "e" for op, _ in iter_sed_cmds(script))


def _sed_short_cluster(
    tok: str, tokens: list[str], i: int, scripts: list[str]
) -> tuple[int, bool, bool]:
    """Scan a single-dash ``sed`` option cluster; returns ``(step, has_explicit, saw_bare_i)``."""
    for idx, ch in enumerate(tok[1:]):
        if not ch.isalpha():
            return 1, False, False
        tail = tok[idx + 2 :]
        if ch == "e":
            if tail:
                scripts.append(tail)
                return 1, True, False
            if i + 1 < len(tokens):
                scripts.append(tokens[i + 1])
            return 2, True, False
        if ch == "f":
            return (1 if tail else 2), True, False
        if ch == "l":
            return (1 if tail else 2), False, False
        if ch == "i":
            return 1, False, not tail
    return 1, False, False


def sed_scripts(tokens: list[str]) -> list[str]:
    """Extract only inline ``sed`` scripts from ``tokens`` (never input filenames).

    Collects every ``-e`` / ``--expression`` / clustered ``-…e`` script, skips ``-f`` / ``--file``
    and ``-l`` / ``--line-length`` values, and falls back to the first positional operand only when
    no ``-e`` / ``-f`` / ``--expression`` / ``--file`` option was given.
    """
    scripts: list[str] = []
    positionals: list[str] = []
    has_explicit = after_dd = saw_bare_i = False
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if not after_dd and tok == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd and tok.startswith("-") and tok != "-":
            if tok in ("-e", "--expression"):
                has_explicit = True
                if i + 1 < n:
                    scripts.append(tokens[i + 1])
                i += 2
            elif tok.startswith("--expression="):
                has_explicit = True
                scripts.append(tok.split("=", 1)[1])
                i += 1
            elif tok in ("-f", "--file") or tok.startswith("--file="):
                has_explicit = True
                i += 1 if "=" in tok else 2
            elif tok in ("-l", "--line-length"):
                i += 2
            elif not tok.startswith("--"):
                step, exp, bare_i = _sed_short_cluster(tok, tokens, i, scripts)
                has_explicit = has_explicit or exp
                saw_bare_i = saw_bare_i or bare_i
                i += step
            else:
                i += 1
            continue
        positionals.append(tok)
        i += 1
    if not has_explicit and positionals:
        first = positionals[0]
        is_bsd_ext = (
            saw_bare_i
            and len(positionals) >= 3
            and (
                first == ""
                or first.startswith(".")
                or (len(first) >= 2 and all(ch.isalpha() or ch in "._-" for ch in first))
            )
        )
        if is_bsd_ext:
            scripts.append(positionals[1])
        else:
            scripts.append(first)
    return scripts
