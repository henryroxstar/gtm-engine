"""The places a shell command reads and writes, for the per-tenant path policy (MM9, first layer).

``agent.path_confinement`` decides WHERE a run may go; this module works out where a ``Bash`` command
is trying to. It tokenises the way the shell does (quotes, ``>``/``<`` glued to a word, ``2>&1``, heredoc
bodies), pulls the redirects out, models the common file-reading and file-writing programs, and checks
every place it can name statically against the run's roots.

What it can and cannot know, stated so nobody reads more into it than is there:

* it KNOWS a path written in the command (absolute, ``~``, climbing, or containing a ``/``), and a glob's
  fixed prefix; it refuses a path the shell would compute (``$VAR``, a command substitution handed to a
  program that takes files) because the answer does not exist until the command runs;
* it REFUSES executing or sourcing scripts that resolve inside a tenant's own ``content/`` or ``profiles/``
  trees (``WRITABLE_SCRIPT_EXEC``), inline interpreter evaluation (``perl -e``, ``ruby -e``, ``node -e``/``-p``,
  ``awk`` ``system(``/``getline``), and loader/interpreter env injections (``PYTHONPATH``, ``NODE_OPTIONS``,
  ``BASH_ENV``, ``LD_PRELOAD``);
* it KNOWS which operations change the ledger class (``agent/ledger_guard.py``) without naming a
  ledger: a glob or brace list that expands onto one, a ``mv``/``ln``/``find -delete``/archive
  extraction that replaces or empties the FOLDER holding one, a hard link to one, a directory
  destination that lands a file under a ledger's name (PRD-075 A1 Cut 3, D9); a path that holds a
  variable is refused, not guessed;
* it does NOT know what an unmodelled compiled binary does with a bare name it opens itself. That class is
  the job of an OS-level second layer (``GTM_TENANT_LAUNCHER=1``, a per-run operating-system user); nothing
  here pretends otherwise.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from . import script_exec as _se
from . import shell_ledger as sl
from .hosted_shell import HARDENING_NAMES, is_tenancy_name, loader_name_refusal
from .path_confinement import (
    LEDGER,
    UNRESOLVABLE,
    WRITABLE_SCRIPT_EXEC,
    Confinement,
    check_read,
    check_write,
    names_a_link,
    resolve,
)
from .shell_git import git_refusal
from .shell_ledger_guards import links_made, script_ledger_refusal, unmodelled_ledger_refusal
from .shell_normalise import normalise
from .shell_programs import TIMEOUT_DURATION_RE, is_python_name
from .shell_split import split_segments
from .shell_substitutions import extract_substitutions, normalise_for_paths
from .shell_uv import uv_unwrap

_PUNCT = "<>|&;()"
_NUMERIC = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?:[kKmMgG]|[sSmMhHdD])?$")
_ASSIGN = re.compile(r"^[A-Za-z_]\w*=")

# Programs whose operands are all files they read.
_BARE_READ = frozenset(
    "cat head tail less more wc sort uniq cut diff cmp file stat xxd od strings base64 nl tac rev "
    "paste comm fold fmt column md5sum sha256sum shasum realpath readlink source . ls tree du "
    "zcat gzcat bzcat xzcat zipinfo hexdump hd iconv".split()
)
# Programs whose FIRST operand is a pattern or script (unless -e/-f/--expression/--file/--files says
# otherwise), the rest files.
_PATTERN_FIRST = frozenset("grep egrep fgrep ggrep rg ag sed gsed awk gawk mawk nawk jq".split())
# Programs that create, change or remove files: every operand is a destination.
_WRITE_ALL = frozenset(
    "mkdir touch tee truncate rmdir mv chmod chown chgrp unlink shred dd split tar unzip gunzip "
    "bunzip2 unxz ed ex vi vim nano patch sponge gzip bzip2 xz zstd lz4 compress zip 7z 7za 7zr ar "
    "cpio pax csplit rename mmv".split()
)
# Programs that copy: the LAST operand is the destination (or -t DIR), the others are read.
_COPY = frozenset("cp rsync install ln ditto".split())
# Programs that only print their arguments: nothing they are handed is opened.
_PRINT = frozenset(
    "echo printf true false date pwd uname whoami id sleep seq expr test [ basename dirname : read".split()
)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Wrappers that run another program. A wrapper OPTION can change the cwd or read a file (env -C, xargs -a),
# and xargs takes its operands from stdin — neither can be checked, so both are refused.
_WRAPPERS = frozenset(
    "env xargs nice nohup time timeout command exec stdbuf setsid ionice builtin "
    "chrt busybox caffeinate unbuffer noglob nocorrect taskset prlimit setarch linux32 linux64 flock doppler".split()
)
_NO_OPTS_WRAPPERS = frozenset(
    "xargs busybox chrt taskset prlimit setarch linux32 linux64 flock doppler".split()
)
_IMPLICIT_CWD = frozenset({"ls", "tree", "du"})
# Readers that also take an OUTPUT file: `--output FILE` on any program, and `-o FILE` on these.
_OUTPUT_OPTS = frozenset({"--output", "--output-file", "--out"})
_DASH_O_WRITERS = frozenset({"sort", "shuf", "iconv", "base64", "tree", "less", "more", "xxd"})
# Programs the path rules model (what they read, write, or do to a folder). A program outside this set and
# outside Python is "unmodelled": it is refused any ledger-class operand (shell_ledger_guards).
_MODELLED = (
    _BARE_READ | _PATTERN_FIRST | _WRITE_ALL | _COPY | _PRINT
    | {"find", "cd", "pushd", "popd", "uv", "gfind"}
)  # fmt: skip
_SINKS = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr"})


def _tokens(segment: str) -> list[str] | None:
    lex = shlex.shlex(segment, posix=True, punctuation_chars=_PUNCT)
    lex.whitespace_split = True
    lex.commenters = (
        ""  # bash starts a comment only at the start of a word, and shlex does not know
    )
    try:
        return list(lex)
    except ValueError:
        return None


def _is_punct(tok: str) -> bool:
    return bool(tok) and all(ch in _PUNCT for ch in tok)


def _split_redirects(tokens: list[str]) -> tuple[list[str], list[str], list[str]]:
    """``(words, read targets, write targets)``: redirects come out wherever they appear — after the
    command, before it, or glued to a word — leaving only the words."""
    words, reads, writes = [], [], []
    it = iter(tokens)
    for tok in it:
        if not _is_punct(tok):
            words.append(tok)
        elif tok == "<>":
            target = next(it, "")
            reads.append(target)
            writes.append(target)
        elif tok.startswith(">"):
            writes.append(next(it, ""))
        elif tok == "<":
            reads.append(next(it, ""))
        elif tok in ("<<", "<<<", "<&"):
            next(it, None)  # a heredoc delimiter, a here-string, or an fd: data, not a place
        # anything else (| ; & ( )) only separates commands: the caller already split on those
    return words, reads, writes


def _looks_like_path(tok: str) -> bool:
    if (
        not tok
        or any(ch.isspace() for ch in tok)
        or "://" in tok
        or tok.startswith(("-", "{", "["))
    ):
        return False
    return "/" in tok or tok.startswith(("~", "./", "../")) or tok in (".", "..")


def _is_strict_path(tok: str) -> bool:
    """A token that names a place on its face — absolute, home-relative, or climbing."""
    return (
        tok.startswith(("/", "~", "./", "../"))
        or tok in (".", "..")
        or "/../" in tok
        or tok.endswith("/..")
    )


# options that take a value, by program class: (flag -> role of its value)
_PATTERN_OPTS = {"-e": "pattern", "--regexp": "pattern", "--expression": "pattern", "-f": "file", "--file": "file", "--from-file": "file"}  # fmt: skip
# Options of the pattern-first programs that take a separate VALUE (how many tokens each consumes): that
# value is not an operand, so it must not be mistaken for the pattern or for a file. Program-specific
# options (awk `-F`/`-v`, rg `-T`) are gated by program so grep's boolean `-F`/`-v`/`-T` never skip a file.
_SEARCH_PAT = frozenset("grep egrep fgrep ggrep rg ag".split())
_VALUE_OPTS = {
    "--max-count": 1, "--context": 1, "--after-context": 1, "--before-context": 1, "--label": 1,
    "--include": 1, "--exclude": 1, "--exclude-dir": 1, "--glob": 1, "--type": 1, "--threads": 1,
    "--arg": 2, "--argjson": 2,
}  # fmt: skip


def _pattern_option(base: str, tok: str, it, reads: list[str]) -> tuple[bool, bool]:
    """One option of a pattern-first program: ``(pattern given, in-place)``.

    Consumes the option's separate value from ``it`` (a pattern, a script file, a count, a glob): that
    value is not an operand, so it must not be mistaken for the pattern or for a file. A pattern or
    script FILE (``-f FILE``) is something the run reads, so it joins ``reads``.
    """
    name, eq, value = tok.partition("=")
    given = False
    is_pv = (
        (base in _SEARCH_PAT and name in ("-m", "-A", "-B", "-C", "-d", "-D"))
        or (base.endswith("awk") and name in ("-F", "-v"))
        or (base == "rg" and name in ("-T", "-g", "-t", "-j"))
        or (base == "ag" and name == "-g")
    )
    val_count = 1 if is_pv else _VALUE_OPTS.get(name, 0)
    if name == "--files":
        given = True
    elif name in _PATTERN_OPTS:  # -e PAT / --regexp=PAT / -f FILE / --file=FILE
        val = value if eq else next(it, "")
        if _PATTERN_OPTS[name] == "file":
            reads.append(val)
        given = True
    elif (
        not tok.startswith("--") and len(tok) > 2 and sl.pattern_short_cluster(base, tok, it, reads)
    ):
        given = True
    elif val_count and not eq:
        for _ in range(val_count):
            next(it, None)
    in_place = name == "--in-place" or (not tok.startswith("--") and "i" in tok[1:])
    return given, in_place


def _parse(
    args: list[str], base: str
) -> tuple[list[str], list[str], list[str], list[str], bool, bool]:
    """``(operands, flags, extra reads, extra writes, pattern given, in-place)`` of one command's args."""
    operands, flags, reads, writes = [], [], [], []
    pattern_given = inplace = after_dd = False
    it = iter(args)
    for tok in it:
        if not after_dd and tok == "--":
            after_dd = True
            continue
        if tok == "-":
            continue  # stdin/stdout, not a place
        if after_dd or not tok.startswith("-"):
            operands.append(tok)
            continue
        flags.append(tok)
        name, eq, value = tok.partition("=")
        if base in ("awk", "gawk") and name in ("-i", "--include"):
            # gawk's in-place library
            inplace = inplace or (value if eq else next(it, "")) == "inplace"
            continue
        if base in _PATTERN_FIRST:
            if sl.parse_extra_option(base, tok, name, eq, value, it, reads, writes):
                continue
            given, in_place = _pattern_option(base, tok, it, reads)
            pattern_given = pattern_given or given
            inplace = inplace or (base in ("sed", "gsed") and in_place)
        elif sl.parse_extra_option(base, tok, name, eq, value, it, reads, writes):
            continue  # `--output FILE` / `sort -o FILE` / `cp -t DIR`: agent/shell_ledger.py
        elif eq and name.startswith("--") and _is_strict_path(value):
            (writes if base in _WRITE_ALL | _COPY else reads).append(value)
    return operands, flags, reads, writes, pattern_given, inplace


def _find_places(args: list[str]) -> tuple[list[str], list[str], list[str], list[sl.Guard]]:
    """``(start paths, strict-checked tokens, write targets, folder guards)`` of a ``find`` command line.

    ``-delete`` and ``-exec``/``-ok`` act on whatever the expression matches under the start paths, so a
    start path that HOLDS a ledger is refused unless the ``-name`` filters rule every ledger out.
    """
    paths, rest = sl.find_start_paths(args)
    if not paths:
        paths = ["."]
    writes, exec_args = [], []
    for i, tok in enumerate(rest):
        if tok in ("-fprint", "-fprint0", "-fprintf", "-fls") and i + 1 < len(rest):
            writes.append(rest[i + 1])
        elif tok == "-delete":
            writes += (
                paths  # it removes what it finds: the start paths must be somewhere it may write
            )
        elif tok in ("-exec", "-execdir", "-ok", "-okdir"):
            exec_args += rest[i + 1 :]
    acts = bool(exec_args) or "-delete" in rest
    only = sl.find_name_filters(rest)
    guards = [sl.tree_guard(p, only) for p in paths] if acts else []
    return paths, [t for t in exec_args if _is_strict_path(t)], writes, guards


def _roles(  # noqa: PLR0911 — one early return per shell case
    base, operands, flags, reads, writes, pattern_given, inplace, args, cwd=None, guards=None
):
    """Sort operands into files read (returned) and files written (appended to ``writes``/``reads``)."""
    guards = [] if guards is None else guards
    if base in _PATTERN_FIRST:
        files = [t for t in (operands if pattern_given else operands[1:]) if not _NUMERIC.match(t)]
        if inplace:
            writes += files
            return []
        return files
    if base in ("uniq", "xxd"):  # `uniq|xxd [INPUT [OUTPUT]]`: the second operand is written
        operands = [t for t in operands if not _NUMERIC.match(t)]
        writes += operands[1:2]
        return operands[:1]
    if base == "mv":
        writes += operands  # a source is REMOVED, so it is written as surely as the destination
        guards += [sl.tree_guard(t) for t in writes]
        return []
    if base in _WRITE_ALL:
        writes += [t for t in operands if not _NUMERIC.match(t)]
        return []
    if base in _COPY:
        return sl.copy_roles(base, operands, flags, reads, writes, cwd or Path.cwd(), guards)
    if base in _BARE_READ:
        return [t for t in operands if not _NUMERIC.match(t)]
    if base in _PRINT:
        return []
    strict_only = base == "git"  # `git log origin/main`: a slash in a ref is not a place
    place = _is_strict_path if strict_only else _looks_like_path
    return [t for t in operands if place(t) or names_a_link(t, cwd or Path.cwd())]


def _recursive(base: str, flags: list[str]) -> bool:
    if base in ("rg", "ag"):
        return True
    if base not in ("grep", "egrep", "fgrep"):
        return False
    return any(
        f in ("--recursive", "-r", "-R") or (f[:2] != "--" and set(f[1:]) & {"r", "R"})
        for f in flags
    )


_DECLARERS = frozenset({"export", "declare", "typeset", "readonly", "local"})


def _assignment(word: str, reads: list, writes: list, c: Confinement) -> tuple[str, str] | None:
    """``NAME=value`` before or after ``export``: a value that looks like a place is one, read like any operand.

    ``GTM_CONTENT_ROOT=/elsewhere prog`` points every tool the program starts at /elsewhere, so a value that looks
    like a place is checked. GTM_CONTENT_ROOT is where those tools WRITE, so it must be somewhere the run may
    write, not merely read. (A flag, a number or a word is not a place.)
    """
    name, value = word.split("=", 1)
    if bad := loader_name_refusal(name, word, c):  # PRD-086 HS-R3: the one table decides the name
        return bad
    if value[:1] in ("/", "~", ".", "$", "`") or "/" in value:
        reads.append(value)
        if name == "GTM_CONTENT_ROOT":
            writes.append(value)
    return None


def _strip_assignments(
    words: list, reads: list, writes: list, c: Confinement
) -> tuple[list, tuple[str, str] | None]:
    """Drop the leading ``NAME=value`` words (checking each), and an ``export``-style declaration entirely.

    ``export GTM_CONTENT_ROOT=/elsewhere`` sets the same variable for the next command as a prefix would, so its
    assignments get the same check; the declaration itself names no file, so nothing of it is left to check.
    """
    while words and _ASSIGN.match(words[0]):
        if bad := _assignment(words.pop(0), reads, writes, c):
            return [], bad
    if words and words[0] in _DECLARERS:
        for word in words[1:]:
            if _ASSIGN.match(word) and (bad := _assignment(word, reads, writes, c)):
                return [], bad
        return [], None
    return words, None


#: Words that can stand in front of a command inside a compound (``{ cd d; …; }``, ``if c; then cd d``,
#: ``for …; do cd d``, ``while cd d; do``, ``! cd d``): the command after one is still the command, so its
#: cwd change and its script must be read, not taken for an unknown program named ``then``.
_RESERVED_PREFIX = frozenset("{ ! if then elif else while until do".split())


def _strip_prefix(
    words: list, reads: list, writes: list, c: Confinement
) -> tuple[list, tuple[str, str] | None]:
    """:func:`_strip_assignments`, repeated around the reserved words that may precede a command."""
    while True:
        words, bad = _strip_assignments(words, reads, writes, c)
        if bad or not words or words[0] not in _RESERVED_PREFIX:
            return words, bad
        words = words[1:]


def _through_a_new_link(tok: str, cwd: Path, links: list[Path]) -> bool:
    """Whether ``tok`` is, or lies under, a symbolic link an earlier part of this SAME command made."""
    target = resolve(tok, cwd)
    return target is not None and any(link == target or link in target.parents for link in links)


def _check_places(
    reads: list[str],
    writes: list[str],
    c: Confinement,
    cwd: Path,
    guards: list[sl.Guard] | None = None,
    links: list[Path] | None = None,
) -> tuple[str, str] | None:
    for tok in reads:
        if bad := check_read(tok, c, cwd):
            return bad
    for tok in writes:
        if tok not in _SINKS and (bad := check_write(tok, c, cwd)):
            return bad
        if links and _through_a_new_link(tok, cwd, links):
            return (
                LEDGER,
                tok,
            )  # a link made a moment ago, written before anyone can see where it points
    for guard in guards or ():
        if bad := guard(c, cwd):
            return bad
    return None


def _unset_operand_refusal(op: str, c: Confinement, cwd: Path) -> tuple[str, str] | None:
    if _looks_like_path(op) or names_a_link(op, cwd):
        return check_read(op, c, cwd) or (UNRESOLVABLE, f"unset {op}"[:80])
    if not _IDENT.fullmatch(op):
        return (UNRESOLVABLE, f"unset {op}"[:80])
    if op in HARDENING_NAMES:
        return (WRITABLE_SCRIPT_EXEC, f"unset {op}"[:80])
    if is_tenancy_name(op):
        return ("tenancy_binding_refused", f"unset on {op}"[:80])
    return None


def _unset_refusal(args: list[str], c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """Validate ``unset`` in confined sessions: reject ledger/path/non-identifier or hardening/tenancy names."""
    if bad_ledger := unmodelled_ledger_refusal("unset", args, cwd, _MODELLED):
        return bad_ledger
    operands = [tok for tok in args if tok not in ("-v", "-f")]
    if not operands or any(tok.startswith("-") for tok in operands):
        return (UNRESOLVABLE, f"unset {' '.join(args)}".strip()[:80])
    for op in operands:
        if bad := _unset_operand_refusal(op, c, cwd):
            return bad
    return None


def _wrapped(base, args, reads, writes, c: Confinement, cwd: Path, links: list[Path]):
    """A wrapper (``env``, ``timeout``, ``uv run``…): the result of checking the program it runs,
    ``(refusal | None, cwd)``; ``None`` when ``base`` wraps nothing. ``uv run PROG`` is judged from
    the folder ``--directory`` sets."""
    if base in _WRAPPERS:
        if base == "env":
            args, env_bad = _strip_prefix(list(args), reads, writes, c)
            if env_bad:
                return env_bad, cwd
        if base in _NO_OPTS_WRAPPERS or (args and args[0].startswith("-")):
            return (UNRESOLVABLE, f"{base} with options or stdin operands"), cwd
        if base == "timeout" and args and TIMEOUT_DURATION_RE.match(args[0]):
            args = args[1:]
        if not args:
            return (UNRESOLVABLE, f"{base} without command"), cwd
        return _words(args, reads, writes, c, cwd, links)
    if base == "uv":
        bad, inner, inner_cwd = uv_unwrap(args, c, cwd)
        if bad or inner:
            return bad or _words(inner, reads, writes, c, inner_cwd, links)[0], cwd
    return None


def _words(words, reads, writes, c: Confinement, cwd: Path, links: list[Path]):  # noqa: PLR0911 — one early return per shell case
    """Check one command's words and redirects. Returns ``(refusal | None, cwd after it)``.

    ``links`` collects the symbolic links this command line has created so far (see
    :func:`_through_a_new_link`); it is shared by every segment of one ``bash_refusal`` call.
    """
    words, env_bad = _strip_prefix(list(words), reads, writes, c)
    if env_bad:
        return env_bad, cwd
    files: list[str] = []
    guards: list[sl.Guard] = []
    start_cwd = cwd  # `git -C DIR` re-bases the checks below, not the shell's own cwd
    if words:
        base, args = words[0].rsplit("/", 1)[-1], words[1:]
        if base == "set":
            return (UNRESOLVABLE, f"set {' '.join(args)}".strip()[:80]), start_cwd
        if base == "unset":
            bad_unset = _unset_refusal(args, c, cwd)
            if bad_unset is not None:
                return bad_unset, start_cwd
        if (done := _wrapped(base, args, reads, writes, c, cwd, links)) is not None:
            return done
        if base == "git":  # an allowlist of read subcommands; `-C DIR` re-bases the operands
            bad, cwd = git_refusal(args, c, cwd)
            if bad:
                return bad, start_cwd
        if bad := _se.script_exec_refusal(words, c, cwd):
            return bad, start_cwd
        if base == "sqlite3" and (bad := _se.sqlite_refusal(args, reads, c, cwd)):
            return bad, cwd
        if base in ("cd", "pushd", "popd"):
            return _change_dir(base, args, c, cwd)
        files, reads, writes, guards, bad = _model(base, args, words, reads, writes, c, cwd)
        if bad:
            return bad, cwd
        modelled = base in _MODELLED or is_python_name(base)
        if not modelled and (
            bad := unmodelled_ledger_refusal(base, [*args, *reads], cwd, _MODELLED)
        ):
            return bad, cwd  # a program nobody modelled, handed a ledger: read or write is a guess
        made = links_made(base, args, writes, cwd)
    else:
        made = []
    bad = _check_places([*files, *reads], writes, c, cwd, guards, links)
    if not bad:
        links += made
    return bad, start_cwd


def _change_dir(base: str, args: list[str], c: Confinement, cwd: Path):
    """``cd``/``pushd``/``popd``: ``(refusal | None, cwd after it)``.

    ``pushd DIR`` is ``cd DIR``. ``cd -``, ``popd``, and ``pushd`` with no argument or a ``+N``/``-N``
    index land in a directory stack this reader does not keep, so they fail closed: a later relative
    script path would otherwise be judged against the wrong folder.
    """
    target, err = sl.parse_cd_target(base, args)
    if err is not None or target is None:
        return (UNRESOLVABLE, err or f"{base}: the directory stack is not modelled"), cwd
    return check_read(target, c, cwd), (resolve(target, cwd) or cwd)


def _model(base, args, words, reads, writes, c: Confinement, cwd: Path):
    """What one modelled command reads, writes and does to whole folders:
    ``(files, reads, writes, folder guards, refusal | None)``."""
    guards: list[sl.Guard] = []
    if bad := sl.indirect_path_refusal(base, args):
        return [], reads, writes, guards, bad
    if base in ("find", "gfind"):
        paths, strict, found, guards = _find_places(args)
        return [*paths, *strict], reads, [*writes, *found], guards, None
    if base in sl.EXTRACTORS and (extracted := sl.archive_extraction(base, args)):
        return extracted[0], reads, writes, extracted[1], None
    operands, flags, r, w, pattern_given, inplace = _parse(args, base)
    if base in ("awk", "gawk", "mawk", "nawk", "sed", "gsed", "rg") and (
        (bad := script_ledger_refusal(args, operands, pattern_given, cwd))
        or (bad := _se.awk_sed_refusal(base, args, r, operands, pattern_given, c, cwd))
    ):
        return [], reads, writes, guards, bad
    py = sl.python_module_writes(words)
    guards += [sl.tree_guard(t) for t in py]
    reads, writes = [*reads, *r], [*writes, *w, *py]
    files = _roles(base, operands, flags, reads, writes, pattern_given, inplace, args, cwd, guards)
    if (base in _IMPLICIT_CWD or _recursive(base, flags)) and not files and not reads:
        files = ["."]
    return files, reads, writes, guards, None


def bash_refusal(command: str, c: Confinement) -> tuple[str, str] | None:
    """``(reason, offending text)`` when this command leaves the workspace, else ``None``."""
    text = normalise(command)
    if text is None:
        return (UNRESOLVABLE, "control character")  # the shell and this reader would disagree
    if bad := _se.resource_command_refusal(text):
        return bad
    pending = [normalise_for_paths(text)]
    cwd = c.cwd
    links: list[Path] = []
    while pending:
        outer, inner = extract_substitutions(pending.pop(0))
        pending += [normalise_for_paths(i) for i in inner]
        for raw in split_segments(outer):
            seg = raw.strip()
            if not seg:
                continue
            tokens = _tokens(seg)
            if tokens is None:
                return (UNRESOLVABLE, seg[:80])  # unbalanced quotes: nothing to check, so refuse
            words, reads, writes = _split_redirects(tokens)
            bad, cwd = _words(words, reads, writes, c, cwd, links)
            if bad:
                return bad
    return None
