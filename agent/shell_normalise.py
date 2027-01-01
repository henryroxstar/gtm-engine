"""One normal form for a Bash command, applied before ANY check reads it (PRD-075 A1-R21, re-audit).

The permission layer is several checks (the hard-deny floor, the destructive-command table, the stdin
program rule, the ledger-class path rule). Each used to join backslash-newline continuations on its own
and each did it with a SPACE, so ``r\\<newline>m x`` was ``r m x`` to every check and ``rm x`` to the
shell: a word the shell reads as one program name was read as two, and the hard-deny floor, the
destructive table and the ledger-name check all missed it. This module is the single place that turns the
text the model wrote into the text the shell will tokenise, so no check sees a different command than
another.

**The rule it is built on: read the command one way or refuse it.** ``normalise`` returns ``None`` (the
callers deny) for every construct it cannot prove it reads as bash AND zsh do, instead of each splitter
below it guessing differently. The splitters (``shell_split``, ``shell_indirection``, ``shell_paths``,
``shell_substitutions``) each find a quote, a ``)`` or a here-document their own way, and a command that
makes two of them disagree is how a program got past the floor. So:

* a backslash-newline outside single quotes is REMOVED (inside double quotes too), exactly as the shell
  does; inside single quotes it is data and stays;
* a comment (``# ...`` to the end of the line) and a here-document body are DATA to the shell, so the
  quotes, backslashes, parentheses and backticks in them are turned into spaces: left as they are, an
  apostrophe in a comment made every splitter read the following lines as quoted, and a ``)`` in one
  closed a substitution early. The one exception is an UNQUOTED here-document body: the text inside its
  ``$( )`` and backticks is kept as written (the shell runs it), and only the plain text around it is
  defused;
* ``$'...'`` (ANSI-C quoting) with a backslash in it is refused: every splitter reads ``\\'`` as a quote
  toggle and the shell reads it as a character. (Chosen over rewriting the string because nothing
  legitimate writes one; ``$'plain'`` stays, since all readers agree on it.);
* a here-document delimiter must be one plain word, or one word wrapped whole in one pair of matching
  quotes. ``<<\\EOF``, ``<<E'O'F``, ``<<''``, a delimiter followed by more word, and ``<<`` followed by
  anything that is not a delimiter are refused;
* the scanner keeps a real nesting stack (``$( )``, ``$(( ))``, ``(( ))``, ``${ }``, ``( )``, backticks,
  double quotes). A ``<<`` inside ``${ }`` is refused; inside ``(( ))``/``$(( ))`` it is a shift, and an
  arithmetic frame that is not closed by ``))`` (a nested subshell the shell would read differently) is
  refused. A here-document opened inside a substitution that closes before its body, or whose newline
  falls inside a deeper construct, is refused. A quote or backslash inside a backtick, and a ``case``
  inside any ``$( )``/``<( )``/backtick (its ``pattern)`` closes the substitution early for a reader that
  does not know ``case``), are refused. The nesting depth (20) and the command length (64 KiB) are capped;
* every ``$( )`` / ``<( )`` / ``$(( ))`` must END, in the text the splitters read, exactly where the shell
  ends it (a ``)`` inside quotes or after a backslash makes them end it elsewhere): checked against the
  splitters' own reader (``shell_split.splitters_agree``) and refused on any difference;
* in an unquoted here-document body a trailing backslash joins the next line, so ``EOF`` after one is no
  delimiter (refused inside a substitution, where bash and zsh differ); body parens/backticks are data;
* zsh-only code-running syntax is refused: ``${(...)`` flags, a ``(e:`` glob qualifier, and ``} always {``;
* a carriage return that is not part of ``\\r\\n`` (a ``\\r\\n`` after a backslash included: both shells read
  that as an escaped CR and then a newline), NUL and every other ASCII control character except tab and
  newline make the command un-normalisable;
* every unquoted redirect operator outside ``${ }`` and arithmetic is set off by spaces, its fd digits
  kept on it (``cat<f``, ``sh<<<x``, ``x>f``, ``2>&1`` read as ``cat < f``, ``sh <<< x``, ``x > f``,
  ``2>& 1``): glued, it hid the program word (``rm>f`` is the program ``rm``) from every word reader;
* a backslash-newline that would join two operator characters (``<\\<nl><<``, ``$\\<nl>(``, ``)\\<nl>)``),
  or two non-blank characters inside a substitution (``ca\\<nl>se``), is refused: the scanner reads an
  operator by looking ahead in the text, and the shell reads it after the join. In an unquoted
  here-document body every backslash-newline is removed before the body is read, as the shell does;
* a here-document inside a backtick is refused (the shell ends the backtick first, then reads the body
  inside it), and so is a ``case``, a ``<<``, a ``#``, a quote or a backslash inside a ``$( )`` or a
  backtick in an unquoted here-document body (its end is found by a plain parenthesis count);
* the words that only introduce a command and the program word itself are found by ``shell_programs``.

Pure; imports only ``shell_heredoc`` and ``shell_split``.
"""

from __future__ import annotations

import re

from .shell_heredoc import Unreadable, defuse, heredoc_word
from .shell_split import splitters_agree

#: Longest command read at all (a script this big goes through the Write tool), and deepest nesting.
MAX_COMMAND_LENGTH = 64 * 1024
MAX_NESTING = 20

#: ASCII control characters other than TAB and NEWLINE (a lone CR included once ``\r\n`` is folded).
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CRLF = re.compile(r"(?<!\\)\r\n")
_ZSH_ALWAYS = re.compile(r"\}\s*always\s*\{")

_WORD_START = frozenset(" \t\n;&|()<>")
_EXPANDS = re.compile(r"\$\(|`")  # what an UNQUOTED here-document body can execute
_COMMENT_SYNTAX = re.compile(r"['\"\\()`]")
_SUBST_KINDS = frozenset(
    {"$(", "<(", "`"}
)  # frames a splitter closes without reading quotes or `case`
_ARITH = frozenset({"((", "$(("})
#: Redirect operators the scanner sets off by spaces, longest first (``<<``/``<<<`` are here-documents).
_REDIRECT_OPS = ("&>>", "&>", ">>", ">&", ">|", ">!", "<&", "<>", "<", ">")
#: A backslash-newline between two of these joins an operator the scanner has already read in halves.
_JOINS_BEFORE = frozenset("<>&$()")
_JOINS_AFTER = frozenset("<>&|!$(){}'\"")
#: A backslash-newline in an unquoted here-document body (an odd run of backslashes before the newline):
#: the shell removes it before it reads the body, so ``$\<nl>(cmd)`` is ``$(cmd)``.
_CONTINUATION = re.compile(r"(?<!\\)((?:\\\\)*)\\\n")


def _ansi_c_end(text: str, start: int) -> int:
    """Index just past the closing quote of a ``$'...'`` string whose body starts at ``start``."""
    end = text.find("'", start)
    return len(text) if end == -1 else end + 1


class _Frame:
    """One open construct. ``double`` is its own quote state: ``"$(echo "x")"`` quotes afresh inside."""

    __slots__ = ("kind", "double", "braces", "start")

    def __init__(self, kind: str, start: int = 0) -> None:
        self.kind, self.double, self.braces, self.start = (
            kind,
            False,
            0,
            start,
        )  # start: output offset


class _Scan:
    """One left-to-right pass that rewrites a command the way the shell reads it.

    It removes what the shell removes (backslash-newline outside single quotes, comments), defuses what
    the shell treats as data (the quotes inside a here-document body, which would otherwise swap the
    quote state of every splitter that reads the lines after it), and refuses (:class:`Unreadable`) what
    it cannot prove. Quote state is tracked per open construct, exactly as the shell does: ``'`` is
    opaque, ``"`` is not, and a ``$(`` inside a ``"`` starts its quoting afresh.
    """

    def __init__(self, text: str, blank_data: bool = False) -> None:
        self.blank_data = blank_data  # path check: a body the shell never executes is emptied
        self.t, self.n, self.i = text, len(text), 0
        self.out: list[str] = []
        self.outlen = 0  # characters emitted so far
        self.closed: list[tuple[int, int]] = []  # output spans of closed `$( )`, `<( )`, `$(( ))`
        self.prev = ""
        self.fd_run = False  # the output ends in digits that started a word: a redirect's fd
        self.single = False
        self.frames = [_Frame("top")]
        self.pending: list[
            tuple[str, bool, bool, int]
        ] = []  # delimiter, strip, quoted, frame depth
        self.expanded: list[str] = []  # unquoted here-document bodies, as the shell expands them

    def emit(self, piece: str) -> None:
        if piece:
            digits = len(piece) - len(piece.rstrip("0123456789"))
            if digits == len(piece):
                at_start = not self.prev or self.prev in _WORD_START
                self.fd_run = self.fd_run if self.prev.isdigit() else at_start
            else:
                self.fd_run = digits > 0 and piece[-digits - 1] in _WORD_START
        self.out.append(piece)
        self.outlen += len(piece)
        self.prev = piece[-1] if piece else self.prev

    def space_before(self, fd: bool) -> None:
        """Set an operator off from the word before it, unless that word is its fd (``2>``)."""
        if self.prev and self.prev not in " \t\n" and not (fd and self.fd_run):
            self.emit(" ")

    def space_after(self) -> None:
        if self.i < self.n and self.t[self.i] not in " \t\n":
            self.emit(" ")

    def redirect(self, ch: str) -> bool:
        """At an unquoted ``<``, ``>`` or ``&>``: emit the operator set off by spaces, so no word reader
        takes ``rm>f`` or ``sh<<<x`` for one word. ``<(``/``>(`` is left to :meth:`paren`."""
        t, i = self.t, self.i
        if ch == "&" and (not t.startswith("&>", i) or (self.prev and self.prev in "&<>|")):
            return False
        if ch in "<>" and t.startswith("(", i + 1):
            self.space_before(fd=False)  # a process substitution is a word of its own
            return False
        op = next(o for o in _REDIRECT_OPS if t.startswith(o, i))
        self.space_before(fd=ch != "&")
        self.emit(op)
        self.i += len(op)
        self.space_after()
        return True

    def push(self, kind: str, text: str) -> None:
        if len(self.frames) > MAX_NESTING:
            raise Unreadable("nested too deeply")
        if kind == "`" and any(f.kind == "`" for f in self.frames):
            raise Unreadable("backtick inside a backtick")
        self.emit(text)
        self.frames.append(_Frame(kind, self.outlen))
        self.i += len(text)

    def pop(self) -> None:
        if any(depth >= len(self.frames) for *_, depth in self.pending):
            raise Unreadable("a here-document is opened in a construct that ends before its body")
        self.frames.pop()

    def run(self) -> str:
        while self.i < self.n:
            self.step()
        text = "".join(self.out)
        if not all(splitters_agree(text, start, end) for start, end in self.closed):
            raise Unreadable("a substitution the splitters would end somewhere else")
        return text

    def step(self) -> None:  # noqa: PLR0911 — one early return per shell case
        ch, top = self.t[self.i], self.frames[-1]
        if self.single:
            self.single = ch != "'"
        elif ch == "\\":
            return self.backslash()
        elif top.kind == "`" and ch in "'\"":
            raise Unreadable("quote inside a backtick")
        elif ch == "$" and self.dollar():
            return None
        elif ch == "'" and not top.double:
            self.single = True
        elif ch == '"':
            top.double = not top.double
        elif ch == "`":
            return self.backtick(top)
        elif not top.double and self.structure(ch, top):
            return None
        elif ch == "\n" and not top.double and self.pending:
            return self.bodies()
        elif ch == "c" and not top.double and self.is_case_in_substitution():
            raise Unreadable("case inside a substitution")
        self.emit(ch)
        self.i += 1
        return None

    def backtick(self, top: _Frame) -> None:
        if top.kind == "`":
            self.pop()
            self.emit("`")
            self.i += 1
        else:
            self.push("`", "`")

    def structure(self, ch: str, top: _Frame) -> bool:
        """What an unquoted character can open or close: a ``${ }`` brace, a parenthesis, a comment, a
        here-document operator. True when it consumed the character; False leaves it to the caller."""
        if top.kind == "${" and ch in "{}":
            if ch == "{":
                top.braces += 1
            elif top.braces:
                top.braces -= 1
            else:
                self.pop()
        elif ch in "()":
            self.paren(ch)
            return True
        elif ch == "#" and top.kind != "${" and (not self.prev or self.prev in _WORD_START):
            end = self.t.find("\n", self.i)  # a comment: the shell ignores it up to the newline,
            end = self.n if end == -1 else end  # but a splitter must not read a quote, a backslash
            self.emit(_COMMENT_SYNTAX.sub(" ", self.t[self.i : end]))  # or a `)` in it as syntax
            self.i = end
            return True
        elif self.t.startswith("<<", self.i):
            self.heredoc_operator()
            return True
        elif ch in "<>&" and top.kind not in _ARITH and top.kind != "${":
            return self.redirect(ch)
        return False

    def backslash(self) -> None:
        if self.t.startswith("\n", self.i + 1):
            before = self.t[self.i - 1] if self.i else " "
            after = self.t[self.i + 2] if self.i + 2 < self.n else " "
            if (before in _JOINS_BEFORE and after in _JOINS_AFTER) or (
                before == "(" and not after.isspace()
            ):
                raise Unreadable("a backslash-newline inside an operator")
            if not (before.isspace() or after.isspace()) and any(
                f.kind in _SUBST_KINDS for f in self.frames
            ):
                raise Unreadable("a backslash-newline inside a word in a substitution (`ca\\se`)")
            self.i += 2  # line continuation: gone, without a space
        elif self.frames[-1].kind == "`":
            raise Unreadable("backslash inside a backtick")
        else:
            self.emit(self.t[self.i : self.i + 2])
            self.i += 2

    def dollar(self) -> bool:
        """``$'..'``, ``$((``, ``$(``, ``${``; False for any other ``$`` (the caller emits it)."""
        t, i = self.t, self.i
        if t.startswith("${(", i):
            raise Unreadable("zsh parameter-expansion flags")
        if t.startswith("'", i + 1) and not self.frames[-1].double:
            end = _ansi_c_end(t, i + 2)
            if "\\" in t[i:end] or t[end - 1 : end] != "'":
                raise Unreadable("$'...' with a backslash, or unterminated")
            self.emit(t[i:end])
            self.i = end
            return True
        for opener, kind in (("$((", "$(("), ("$(", "$("), ("${", "${")):
            if t.startswith(opener, i):
                self.push(kind, opener)
                return True
        return False

    def paren(self, ch: str) -> None:
        top = self.frames[-1]
        if ch == "(":
            if self.t.startswith("(e:", self.i):
                raise Unreadable("zsh glob qualifier that runs code")
            if self.prev in ("<", ">"):
                return self.push("<(", "(")
            return self.push("((", "((") if self.t.startswith("((", self.i) else self.push("(", "(")
        if top.kind in _ARITH:
            if not self.t.startswith("))", self.i):
                raise Unreadable("an arithmetic frame closed by a single `)`")
            if top.kind == "$((":
                self.closed.append((top.start - 1, self.outlen + 2))
            self.pop()
            self.emit("))")
            self.i += 2
            return None
        if top.kind in ("<(", "$("):
            self.closed.append(
                (top.start, self.outlen + 1)
            )  # checked against the splitters at the end
        if top.kind in ("(", "<(", "$("):
            self.pop()
        self.emit(ch)  # else a `case` pattern's `)` (or one inside `${ }` / a backtick): plain
        self.i += 1
        return None

    def is_case_in_substitution(self) -> bool:
        before = self.prev
        return (
            self.t.startswith("case", self.i)
            and self.t[self.i + 4 : self.i + 5] in (" ", "\t", "\n")
            and not (before.isalnum() or before in "_-")
            and any(f.kind in _SUBST_KINDS for f in self.frames)
        )

    def heredoc_operator(self) -> None:
        """At ``<<``: a here-string (``<<<``), a shift (inside ``(( ))``), or ``<<[-] WORD`` whose body is
        queued; anything else is :class:`Unreadable`."""
        kind = self.frames[-1].kind
        if self.t.startswith("<<<", self.i) and kind not in _ARITH:
            self.space_before(fd=True)  # all three at once: the last two would read as a `<<` next
            self.emit("<<<")
            self.i += 3
            self.space_after()
            return None
        if kind == "${":
            raise Unreadable("`<<` inside ${ }")
        if kind in _ARITH:
            self.emit("<<")  # a shift: the frame is proved arithmetic when it closes with `))`
            self.i += 2
            return None
        delimiter, strip, quoted, end = heredoc_word(self.t, self.i + 2)
        self.space_before(fd=True)
        self.emit(self.t[self.i : end])
        self.i = end
        self.pending.append((delimiter, strip, quoted, len(self.frames)))
        return None

    def body_line(self, joins: bool) -> tuple[str, str]:
        """``(the text, the line as the shell compares it)`` of the next here-document line. In an
        expanded body (``joins``) a trailing backslash joins the next line, so ``EOF`` after one is no
        delimiter."""
        raw = logical = ""
        while self.i < self.n:
            end = self.t.find("\n", self.i)
            stop = self.n if end == -1 else end
            line, self.i = self.t[self.i : stop], (self.n if end == -1 else end + 1)
            raw += line + ("" if end == -1 else "\n")
            held = joins and end != -1 and len(line) - len(line.rstrip("\\")) & 1
            if held and len(self.frames) > 1:
                raise Unreadable(
                    "a continued here-document line inside a substitution"
                )  # bash/zsh differ
            logical += line[:-1] if held else line
            if not held:
                break
        return raw, logical

    def bodies(self) -> None:
        """At the newline that ends a command line with here-documents: copy each body up to its
        delimiter line, defused (they are data, not syntax).

        With ``blank_data`` (the path check) a body the shell does not execute is emptied: one whose
        delimiter is quoted is never expanded, and an unquoted one is expanded only through ``$(``
        and backticks, so an unquoted body that holds either stays in the text to be judged."""
        if any(depth != len(self.frames) for *_, depth in self.pending):
            raise Unreadable("a here-document line ends inside a deeper construct")
        if any(f.kind == "`" for f in self.frames):
            raise Unreadable(
                "a here-document inside a backtick"
            )  # the shell ends the backtick first
        self.emit("\n")
        self.i += 1
        for delimiter, strip, quoted, _ in self.pending:
            body: list[str] = []
            closer = ""
            while self.i < self.n:
                raw, logical = self.body_line(joins=not quoted)
                if (logical.lstrip("\t") if strip else logical) == delimiter:
                    closer = raw
                    break
                body.append(raw)
            text = "".join(body) if quoted else _CONTINUATION.sub(r"\1", "".join(body))
            if not quoted:
                self.expanded.append(text)  # PRD-086 audit C1: bash expands parameters here
            if self.blank_data and (quoted or not _EXPANDS.search(text)):
                self.emit(re.sub(r"\S", " ", text))
            else:
                self.emit(defuse(text, expands=not quoted))
            self.emit(closer)
        self.pending = []


def normalise(command: str | None) -> str | None:
    """The command as the shell will tokenise it, or ``None`` when it cannot be read one way.

    ``None`` means "deny": a non-string, a command past :data:`MAX_COMMAND_LENGTH`, an embedded NUL or
    control character, a carriage return the two shells read differently from the tokenisers, or any
    construct :class:`_Scan` cannot prove (see the module docstring).
    """
    if command is None:
        command = ""
    if not isinstance(command, str) or len(command) > MAX_COMMAND_LENGTH:
        return None
    text = _CRLF.sub("\n", command)
    if _CONTROL.search(text):
        return None
    try:
        out = _Scan(text).run()
    except (Unreadable, RecursionError):
        return None
    return None if _ZSH_ALWAYS.search(out) else out


def expanded_heredoc_bodies(command: str) -> list[str]:
    """The bodies of the UNQUOTED here-documents in ``command``, before they are defused: bash performs
    parameter expansion in them, so a credential read there is judged on this text (PRD-086 audit C1).
    A command :func:`normalise` cannot read has none (it is refused whole)."""
    if not isinstance(command, str) or len(command) > MAX_COMMAND_LENGTH:
        return []
    scan = _Scan(_CRLF.sub("\n", command))
    try:
        scan.run()
    except (Unreadable, RecursionError):
        return []
    return scan.expanded


def blank_heredoc_data(normalised: str) -> str:
    """``normalised`` with every here-document body the shell never executes emptied, read by the same
    scanner that normalised it (one recogniser: quotes, comments and ``$(( << ))`` mean the same).

    A piece of text lifted out of a substitution can fail the scan on its own (a ``<<`` whose frame was
    cut off); it is then returned as it is: more text judged, never less."""
    try:
        return _Scan(normalised, blank_data=True).run()
    except Unreadable:
        return normalised
