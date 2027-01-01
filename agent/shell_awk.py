"""Linear-time ``awk`` script scanner shared by operator and hosted classifiers.

Handles POSIX, BSD, and GNU ``awk`` without regex backtracking or quote/continuation desync:
- strips backslash-newline line continuations (``system\\\n(...)``, ``print "" \\\n| c``);
- blanks double-quoted string literals (handling ``\\"`` / ``\\\\``), ``/regex/`` literals, and
  ``#`` comments in a single O(N) pass so ``print ";" | c``, ``print "}" | c``, and
  ``print ";" > "<outside>"`` never split statements early;
- detects ``system()``, ``getline``, ``ARGV``, ``SYMTAB``, ``FUNCTAB``, ``print | cmd`` /
  ``print |& cmd`` pipes, and ``print > target`` / ``print >> target`` redirects outside
  parenthesised comparisons (``print (a > 1)`` stays allowed).

Pure text-only leaf module: stdlib only, never touches the filesystem or spawns subprocesses.
"""

from __future__ import annotations

import re

__all__ = ["awk_blank_literals", "awk_redirect_targets", "awk_runs_exec"]

_AWK_EXEC_RE = re.compile(r"\bsystem\s*\(|\bgetline\b|\bARGV\b|\b(?:SYMTAB|FUNCTAB)\b")
_AWK_PRINT_KW_RE = re.compile(r"\bprintf?\b")
_AWK_SINGLE_PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)")
_AWK_REGEX_PRE = frozenset("(~,;{\n|&!?:=")
_AWK_REGEX_KEYWORDS = frozenset({"return", "print", "printf", "if", "while", "else", "do"})


def _prev_token_allows_regex(out: list[str]) -> bool:
    """True when the previous non-space character/word allows a ``/regex/`` literal in awk."""
    j = len(out) - 1
    while j >= 0 and out[j] in (" ", "\t"):
        j -= 1
    if j < 0:
        return True
    ch = out[j]
    if ch in _AWK_REGEX_PRE:
        return True
    if ch.isalpha() or ch == "_":
        k = j
        while k >= 0 and (out[k].isalnum() or out[k] == "_"):
            k -= 1
        return "".join(out[k + 1 : j + 1]) in _AWK_REGEX_KEYWORDS
    return False


def _skip_awk_quoted(text: str, i: int, quote: str) -> int:
    """Return index right after closing ``quote`` (``"`` or ``/``), respecting ``\\`` escapes."""
    n = len(text)
    i += 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == quote:
            return i + 1
        if ch == "\n":
            return i
        i += 1
    return n


def awk_blank_literals(script: str) -> str:
    """Strip ``\\<nl>`` continuations and blank ``"..."``, ``/.../``, and ``#...`` preserving length."""
    text = script.replace("\\\n", " ")
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            end = _skip_awk_quoted(text, i, '"')
            closed = end > i + 1 and text[end - 1] == '"'
            out.append('"')
            out.extend(" " for _ in range(max(0, end - i - (2 if closed else 1))))
            if closed:
                out.append('"')
            i = end
            continue
        if ch == "#":
            end = text.find("\n", i)
            end = n if end == -1 else end
            out.extend(" " for _ in range(end - i))
            i = end
            continue
        if ch == "/" and _prev_token_allows_regex(out):
            end = _skip_awk_quoted(text, i, "/")
            closed = end > i + 1 and text[end - 1] == "/"
            out.append("/")
            out.extend(" " for _ in range(max(0, end - i - (2 if closed else 1))))
            if closed:
                out.append("/")
            i = end
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def awk_runs_exec(script: str) -> bool:
    """True when ``script`` runs a shell command (``system()``, ``getline``, ``print | cmd``, ``ARGV``)."""
    cleaned = awk_blank_literals(script)
    if _AWK_EXEC_RE.search(cleaned):
        return True
    if "|" not in cleaned:
        return False
    for stmt in re.split(r"[;}\n]", cleaned):
        m = _AWK_PRINT_KW_RE.search(stmt)
        if m and _AWK_SINGLE_PIPE_RE.search(stmt[m.end() :]):
            return True
    return False


def _extract_redirect_target(stmt: str, pos: int) -> tuple[str, int]:
    """Read the redirect target after ``>`` or ``>>`` at ``pos``; fail closed on concatenation."""
    n = len(stmt)
    while pos < n and stmt[pos] in (" ", "\t"):
        pos += 1
    if pos >= n:
        return "", pos
    if stmt[pos] == '"':
        end = _skip_awk_quoted(stmt, pos, '"')
        tail = end
        while tail < n and stmt[tail] in (" ", "\t"):
            tail += 1
        if tail < n and stmt[tail] not in (";", "}", "\n", "#"):
            return f"expr:{stmt[pos:end]}", tail
        return stmt[pos:end], end
    end = pos
    while end < n and stmt[end] not in (" ", "\t", ";", "}", "\n"):
        end += 1
    return stmt[pos:end], end


def awk_redirect_targets(script: str) -> list[str]:
    """Return every ``print``/``printf`` ``>``/``>>`` target outside quotes, regexes, and parens in O(N)."""
    text = script.replace("\\\n", " ")
    if ">" not in text:
        return []
    cleaned = awk_blank_literals(text)
    targets: list[str] = []
    start, n = 0, len(cleaned)
    for m_sep in [*re.finditer(r"[;}\n]", cleaned), None]:
        end = m_sep.start() if m_sep is not None else n
        c_stmt, r_stmt = cleaned[start:end], text[start:end]
        start = end + 1
        m = _AWK_PRINT_KW_RE.search(c_stmt)
        if not m:
            continue
        i, s_len, paren = m.end(), len(c_stmt), 0
        while i < s_len:
            ch = c_stmt[i]
            if ch == "(":
                paren += 1
            elif ch == ")" and paren > 0:
                paren -= 1
            elif ch == ">" and paren == 0:
                i += 2 if i + 1 < s_len and c_stmt[i + 1] == ">" else 1
                target, i = _extract_redirect_target(r_stmt, i)
                if target:
                    targets.append(target)
                continue
            i += 1
    return targets
