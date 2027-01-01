"""The two things ``shell_normalise`` needs to know about a here-document (PRD-075 A1-R21, audit).

* :func:`heredoc_word`: the delimiter after ``<<[-]``. Only a plain word, or one word wrapped whole in one
  pair of matching quotes, is read; every other spelling (``<<\\EOF``, ``<<E'O'F``, ``<<''``, a quote or a
  backslash in the middle of the word, a word followed by more word) is something bash and zsh agree on
  and the splitters do not, so it raises :class:`Unreadable` and the command is refused.
* :func:`defuse`: a body's text as the splitters should read it, with the commands the shell will run
  inside an unquoted body's ``$( )`` and backticks left exactly as written.

Pure; imports only ``shell_split``.
"""

from __future__ import annotations

import re

from .shell_split import read_until_close


class Unreadable(ValueError):
    """The scanner met a construct it cannot prove it reads the way the shell does."""


_BOUNDARY = frozenset(" \t\n;&|()<>")  # what may follow a here-document delimiter word
_PLAIN_WORD = re.compile(r"[^\s'\"\\$`<>|&;()]+")


def heredoc_word(text: str, start: int) -> tuple[str, bool, bool, int]:
    """``(delimiter, strip leading tabs, delimiter quoted, index after the word)`` of a ``<<[-] WORD``
    whose operator ends at ``start``; :class:`Unreadable` unless the word is one plain delimiter."""
    j = start
    strip = text.startswith("-", j)
    j += strip
    while j < len(text) and text[j] in " \t":
        j += 1
    if j >= len(text):
        raise Unreadable("here-document operator without a delimiter")
    if text[j] in "'\"":
        end = text.find(text[j], j + 1)
        word = text[j + 1 : end] if end != -1 else ""
        bad = (
            end == -1 or not word or "\n" in word or (text[j] == '"' and re.search(r"[\\$`]", word))
        )
        k, quoted = end + 1, True
    else:
        found = _PLAIN_WORD.match(text, j)
        word, k, quoted = (found.group(0), found.end(), False) if found else ("", j, False)
        bad = not word
    if bad or (k < len(text) and text[k] not in _BOUNDARY):
        raise Unreadable("here-document delimiter is not one plain word")
    return word, strip, quoted, k


#: What a ``$( )`` / backtick in an unquoted body may not hold: its end is found by a plain count, which a
#: comment, a nested here-document or a ``case`` pattern would move away from where the shell ends it.
_BODY_SUBST_UNREADABLE = re.compile(r"#|<<|\bcase\b")


def _end_unproved(inner: str, backtick: bool) -> bool:
    """True when the plain count that ended this body substitution may not be where the shell ends it:
    a comment, a ``<<``, a ``case``, a backtick inside a ``$( )``, an unterminated quote, or a quoted
    span holding a parenthesis or backtick (the shell skips it, the count does not)."""
    if _BODY_SUBST_UNREADABLE.search(inner) or (not backtick and "`" in inner):
        return True
    i, n = 0, len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\":
            i += 2
            continue
        if ch in "'\"":
            j = i + 1
            while j < n and inner[j] != ch:
                j += 2 if ch == '"' and inner[j] == "\\" else 1
            if j >= n or any(c in inner[i + 1 : j] for c in "()`"):
                return True
            i = j
        i += 1
    return False


def defuse(body: str, expands: bool) -> str:
    """A here-document body as the splitters should read it: quotes, backslashes, parentheses and
    redirect characters are data (spaces), a character the shell would expand in a program word
    (``$ * ? [ ] { } =``) is ``_``, and, when the body is expanded (an unquoted delimiter; its
    backslash-newlines already removed), the text inside ``$( )`` and backticks is kept exactly as
    written because the shell runs it."""
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if expands and (ch == "`" or body.startswith("$(", i)):
            start = i + (1 if ch == "`" else 2)
            end = (
                read_until_close(body, start, "", "`")[1]
                if ch == "`"
                else read_until_close(body, start, "(", ")")[1]
            )
            inner = body[start : end - 1] if ch == "`" else body[start:end]
            if _end_unproved(inner, backtick=ch == "`"):
                raise Unreadable(
                    "a substitution in a here-document body whose end cannot be proved"
                )
            out.append(body[i:end])
            i = end
            continue
        if ch in "'\"\\()`<>":
            out.append(" ")  # data: a stray `)` here must not end a substitution the body sits in
        elif ch in "$*?[]{}=":
            out.append("_")
        else:
            out.append(ch)
        i += 1
    return "".join(out)
