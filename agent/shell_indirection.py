"""What a Bash command runs when it does not say so in plain words (PRD-075 A1-R21, Cut 2a audit).

``agent.permissions`` decides on tokens it can read. Two families of command hide their program from a
token reader, and both were found reaching ``gtm_core.profile_delete`` in the audit of Cut 2a:

* a **destructive module whose verb is not a literal word**: ``V=delete-company; python -m agent.onboard_cli
  $V``, a substitution, a backtick, a glob, a brace list, a pipe through ``xargs``, ``module.__main__``,
  ``python -um module``, ``python -m runpy module``, a script path (``python agent/onboard_cli.py``);
* a **Python that reads its program from stdin**: ``python <<'EOF'``, ``echo … | python``,
  ``python < f.py``, ``python /dev/stdin``, a bare ``python``.

Everything here is pure and imports nothing from ``agent.permissions`` (which imports this): the table
and the "is this a python binary" test are passed in. It only ever ADDS a denial.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Mapping

from .shell_normalise import normalise
from .shell_split import redirect_joins

_SHELL_OPERATOR_CHARS = frozenset({";", "|", "&", "\n"})

# ── Python that reads its program from stdin ────────────────────────────────────────────────────

#: A shell redirection token: ``<``, ``<<EOF``, ``<<<``, ``2>``, ``>>f``, ``>&2``, ``<&0``. The operator
#: part, then (when the file or delimiter is a separate word) the operand.
_REDIRECT_RE = re.compile(r"\d*(<<<|<<-|<<|<&|<>|<|>>|>&|>\||>)(.*)", re.DOTALL)

#: Python's single-letter flags that take no value, then ``m`` / ``c``: ``-um mod``, ``-Bc 'code'``.
PY_M_CLUSTER_RE = re.compile(r"-[bBdEiIOPqsSuvVx]*m(.*)", re.DOTALL)
PY_C_CLUSTER_RE = re.compile(r"-[bBdEiIOPqsSuvVx]+c.*", re.DOTALL)

#: Python flags whose only effect is to print and exit: no program is read, so no stdin program runs.
PYTHON_INFO_FLAGS: frozenset[str] = frozenset({"-V", "--version", "-VV", "-h", "-?", "--help"})

#: A device that carries a program from a pipe is not a script file.
STDIN_DEVICE_PREFIXES = ("/dev/", "/proc/")


def without_redirects(tokens: list[str]) -> tuple[list[str], bool]:
    """Drop redirection words from ``tokens``; also say whether one feeds the program from a process.

    ``python <<'EOF'`` tokenizes as ``python <<EOF``: the here-document word is not a script, and a
    ``< file`` is not one either, so neither may stand in for "a program was named". ``<(cmd)`` is a
    program read from a pipe, reported through the second value.
    """
    out: list[str] = []
    from_process = False
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        match = _REDIRECT_RE.fullmatch(tok)
        if match:
            if match.group(2).startswith("("):
                from_process = True
            elif not match.group(2):
                skip_next = True  # `< file` / `<< EOF`: the operand is the next word
            continue
        out.append(tok)
    return out, from_process


# ── a destructive module reached without its verb written as a literal word ───────────────────────

#: Programs that hand their input to another command as arguments or as text to run. A destructive
#: module reached through one of them takes its verb from somewhere the checker cannot read.
_VERB_FEEDING_PROGRAMS: frozenset[str] = frozenset({"xargs", "eval", "parallel"})

#: Programs whose operand is a command line of its own (``sh -c '...'``, ``eval '...'``): the text of
#: that operand is read again as a command.
_COMMAND_STRING_PROGRAMS: frozenset[str] = frozenset(
    {"sh", "bash", "zsh", "dash", "ash", "ksh", "csh", "tcsh", "fish", "eval"}
)


def _unit_end(text: str, start: int) -> int:
    """Index just past the ``)`` that closes a ``$(`` / ``<(`` / ``>(`` opened at ``start``."""
    depth, i = 1, start + 2
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        depth += (text[i] == "(") - (text[i] == ")")
        i += 1
        if depth == 0:
            return i
    return len(text)


def split_raw_segments(command: str) -> list[str]:
    """Split on unquoted ``; | & newline`` and the parentheses that group commands; nothing else.

    ``shell_split.split_segments`` lifts ``$(...)`` and backticks out into segments of their own, which
    is right for finding the programs a command runs but removes the very text this check must see in
    the verb's place. Here a substitution (``$( )``, ``<( )``, ``>( )``) stays inside its segment, whole.
    A backslash escapes the next character.
    """
    segments: list[str] = []
    current: list[str] = []
    in_single = in_double = escaped = after_redirect = False
    i = 0
    while i < len(command):
        char = command[i]
        joins = not escaped and redirect_joins(command, i, after_redirect)
        after_redirect = char in "<>" and not (escaped or in_single or in_double)
        if escaped:
            escaped = False
        elif char == "\\" and not in_single:
            escaped = True
        elif char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif not in_single and char in "$<>" and command[i + 1 : i + 2] == "(":
            end, after_redirect = _unit_end(command, i), False
            current.append(command[i:end])
            i = end
            continue
        elif (char in _SHELL_OPERATOR_CHARS or char in "()") and not (
            in_single or in_double or joins
        ):
            segments.append("".join(current))
            current = []
            i += 1
            continue
        current.append(char)
        i += 1
    segments.append("".join(current))
    return segments


_CLOSERS = {"[": "]", "{": "}"}


def _closes_in_word(text: str, start: int) -> bool:
    """True when the bracket or brace at ``start`` has its partner before the next white space: only
    then is it a character class or a brace list. A lone ``[`` or ``{`` is a literal to the shell, as
    in the documentation's optional-argument notation ``[--product <slug>]``."""
    closer = _CLOSERS[text[start]]
    for char in text[start + 1 :]:
        if char.isspace():
            return False
        if char == closer:
            return True
    return False


def has_shell_expansion(text: str) -> bool:
    """True when the shell would still expand something in ``text`` before the program runs.

    Single quotes protect everything; double quotes protect all but ``$`` and the backtick; unquoted,
    ``* ?`` and a ``[..]`` or ``{..}`` that closes inside its word can build a word from the file system
    or a brace list. A backslash-escaped character is a literal. (``~`` is not tested: it expands to a
    path, never to a verb.)
    """
    in_single = in_double = False
    i = 0
    while i < len(text):
        char = text[i]
        if in_single:
            in_single = char != "'"
        elif char == "\\":
            i += 1  # the next character is a literal
        elif char == "'" and not in_double:
            in_single = True
        elif char == '"':
            in_double = not in_double
        elif char in "$`":
            return True
        elif not in_double and (char in "*?" or (char in _CLOSERS and _closes_in_word(text, i))):
            return True
        i += 1
    return False


def module_of(name: str, table: Mapping[str, frozenset[str]]) -> str | None:
    """The table module ``name`` is, or is a submodule of (``gtm_core.x.__main__``); else None."""
    name = name.casefold()  # PYTHONCASEOK=1 python -m Agent.Onboard_cli imports the module on macOS
    for module in table:
        if name == module.casefold() or name.startswith(module.casefold() + "."):
            return module
    return None


def _module_operands(tokens: list[str]) -> set[str]:
    """Every module a segment hands to ``-m`` / ``--module`` (spaced, glued or ``=``), casefolded, with a
    trailing ``.__main__`` dropped; ``-m runpy X`` also hands it ``X``."""
    out: set[str] = set()
    it = iter(tokens)
    for tok in it:
        if tok in ("-m", "--module"):
            mod = next(it, "")
        elif tok.startswith("--module="):
            mod = tok.partition("=")[2]
        elif tok.startswith("-m") and len(tok) > 2:
            mod = tok[2:]
        else:
            continue
        mod = mod.casefold().removesuffix(".__main__")
        if mod == "runpy":
            mod = next((t for t in it if not t.startswith("-")), "").casefold()
        out.add(mod)
    return out


def names_module(module: str, tokens: list[str]) -> bool:
    """True when a ``-m`` operand of this segment is ``module`` or any dotted suffix of it.

    ``cd agent && python -m onboard_cli`` and ``uv run --directory gtm_core python -m packs.tenant`` run
    the table module under a shorter name; only ``-m`` operands are compared, so a verb is never read
    as a module.
    """
    parts = module.casefold().split(".")
    return bool({".".join(parts[i:]) for i in range(len(parts))} & _module_operands(tokens))


def module_of_script(path: str, table: Mapping[str, frozenset[str]]) -> str | None:
    """The table module a script path is the file of, matched on the file name.

    ``agent/onboard_cli.py``, ``./gtm_core/suppression.py`` and, after a ``cd``, a bare
    ``suppression.py`` are the module run as ``__main__``. A module whose verbs are ``*`` (every use is
    denied) also owns its siblings: ``profile_delete*.py``.
    """
    base = path.rsplit("/", 1)[-1]
    if not base.endswith(".py"):
        return None
    stem = base[:-3].casefold()
    for module, verbs in table.items():
        leaf = module.rsplit(".", 1)[-1].casefold()
        if stem == leaf or ("*" in verbs and stem.startswith(leaf)):
            return module
    return None


def modules_named(
    tokens: list[str], table: Mapping[str, frozenset[str]], is_python: Callable[[str], bool]
) -> set[str]:
    """Every table module a tokenized segment would run or hand to ``runpy``."""
    runs_python = any(is_python(t.rsplit("/", 1)[-1]) or t in ("uv", "runpy") for t in tokens)
    named: set[str] = set()
    for i, tok in enumerate(tokens):
        candidates: list[str] = []
        cluster = PY_M_CLUSTER_RE.fullmatch(tok)
        if cluster:
            candidates.append(cluster.group(1) or (tokens[i + 1] if i + 1 < len(tokens) else ""))
        if tok.startswith("--module="):
            candidates.append(tok[9:])
        if runs_python:
            candidates.append(tok)  # `python -m runpy <module>` and the like
        named.update(m for c in candidates if (m := module_of(c, table)))
        if runs_python and (module := module_of_script(tok, table)):
            named.add(module)
    return named


def _mentions(text: str, table: Mapping[str, frozenset[str]]) -> bool:
    """A cheap substring test, used only when a segment cannot be tokenized (unbalanced quotes)."""
    return any(module in text or module.rsplit(".", 1)[-1] + ".py" in text for module in table)


def destructive_indirection(
    command: str, table: Mapping[str, frozenset[str]], is_python: Callable[[str], bool]
) -> bool:
    """True when a segment runs a ``table`` module in a way the verb table cannot read.

    Once a segment names a destructive MODULE (``-m``, ``module.__main__``, a script path, ``runpy``),
    it must spell the verb as a literal word that is not in the table. So it fails closed on a shell
    expansion anywhere in it (a variable, a substitution, a backtick, a glob, a brace list), on a pipe
    through ``xargs``/``eval``/``parallel``, and on a literal verb the table lists (or any use of a
    module whose verbs are ``*``). A quoted value that merely contains a shell character is a literal
    and passes.
    """
    normalised = normalise(command)
    if normalised is None:
        return True  # a control character: the shell and the tokeniser would read it differently
    for raw in split_raw_segments(normalised):
        segment = raw.strip()
        if not segment:
            continue
        try:
            tokens = shlex.split(segment, comments=True)
        except ValueError:
            if _mentions(segment, table):
                return True  # cannot be read, and names a destructive module: fail closed
            continue
        if any(t.rsplit("/", 1)[-1] in _COMMAND_STRING_PROGRAMS for t in tokens) and any(
            re.search(r"\s", t) and destructive_indirection(t, table, is_python) for t in tokens
        ):
            return True  # `sh -c 'python -m ...'`: the string is a command, read it as one
        named = modules_named(tokens, table, is_python)
        if not named:
            continue
        if any(t.rsplit("/", 1)[-1] in _VERB_FEEDING_PROGRAMS for t in tokens):
            return True
        if has_shell_expansion(segment):
            return True
        words = set(tokens)
        for m in named:
            verbs = table[m]
            if "*" in verbs:
                return True
            leaf = m.rsplit(".", 1)[-1].casefold()
            mod_idx = next(
                (
                    i
                    for i, t in enumerate(tokens)
                    if m.casefold() in t.casefold() or leaf in t.casefold()
                ),
                -1,
            )
            after_mod = set(tokens[mod_idx + 1 :]) if mod_idx >= 0 else words
            if verbs & after_mod:
                return True
    return False
