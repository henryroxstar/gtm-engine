"""Reads a hosted shell's text cannot show (PRD-086 HS-R2 items 3 and 6, after the 2026-11-17 audit).

Two classes the audit found open, each closed by a general rule rather than one string per form:

* **an indirection** (item 3, credential reads): a name the text does show, read through a mechanism
  that makes it a variable read anyway. A ``${…@X}`` transformation (``@P`` builds the ``$`` after the
  text is read); arithmetic (``$((…))``, ``$[…]``, ``((…))``), whose names are evaluated recursively, so a
  variable holding a secret's NAME reads the secret; an array subscript or a substring offset, which are
  arithmetic too. In those contexts a name of any kind is refused, and plain literal arithmetic stays.
  The same rules, and the secret-name rule, run over an UNQUOTED here-document body
  (``shell_normalise.expanded_heredoc_bodies``): bash expands parameters there.
* **a program text the command does not show** (item 6): awk, sed and jq run a program given as an
  argument; when that argument holds an expansion or a command substitution, or the program comes from
  a file (``awk -W exec``/``-E``/``-i``, ``sed -f``, ``jq -f``/``-L``), the rules that read the program
  (``ENVIRON``, ``system()``, sed's ``e``) see nothing, so the program is refused.

Pure; imports nothing from ``agent.permissions``. Execution wrappers (``timeout``, ``chrt``,
``caffeinate``, ``nice``, ``ionice``, ``stdbuf``) have their flags and positional operands stripped
before inspecting the wrapped ``awk``, ``sed``, or ``jq`` program text.
"""

from __future__ import annotations

import re
import shlex

from .shell_programs import WRAPPER_PROGRAMS, runner_target, skip_wrapper_operands

PROGRAM_TEXT = "program_text_unreadable"
WHY_TEXT = "a program text this command does not show"

#: ``${…@X}``: every transformation operator, whatever the name (``@P`` runs prompt expansion).
_TRANSFORM = re.compile(r"\$\{[^{}]*@[A-Za-z]\}")
#: Arithmetic contexts: ``$((…))``, ``$[…]`` and the ``((…))`` command (``for ((…))`` included).
_ARITH = re.compile(r"\$\(\((.*?)\)\)|\$\[([^\]]*)\]|(?<!\$)\(\((.*?)\)\)", re.DOTALL)
#: ``${NAME[SUBSCRIPT]}`` and ``${NAME:OFFSET…}``: both are evaluated as arithmetic.
_SUBSCRIPT = re.compile(r"\$\{[#!]?[A-Za-z_][A-Za-z0-9_]*\[([^\]]*)\]")
_OFFSET = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:([^}]*)\}")
_A_NAME = re.compile(r"[A-Za-z_]")
_ARITH_TESTS = frozenset({"-eq", "-ne", "-lt", "-le", "-gt", "-ge"})
_ARRAY_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\[([^\]]*)\]\+?=")
#: A ``$`` the shell expands (outside single quotes, not escaped), marked before tokenising.
_EXPANDS_AFTER = frozenset(
    "{(@*#?!$-_" + "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
)
MARK = "\x01"
_PUNCT = "<>|&;()"
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_RESERVED = frozenset({"{", "!", "if", "then", "elif", "else", "while", "until", "do"})
_EXEC_OPTS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_AWK = frozenset({"awk", "gawk", "mawk", "nawk"})
_SED = frozenset({"sed", "gsed"})
_JQ_MODULES = re.compile(r"\b(import|include)\b")


def _scan_shell_quotes(text: str, *, blank_single: bool, mark_dollars: bool) -> str:  # noqa: C901, PLR0912
    """Scan shell quotes while tracking ``$(...)`` and ``${...}`` nesting frames.

    Keeps inner quotes inside ``$(echo '"')`` or ``"${x:-"'"}"`` from desynchronising outer quoting
    state (closes quote-desync bypasses in both :func:`blank_single_quoted` and :func:`_mark`).
    """
    out: list[str] = []
    single = double = False
    # (kind: "paren"|"brace", outer_double, in_dq_brace, inner_depth)
    frames: list[tuple[str, bool, bool, int]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if single:
            single = ch != "'"
            out.append(ch if (not blank_single or not single) else " ")
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
            continue
        if ch == "$" and i + 1 < n and text[i + 1] in ("(", "{"):
            kind = "paren" if text[i + 1] == "(" else "brace"
            parent_dq_brace = bool(frames and frames[-1][2])
            dq_brace = (double or parent_dq_brace) if kind == "brace" else False
            frames.append((kind, double, dq_brace, 0))
            double = False
            out.append((MARK if mark_dollars else "$") + text[i + 1])
            i += 2
            continue
        if frames and not double:
            kind, outer_d, dq_brace, depth = frames[-1]
            open_ch, close_ch = ("(", ")") if kind == "paren" else ("{", "}")
            if ch == open_ch:
                frames[-1] = (kind, outer_d, dq_brace, depth + 1)
                out.append(ch)
                i += 1
                continue
            if ch == close_ch:
                if depth == 0:
                    frames.pop()
                    double = outer_d
                else:
                    frames[-1] = (kind, outer_d, dq_brace, depth - 1)
                out.append(ch)
                i += 1
                continue
        in_dq_brace = bool(frames and frames[-1][2])
        if ch == "'" and not double and not in_dq_brace:
            single = True
        elif ch == '"':
            double = not double
        elif mark_dollars and ch == "$" and i + 1 < n and text[i + 1] in _EXPANDS_AFTER:
            ch = MARK
        out.append(ch)
        i += 1
    return "".join(out)


def blank_single_quoted(text: str) -> str:
    """``text`` with the inside of every single-quoted span blanked: the shell expands nothing there.

    Tracks ``$(...)`` and ``${...}`` nesting frames so quotes inside ``$(echo '"')`` or
    ``"${x:-"'"}"`` never corrupt outer quoting state (fixes quote-desync bypass of ``${P@P}`` /
    ``$((...))`` inside double-quoted expansions).
    """
    return _scan_shell_quotes(text, blank_single=True, mark_dollars=False)


def indirection(text: str) -> str | None:
    """The construct when ``text`` reads a variable through a transformation, arithmetic, a subscript or
    an offset (any name, since arithmetic follows a value as a name); else ``None``."""
    if m := _TRANSFORM.search(text):
        return m.group(0)
    for m in _ARITH.finditer(text):
        body = next(g for g in m.groups() if g is not None)
        if _A_NAME.search(body):
            return m.group(0)[:40]
    for pattern in (_SUBSCRIPT, _OFFSET):
        for m in pattern.finditer(text):
            sub = m.group(1)
            if pattern is _OFFSET and sub[:1] in "-=?+":
                continue  # ${N:-x}, ${N:=x}, ${N:?x}, ${N:+x}: defaults, not offsets
            if sub.strip() not in ("@", "*") and (_A_NAME.search(sub) or "$" in sub):
                return m.group(0)[:40]
    return None


def arithmetic_word(base: str, args: list[str]) -> str | None:
    """``let``, ``[[ A -eq B ]]``, ``test -v a[X]``, and ``a[SUB]=v``: word-level arithmetic forms."""
    if base == "let":
        return "let"
    if base in ("test", "[", "[["):
        for i, a in enumerate(args):
            if a in ("-v", "-R") and i + 1 < len(args) and "[" in args[i + 1]:
                return f"{base} {a} {args[i + 1][:30]}"
            if base == "[[":
                sides = (args[i - 1] if i else "", args[i + 1] if i + 1 < len(args) else "")
                if a in _ARITH_TESTS and any(_A_NAME.search(s) for s in sides):
                    return f"[[ … {a} … ]]"
    if (m := _ARRAY_ASSIGN.match(base)) and (_A_NAME.search(m.group(1)) or "$" in m.group(1)):
        return base[:40]
    return None


def _mark(segment: str) -> str:
    """``segment`` with every ``$`` the shell expands replaced by :data:`MARK` (same length)."""
    return _scan_shell_quotes(segment, blank_single=False, mark_dollars=True)


def _words(segment: str) -> list[str]:
    lex = shlex.shlex(segment, posix=True, punctuation_chars=_PUNCT)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return [t for t in lex if not (t and all(ch in _PUNCT for ch in t))]
    except ValueError:
        return []  # unbalanced quotes: bash_refusal refuses the command


def _commands(words: list[str]):
    """Every word list at a command position: after assignments, wrappers and reserved words, and after
    a ``find``'s ``-exec``."""
    i = 0
    while i < len(words):
        base = words[i].rsplit("/", 1)[-1]
        if _ASSIGN.match(words[i]) or base in _RESERVED:
            i += 1
        elif (target := runner_target(words, i)) is not None:
            i = target
        elif base in WRAPPER_PROGRAMS:
            nxt = skip_wrapper_operands(words, i + 1, base)
            if nxt <= i + 1 and base == "doppler":
                break
            i = nxt
        else:
            break
    if i < len(words):
        yield words[i:]
    for j, w in enumerate(words):
        if w in _EXEC_OPTS:
            yield from _commands(words[j + 1 :])


def _cluster(tok: str, letters: str, valued: str) -> bool:
    """A single-dash cluster holding one of ``letters`` before a letter that takes a glued value."""
    if not tok.startswith("-") or tok.startswith("--"):
        return False
    for ch in tok[1:]:
        if ch in letters:
            return True
        if ch in valued:
            return False
    return False


#: Per program: (option prefixes that read the program from a file, short letters that do, the short
#: letters whose value is glued after them, long names that do).
_FROM_FILE = {
    "awk": (("-W", "-E", "-i"), "f", "F", ("--exec", "--include", "--file")),
    "sed": ((), "f", "eil", ("--file",)),
    "jq": ((), "fL", "", ("--from-file", "--library-path")),
}


def _from_text(family: str, args: list[str]) -> str | None:
    prefixes, letters, valued, longs = _FROM_FILE[family]
    for a in args:
        if MARK in a:
            return f"{family} with a program the shell builds"
        if (prefixes and a.startswith(prefixes)) or (letters and _cluster(a, letters, valued)):
            return f"{family} {a[:20]}"
        if a.split("=", 1)[0] in longs:
            return f"{family} {a.split('=', 1)[0]}"
        if family == "jq" and not a.startswith("-") and _JQ_MODULES.search(a):
            return "jq import"
    return None


def _gh_dynamic_program(args: list[str]) -> str | None:
    """Refuse ``gh`` ``--jq``/``-q``/``--template``/``-t`` whose expression comes from a shell var."""
    i = 0
    while i < len(args):
        tok = args[i]
        val: str | None = None
        if tok in ("--jq", "-q", "--template", "-t"):
            val = args[i + 1] if i + 1 < len(args) else ""
            i += 2
        elif tok.startswith(("--jq=", "--template=")):
            val = tok.split("=", 1)[1]
            i += 1
        elif tok.startswith("-") and not tok.startswith("--"):
            for idx, ch in enumerate(tok[1:]):
                if ch in ("q", "t"):
                    tail = tok[idx + 2 :]
                    val = tail if tail else (args[i + 1] if i + 1 < len(args) else "")
                    i += 1 if tail else 2
                    break
            else:
                i += 1
        else:
            i += 1
        if val is not None and MARK in val:
            return "gh with a program the shell builds"
    return None


def program_text(segment: str) -> str | None:
    """The construct when one command of this segment runs an awk, sed, jq, or gh --jq program whose
    text is not in the command, else ``None``."""
    for words in _commands(_words(_mark(segment))):
        base, args = words[0].rsplit("/", 1)[-1], words[1:]
        if base == "gh" and (found := _gh_dynamic_program(args)):
            return found
        family = "awk" if base in _AWK else "sed" if base in _SED else base
        if family in _FROM_FILE and (found := _from_text(family, args)):
            return found
    return None
