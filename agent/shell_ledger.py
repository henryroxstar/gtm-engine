"""Shell models for the ledger class (PRD-075 A1 Cut 3, D9), split out of ``shell_paths`` for size.

``agent/shell_paths.py`` works out what one command reads and writes; this module holds the pieces
that decide whether an operation touches the LEDGER CLASS (``agent/ledger_guard.py``) without naming a
ledger: a recursive copy that merges a ledger-carrying tree, a hard link, an archive extracted over a
folder, a ``python -m`` module that writes its operands, a ``find -delete``/``-exec`` over a folder.
Each returns a *guard* (a callable run with the run's :class:`Confinement` and cwd) or a list of paths;
``shell_paths`` collects them and runs them in ``_check_places``. Nothing here writes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from . import ledger_guard
from .path_confinement import UNRESOLVABLE, Confinement, check_write_tree, resolve
from .shell_ledger_guards import makes_symlinks, symlink_guard

_NUMERIC = re.compile(r"^[+-]?\d+(\.\d+)?[kKmMgG]?$")
_READ_FILE_OPTS = frozenset(
    {
        "--ignore-file",
        "--path-to-ignore",
        "--exclude-from",
        "--include-from",
    }
)
_JQ_TWO_ARG_FILE_OPTS = frozenset({"--rawfile", "--slurpfile", "--argfile"})
_PATTERN_FIRST = frozenset("grep egrep fgrep rg ag sed awk gawk jq".split())


def indirect_path_refusal(base: str, args: list[str]) -> tuple[str, str] | None:
    """Refuse flags where a modelled program reads target paths from a listfile or stdin."""
    for tok in args:
        if tok.startswith(("--files-from", "--files0-from")) or tok == "-files0-from":
            return (UNRESOLVABLE, f"{base} {tok}")
        if base == "tar" and (tok == "-T" or (tok.startswith("-T") and not tok.startswith("--"))):
            return (UNRESOLVABLE, f"tar {tok}")
        if base == "zip" and (tok in ("-@", "--names-stdin") or tok.startswith(("-i@", "-x@"))):
            return (UNRESOLVABLE, f"zip {tok}")
        if base in ("7z", "7za", "7zr") and tok.startswith(("@", "-i@", "-x@")):
            return (UNRESOLVABLE, f"{base} {tok}")
    if base == "tar" and not _extracts("tar", args):
        for tok in args:
            if (
                tok in ("-C", "--directory")
                or (tok.startswith("-C") and not tok.startswith("--"))
                or tok.startswith("--directory=")
            ):
                return (UNRESOLVABLE, f"tar {tok}")
    if base == "cpio" and not _extracts("cpio", args):
        return (UNRESOLVABLE, "cpio non-extract mode reads paths from stdin")
    if base == "pax" and not _extracts("pax", args):
        return (UNRESOLVABLE, "pax non-extract mode")
    return None


_OUTPUT_OPTS = frozenset({"--output", "--output-file", "--out"})
_DASH_O_WRITERS = frozenset({"sort", "shuf", "iconv", "base64", "tree", "less", "more", "xxd"})
_COPY_OR_MV = frozenset({"cp", "rsync", "install", "ln", "ditto", "mv"})
_WRITERS = frozenset(
    "mkdir touch tee truncate rmdir mv chmod chown chgrp unlink shred dd split tar unzip gunzip "
    "bunzip2 unxz ed ex vi vim nano patch sponge gzip bzip2 xz zstd lz4 compress zip 7z 7za 7zr ar "
    "cpio pax csplit rename mmv cp rsync install ln ditto".split()
)


_DASH_O_STOP: dict[str, str] = {"sort": "tkTS", "iconv": "ft", "tree": "LPCIH"}


def _scan_short_flag(tok: str, targets: str, stop: str = "") -> tuple[str, str] | None:
    """Return ``(matched_char, glued_tail)`` for the first target letter in a short-flag cluster."""
    if tok.startswith("--") or len(tok) < 2:
        return None
    for idx, ch in enumerate(tok[1:]):
        if not ch.isalpha() or ch in stop:
            return None
        if ch in targets:
            return ch, tok[idx + 2 :]
    return None


def _parse_clustered_io(
    base: str, tok: str, name: str, eq: str, value: str, it, reads: list[str], writes: list[str]
) -> bool:
    """Handle clustered short flags with output/input files (gawk ``-bp``, sort ``-uo``, base64 ``-Do``/``-Di``, cp ``-rt``)."""
    if base in ("awk", "gawk"):
        if name in ("-o", "--pretty-print", "-D", "--dump-variables", "-p", "--profile"):
            writes.append(
                (value if eq else "") or ("awkvars.out" if "D" in name else "awkprof.out")
            )
            return True
        if hit := _scan_short_flag(tok, "oDp", "Fvfl"):
            writes.append(hit[1] or ("awkvars.out" if hit[0] == "D" else "awkprof.out"))
            return True
    if base == "base64":
        if name in ("-i", "--input"):
            if val := (value if eq else next(it, "")):
                reads.append(val)
            return True
        if hit := _scan_short_flag(tok, "io"):
            val = hit[1] or next(it, "")
            if hit[0] == "o":
                writes.append(val)
            elif val:
                reads.append(val)
            return True
    if base in _DASH_O_WRITERS and (hit := _scan_short_flag(tok, "o", _DASH_O_STOP.get(base, ""))):
        writes.append(hit[1] or next(it, ""))
        return True
    if base in _COPY_OR_MV and (hit := _scan_short_flag(tok, "t")):
        writes.append(hit[1] or next(it, ""))
        return True
    return False


def parse_extra_option(
    base: str, tok: str, name: str, eq: str, value: str, it, reads: list[str], writes: list[str]
) -> bool:
    """Handle gawk output flags, pattern-first file-reading flags, and glued/equal output flags."""
    if _parse_clustered_io(base, tok, name, eq, value, it, reads, writes):
        return True
    if base in _PATTERN_FIRST and name in _READ_FILE_OPTS:
        reads.append(value if eq else next(it, ""))
        return True
    if base == "jq" and (
        name in ("-L", "--library-path")
        or (tok.startswith("-L") and not tok.startswith("--") and len(tok) > 2)
    ):
        val = value if eq else (tok[2:] if len(tok) > 2 and tok.startswith("-L") else next(it, ""))
        reads.append(val)
        return True
    if base == "jq" and name in _JQ_TWO_ARG_FILE_OPTS:
        next(it, None)
        reads.append(next(it, ""))
        return True
    if name in _OUTPUT_OPTS or (base in _COPY_OR_MV and name == "--target-directory"):
        writes.append(value if eq else next(it, ""))
        return True
    if eq and name in ("--file", "--directory", "--target-directory"):
        (writes if base in _WRITERS else reads).append(value)
        return True
    return False


_CLUSTER_VALUE_STOP: dict[str, str] = {
    "grep": "mABCdD",
    "egrep": "mABCdD",
    "fgrep": "mABCdD",
    "ggrep": "mABCdD",
    "rg": "mABCdDTgtj",
    "ag": "mABCdDg",
    "awk": "Fvl",
    "gawk": "Fvl",
    "mawk": "Fv",
    "nawk": "Fv",
    "sed": "l",
    "gsed": "l",
}
_CLUSTER_OPT_VALUE_STOP: dict[str, str] = {
    "awk": "oDp",
    "gawk": "oDp",
    "sed": "i",
    "gsed": "i",
}
_CD_FLAGS = frozenset({"L", "P", "e", "@"})
_STACK_INDEX_RE = re.compile(r"^[+-]\d+$")
_FIND_LEAD_BOOL = frozenset({"-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x"})


def pattern_short_cluster(base: str, tok: str, it, reads: list[str]) -> bool:
    """Scan a single-dash short option cluster (``-vePAT``, ``-ne'...'``, ``-ifFILE``) for ``e``/``f``."""
    if tok.startswith("--") or len(tok) < 2:
        return False
    req_stop = _CLUSTER_VALUE_STOP.get(base, "")
    opt_stop = _CLUSTER_OPT_VALUE_STOP.get(base, "")
    for idx, ch in enumerate(tok[1:]):
        if not ch.isalpha():
            return False
        tail = tok[idx + 2 :]
        if ch == "e":
            if not tail:
                next(it, "")
            return True
        if ch == "f":
            reads.append(tail if tail else next(it, ""))
            return True
        if ch in req_stop:
            if not tail:
                next(it, None)
            return False
        if ch in opt_stop:
            return False
    return False


def parse_cd_target(base: str, args: list[str]) -> tuple[str | None, str | None]:
    """Return ``(target, refusal_detail)`` for ``cd``/``pushd``/``popd`` skipping POSIX flags."""
    if base == "popd":
        return None, "popd: the directory stack is not modelled"
    pos: list[str] = []
    after_dd = False
    for tok in args:
        if not after_dd and tok == "--":
            after_dd = True
            continue
        if not after_dd and tok == "-":
            return None, f"{base} -: the directory stack is not modelled"
        if not after_dd and base == "pushd" and _STACK_INDEX_RE.match(tok):
            return None, f"pushd {tok}: the directory stack is not modelled"
        if not after_dd and tok.startswith("-"):
            if base == "cd" and len(tok) > 1 and all(ch in _CD_FLAGS for ch in tok[1:]):
                continue
            if base == "pushd" and tok == "-n":
                continue
            return None, f"{base} {tok}: unsupported option"
        pos.append(tok)
    if len(pos) > 1:
        return None, f"{base}: multiple directory operands are not modelled"
    if not pos:
        return ("~", None) if base == "cd" else (None, "pushd: the directory stack is not modelled")
    return pos[0], None


def find_start_paths(args: list[str]) -> tuple[list[str], list[str]]:
    """Split leading ``find`` flags and start paths from the expression tokens."""
    paths: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok == "--":
            i += 1
            break
        if tok in _FIND_LEAD_BOOL or (tok.startswith("-O") and len(tok) > 2):
            i += 1
            continue
        if tok == "-D" and i + 1 < n:
            i += 2
            continue
        if tok == "-f" and i + 1 < n:
            paths.append(args[i + 1])
            i += 2
            continue
        if tok.startswith(("-", "(", "!", ",")):
            break
        paths.append(tok)
        i += 1
    while i < n and not args[i].startswith(("-", "(", "!", ",")):
        paths.append(args[i])
        i += 1
    return paths, args[i:]


def _looks_like_path(tok: str) -> bool:
    return bool(tok) and not tok.startswith(("-", "{", "[")) and "/" in tok and "://" not in tok


# Standard-library modules a ``python -m`` runs as a command that WRITES the paths it is given: every
# path-like operand is a destination (the permission policy lets ``python -m`` through except for an
# arbitrary-code list, so these are the statically visible writes).
_PY_WRITING_MODULES = frozenset(
    "json.tool zipfile tarfile gzip bz2 lzma shutil compileall py_compile fileinput".split()
)
#: Repo modules whose flagged operands they WRITE, per subcommand (PRD-075 A1-R13.9). A flag with
#: ``nargs="+"`` writes every value up to the next flag. ``--ledger`` is a READ for ``apply``,
#: ``verify`` and ``reconcile-dnc``, so the email-sequence skill's ``apply --ledger`` call stays allowed.
_REPO_WRITES: dict[str, dict[str, frozenset[str]]] = {
    "gtm_core.suppression": {
        "merge": frozenset({"--into"}),
        "migrate": frozenset({"--ledger"}),
        "apply": frozenset({"--target"}),
        "write-dnc-cache": frozenset({"--out"}),
    },
}


def _repo_module_writes(spec: dict[str, frozenset[str]], rest: list[str]) -> list[str]:
    """The values a repo module's subcommand writes. argparse takes any prefix of a long option
    (``--int`` is ``--into``), so a prefix of a writing flag counts as that flag."""
    flags = spec.get(next((t for t in rest if not t.startswith("-")), ""), frozenset())
    out: list[str] = []
    collecting = False
    for tok in rest:
        if tok.startswith("-"):
            name, eq, value = tok.partition("=")
            collecting = len(name) > 2 and any(f.startswith(name) for f in flags)
            if collecting and eq:
                out.append(value)
                collecting = False
        elif collecting:
            out.append(tok)
    return out


# (token, find-expression operators that make the -name filters unusable)
_FIND_OPERATORS = frozenset({"-o", "-or", "!", "-not", "(", ")", "\\(", "\\)"})


#: The find primaries that DO something to a match (everything else only tests it).
_FIND_ACTIONS = frozenset(
    {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
)


def find_name_filters(rest: list[str]) -> tuple[str, ...] | None:
    """The ``-name`` patterns every ACTED-ON match must satisfy, or None when the expression is not a
    plain AND (``-o``, ``!``, parentheses) or has no ``-name`` to lean on. Used only to NARROW the check.

    ``find`` evaluates left to right and stops at the first false test, so only a test that stands BEFORE
    the first action narrows it: ``find d -delete -name nomatch`` deletes everything, then tests.
    """
    if _FIND_OPERATORS & set(rest):
        return None
    first_action = next((i for i, t in enumerate(rest) if t in _FIND_ACTIONS), len(rest))
    head = rest[:first_action]
    names = tuple(head[i + 1] for i, t in enumerate(head[:-1]) if t == "-name")
    return names or None


Guard = Callable[[Confinement, Path], "tuple[str, str] | None"]


def tree_guard(token: str, only: tuple[str, ...] | None = None) -> Guard:
    """A whole-folder operation on ``token``: refused when the folder holds a ledger."""
    return lambda c, cwd: check_write_tree(token, c, cwd, only)


def merge_guard(source: str, dest: str) -> Guard:
    """A recursive copy of ``source`` over ``dest``: refused when the source carries a ledger-class
    NAME and the destination folder holds a ledger (a same-named file would be overwritten)."""

    def run(c: Confinement, cwd: Path):
        src = resolve(source, cwd)
        try:
            carries = src is not None and ledger_guard.encloses_ledger(src)
        except ledger_guard.TooMany:
            carries = True
        return check_write_tree(dest, c, cwd) if carries else None

    return run


_RSYNC_REMOVES = ("--del", "--remove-")


def flag_set(flags: list[str], long: tuple[str, ...], letters: str) -> bool:
    return any(
        f in long or (f[:2] != "--" and f.startswith("-") and set(f[1:]) & set(letters))
        for f in flags
    )


def into_dir(dest: str, sources: list[str], cwd: Path) -> list[str]:
    """When ``dest`` is a folder, the paths each source lands on: ``dest/<name>``. A glob source
    contributes the names it matches, so ``cp other/*.csv .pool/`` is judged by what it would overwrite."""
    target = resolve(dest, cwd)
    if not (dest.endswith("/") or (target is not None and target.is_dir())):
        return []
    names: list[str] = []
    for src in sources:
        try:
            matched = [m.name for m in ledger_guard.expand(src, cwd)]
        except ledger_guard.TooMany:
            matched = ["suppression.csv"]  # too big to enumerate: assume the worst name
        names += matched or [src.rstrip("/").rsplit("/", 1)[-1]]
    return [f"{dest.rstrip('/')}/{name}" for name in names if name not in ("", ".", "..")]


def copy_roles(base, operands, flags, reads, writes, cwd, guards) -> list[str]:
    """``cp``/``install``/``rsync``/``ln``: the destination is written; a hard link makes its SOURCE
    writable through the new name; a recursive copy can merge a ledger-carrying tree over one."""
    sources = operands
    if operands and not writes:
        writes.append(operands[-1])
        sources = operands[:-1]
    symbolic = base == "ln" and flag_set(flags, ("--symbolic",), "s")
    hard = (base == "ln" and not symbolic) or (base == "cp" and flag_set(flags, ("--link",), "l"))
    if hard:
        writes += (
            sources  # `ln history.jsonl h2` / `cp -l`: the same inode, a new name to write it by
        )
    else:
        reads += sources
    dests = list(writes)
    if makes_symlinks(base, flags):
        guards += [symlink_guard(src, dest) for dest in dests for src in sources]
    for dest in dests:
        writes += into_dir(dest, sources, cwd)
    if base == "ln":
        guards += [
            tree_guard(d) for d in dests
        ]  # `ln -sfn x .pool` replaces the folder with a link
    elif base == "rsync" or flag_set(flags, ("--recursive", "--archive"), "rRa"):
        for dest in dests:
            guards += [merge_guard(src, dest) for src in sources]
    if base == "rsync" and any(f.startswith(_RSYNC_REMOVES) for f in flags):
        # `--delete` empties the destination of what the source lacks; `--remove-source-files` unlinks
        # the source: either folder may hold a ledger, named or not.
        guards += [tree_guard(t) for t in [*dests, *sources]]
    return []


#: Programs that unpack an archive into a folder.
EXTRACTORS = frozenset({"tar", "unzip", "cpio", "7z", "7za", "7zr", "pax"})


def _extracts(base: str, args: list[str]) -> bool:
    """Whether a ``tar``/``unzip``/``cpio``/``7z`` command line extracts (not creates, lists or pipes)."""
    flags = [a for a in args if a.startswith("-")]
    letters = [f[1:] for f in flags if f[1:2] != "-"]
    if base in ("7z", "7za", "7zr"):
        return bool(args) and args[0] in ("x", "e")
    if base == "cpio":
        return any("i" in group for group in letters) or "--extract" in args
    if base == "pax":
        return any("r" in group for group in letters)
    if base == "unzip":
        return not any(set(group) & set("lptvz") for group in letters)
    first = args[0] if args else ""
    old_style = bool(first) and not first.startswith("-") and "x" in first
    return (
        old_style
        or any("x" in group for group in letters)
        or bool({"--extract", "--get"} & set(args))
    )


def _destination(base: str, args: list[str]) -> tuple[str, list[str]]:
    """``(extraction folder, other path-like operands)``: ``-C``/``--directory`` for tar, ``-d`` for
    unzip (separate or glued), else the cwd."""
    short = "-d" if base == "unzip" else "-C"
    dest, other, it = ".", [], iter(enumerate(args))
    for i, tok in it:
        if base in ("7z", "7za", "7zr") and tok.startswith("-o") and len(tok) > 2:
            dest = tok[2:]  # `7z x a.7z -oDIR`
        elif tok in (short, "--directory"):
            dest = next(it, (0, "."))[1]
        elif tok.startswith("--directory="):
            dest = tok.split("=", 1)[1]
        elif tok.startswith(short) and len(tok) > 2 and not tok.startswith("--"):
            dest = tok[2:]
        elif base == "tar" and tok in ("-f", "--file"):
            other.append(next(it, (0, ""))[1])
        elif base == "tar" and tok.startswith("--file="):
            other.append(tok.split("=", 1)[1])
        elif base == "tar" and tok.startswith("-f") and len(tok) > 2 and not tok.startswith("--"):
            other.append(tok[2:])
        elif base == "tar" and i == 0 and not tok.startswith("-"):
            continue  # tar's old-style mode word (`xf`), not a path
        elif not tok.startswith("-") and _looks_like_path(tok):
            other.append(tok)
    return dest, other


def archive_extraction(base: str, args: list[str]) -> tuple[list[str], list[Guard]] | None:
    """``(files read, folder guards)`` for a ``tar``/``unzip`` that EXTRACTS, else None (create, list).

    The members are in the archive and cannot be known, so the destination folder (``-C``/``--directory``
    / ``-d``, else the cwd) must not hold a ledger; the archive itself is a file the run reads.
    """
    if not _extracts(base, args):
        return None
    dest, other = _destination(base, args)
    return other, [tree_guard(dest)]


def python_module_writes(words: list[str]) -> list[str]:
    """The operands of a ``python -m <module>`` (also under ``uv run``) whose module writes its paths."""
    toks = iter(words)
    for tok in toks:
        if tok.rsplit("/", 1)[-1].startswith("python"):
            break
    else:
        return []
    for tok in toks:
        if tok == "-m" or (tok.startswith("-m") and len(tok) > 2):
            module = tok[2:] or next(toks, "")
            if module in _REPO_WRITES:
                return _repo_module_writes(_REPO_WRITES[module], list(toks))
            if module in _PY_WRITING_MODULES:
                return [t for t in toks if not t.startswith("-") and not _NUMERIC.match(t)]
            return []
        if not tok.startswith("-"):
            return []  # a script path: judged as an exec, not a module
    return []
