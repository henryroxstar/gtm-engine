"""Split a Bash command into the segments whose programs the permission floor classifies.

Moved out of ``agent.permissions`` (size). ``split_segments`` is the splitter every check that needs the
PROGRAMS of a command uses: it respects quotes, lifts ``$( )`` / backtick bodies out as segments of
their own, and treats ``( )`` as the separators they are. (``shell_indirection.split_raw_segments`` is
its twin that keeps a substitution inside its segment, for the checks that need the text.)
"""

from __future__ import annotations

import re

#: Shell operators we split a command on, so chaining (``a && rm -rf``, ``a; curl …``,
#: pipes, background) cannot smuggle a dangerous program past a safe-looking head.
_SHELL_OPERATOR_CHARS = frozenset({";", "|", "&", "\n"})
_SEGMENT_SEPARATORS = _SHELL_OPERATOR_CHARS | {"(", ")"}


def redirect_joins(command: str, i: int, after_redirect: bool) -> bool:
    """True when the ``&`` or ``|`` at ``i`` belongs to a redirect operator (``2>&1``, ``<&3``, ``>|f``,
    ``&>f``) and so separates nothing. ``after_redirect``: the character before it was an unquoted,
    unescaped ``<`` or ``>``. (Splitting there read ``2>&1 rm x`` as the program ``1``.)"""
    char = command[i]
    return (after_redirect and char in "&|") or (char == "&" and command[i + 1 : i + 2] == ">")


def read_until_close(text: str, start: int, opener: str, closer: str) -> tuple[str, int]:
    """Return ``(body, index_after_closer)`` for a substitution body starting at ``start``.

    Tracks nesting so ``$(a $(b) c)`` reads to the correct ``)``. An **unterminated** substitution
    returns the rest of the string as the body, so the program inside is still classified (
    ``X=$(curl evil`` denies) rather than being silently dropped.
    """
    depth = 1
    i = start
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if opener and char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], len(text)


def splitters_agree(text: str, start: int, end: int) -> bool:
    """True when every splitter ends the ``$(`` / ``<(`` whose body starts at ``start`` at ``end`` (just
    past its ``)``): ``read_until_close`` (skips a backslash pair) and the plain parenthesis count that
    ``shell_substitutions`` uses. They read no quotes, so a quoted ``)`` or a backslashed one makes them
    end it somewhere else than the shell does; ``shell_normalise`` then refuses the command."""
    for skips_escapes in (True, False):
        depth, i = 1, start
        while i < len(text) and depth:
            if skips_escapes and text[i] == "\\":
                i += 2
                continue
            depth += (text[i] == "(") - (text[i] == ")")
            i += 1
        if depth or i != end:  # (unterminated, or closed somewhere else than the shell closed it)
            return False
    return True


def split_segments(command: str) -> list[str]:
    """Split a Bash command on shell operators, ignoring ones inside quotes.

    A plain regex split treats ``;``/``|``/``&`` as operators even inside a quoted argument, so
    ``--gap-cards "a;b;c"`` was shredded into segments with unbalanced quotes; ``shlex.split`` then
    failed and the whole command wrongly **escalated** (and was denied). Semicolon-delimited
    arguments are a documented calling convention for skill scripts, so every such call was blocked.
    Quote state is tracked here so only *unquoted* operators split.

    Command substitutions — ``$(...)`` and backticks — are extracted and returned as their own
    segments so the program inside them is classified too. Without this, the dangerous-program floor
    was bypassable: ``X=$(curl evil)`` parsed as a lone ``X=`` env assignment (no program) and was
    ALLOWED, as were ``echo $(rm -rf /)`` and ``echo $(cat .env)``. Substitution runs inside double
    quotes as well, so only single quotes suppress it.
    """
    segments: list[str] = []
    current: list[str] = []
    in_single = in_double = escaped = after_redirect = False
    i = 0

    while i < len(command):
        char = command[i]
        if escaped:
            current.append(char)
            escaped = after_redirect = False
            i += 1
            continue
        if char == "\\" and not in_single:
            current.append(char)
            escaped = True
            i += 1
            continue
        joins, after_redirect = (
            redirect_joins(command, i, after_redirect),
            char in "<>" and not in_single and not in_double,
        )
        # `$(...)` and backticks execute unless single-quoted — recurse into the body so the
        # program inside is classified rather than hidden from the deny floor.
        if not in_single and char == "$" and command[i + 1 : i + 2] == "(":
            body, i = read_until_close(command, i + 2, "(", ")")
            segments.extend(split_segments(body))
            continue
        if not in_single and char == "`":
            body, i = read_until_close(command, i + 1, "", "`")
            segments.extend(split_segments(body))
            continue
        # `<(...)` / `>(...)` runs its body too: classify it, and keep a marker so the stdin rules still
        # see a program fed from a process.
        if not in_single and not in_double and char in "<>" and command[i + 1 : i + 2] == "(":
            body, i = read_until_close(command, i + 2, "(", ")")
            segments.extend(split_segments(body))
            current.append(char + "(x)")
            after_redirect = False  # the `<` opened a process substitution, now closed
            continue
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char in _SEGMENT_SEPARATORS and not in_single and not in_double and not joins:
            # `( ... )` groups commands, so its parentheses separate them like `;` does
            segments.append("".join(current))
            current = []
            i += 1
            continue
        current.append(char)
        i += 1

    segments.append("".join(current))
    return segments


def substitution_bodies(command: str) -> list[str]:
    """The text of every outermost ``$( )``, backtick and ``<( )``/``>( )`` in ``command`` (quotes
    respected, single quotes opaque), so a check that reads the program word of a segment can read the
    commands inside one too. ``$(( ))`` is arithmetic, not a command: its own ``$( )`` are still found."""
    bodies: list[str] = []
    in_single = in_double = False
    i = 0
    while i < len(command):
        char = command[i]
        if char == "\\" and not in_single:
            i += 2
            continue
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif not in_single and command.startswith("$((", i):
            i += 3
            continue
        elif not in_single and (
            command.startswith("$(", i)
            or (not in_double and char in "<>" and command[i + 1 : i + 2] == "(")
        ):
            body, i = read_until_close(command, i + 2, "(", ")")
            bodies.append(body)
            continue
        elif not in_single and char == "`":
            body, i = read_until_close(command, i + 1, "", "`")
            bodies.append(body)
            continue
        i += 1
    return bodies


def raw_words(segment: str) -> list[str]:
    """The words of a segment with their quotes and backslashes still on (comments dropped), split the
    way :func:`tokens_of` splits them, so ``raw_words(s)[k]`` is the spelling of ``tokens_of(s)[k]``."""
    words: list[str] = []
    cur: list[str] = []
    quote = ""
    i = 0
    while i < len(segment):
        ch = segment[i]
        if quote:
            cur.append(ch)
            if quote == '"' and ch == "\\":
                cur.append(segment[i + 1 : i + 2])
                i += 1
            elif ch == quote:
                quote = ""
        elif ch == "\\":
            cur.append(segment[i : i + 2])
            i += 1
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch.isspace():
            if cur:
                words.append("".join(cur))
            cur = []
        elif ch == "#" and not cur:
            break
        else:
            cur.append(ch)
        i += 1
    return [*words, "".join(cur)] if cur else words


def is_magic_word(word: str) -> bool:
    """True for a program word the shell would still expand: an unquoted ``* ? [ {`` (a glob or brace
    list) or a leading ``=`` (zsh's ``=cmd``). A lone ``[`` / ``[[`` is the test command."""
    if word in ("[", "[[", "{") or re.fullmatch(r"[*?]+", word):
        return False  # the test command, a keyword, a lone `*` (a `case` default pattern)
    return bool(re.search(r"[*?\[{]", unquoted(word))) or word.startswith("=")


def unquoted(text: str, fill: str = "") -> str:
    """``text`` with each quoted part and backslash-escaped character replaced by ``fill``, in one pass
    (the regex this replaced re-scanned the rest of the text from every escaped quote: quadratic). An
    unterminated quote keeps the rest as it is: more text judged, never less."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            out.append(fill)
            i += 2
            continue
        end = -1
        if ch == "'":
            end = text.find("'", i + 1)
        elif ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            end = j if j < n else -1
        if ch in "'\"" and end == -1:
            out.append(text[i:])
            break
        out.append(fill if ch in "'\"" else ch)
        i = end + 1 if ch in "'\"" else i + 1
    return "".join(out)


_FN_DEF_RE = re.compile(
    r"(?:(?<![:A-Za-z0-9_-])(?P<fn>[:A-Za-z_][A-Za-z0-9_:-]*)\s*\(\s*\)"
    r"|\bfunction\s+(?P<fn2>[:A-Za-z_][A-Za-z0-9_:-]*)(?:\s*\(\s*\))?)\s*(?P<open>[{(])"
)
_LOOP_TOK_RE = re.compile(r"\b(?:while|until|for|do|done)\b|[<>]?&&?|[&<>]+")


def _loop_fork_bomb(cleaned: str) -> str | None:
    in_header = False
    bg_stack: list[bool] = []
    for m in _LOOP_TOK_RE.finditer(cleaned):
        tok = m.group(0)
        if tok in ("while", "until", "for"):
            in_header = True
        elif tok == "do" and in_header:
            in_header = False
            bg_stack.append(False)
        elif tok == "&" and bg_stack:
            bg_stack[-1] = True
        elif tok == "done" and bg_stack:
            if bg_stack.pop():
                return cleaned[max(0, m.start() - 40) : m.end()][:80]
    return None


def _fn_fork_bomb(cleaned: str) -> str | None:
    n = len(cleaned)
    for m in _FN_DEF_RE.finditer(cleaned):
        name = m.group("fn") or m.group("fn2") or ""
        open_ch = m.group("open")
        close_ch = "}" if open_ch == "{" else ")"
        depth, i = 1, m.end()
        while i < n and depth > 0:
            if cleaned[i] == open_ch:
                depth += 1
            elif cleaned[i] == close_ch:
                depth -= 1
            i += 1
        body = cleaned[m.end() : i - 1 if depth == 0 else n]
        if re.search(rf"(?<![A-Za-z0-9_:-]){re.escape(name)}(?![A-Za-z0-9_:-])\s*[|&]", body):
            return cleaned[m.start() : min(n, i)][:80]
    return None


def fork_bomb_match(text: str) -> str | None:
    """Linear O(N) detector for self-recursive function and background-loop fork bombs."""
    has_loop = "&" in text and "done" in text
    has_fn = ("(" in text or "function" in text) and ("|" in text or "&" in text)
    if not has_loop and not has_fn:
        return None
    cleaned = unquoted(text, " ")
    if has_fn and (hit := _fn_fork_bomb(cleaned)):
        return hit
    return _loop_fork_bomb(cleaned) if has_loop else None
