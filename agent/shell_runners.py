"""Programs that run text, and words the checker cannot read (PRD-075 A1-R21, re-audit of the Bash layer).

``agent.permissions`` decides on literal words. This module holds the rules for the constructs a literal
reader cannot see through, so they FAIL CLOSED instead of passing as an unknown (and therefore allowed)
program. It is the third half of a family: ``shell_normalise`` turns the text into what the shell will
tokenise, ``shell_indirection`` finds a destructive module reached without its verb as a literal, and
this module covers

* **a module or program name that is not a literal word** (``-m$M``, ``-m runpy $M``, ``$P -m x``);
* **a program that reads its code from a place the checker cannot see** (``python -m asyncio`` fed by a
  pipe, ``node``/``perl``/``ruby``/``php`` with no script, ``-e``);
* **a tool that runs a command string** (``sqlite3 .shell``, ``git -c alias.x=!...``, ``osascript``,
  ``make``, ``tar --checkpoint-action``, ``env -S``, ``awk system()``, ``source <(...)``);
* **any such program handed a guarded module's name**: once a segment names a destructive module, the only
  programs it may run are Python (judged by the module rules) and a small read-only allowlist.

What none of this can do, stated so nobody reads more into it: a SCRIPT FILE a run wrote itself and then
runs through an interpreter this list does not name, a program that opens paths it computes itself, and
the gap between the check and the run. Those belong to ``GTM_TENANT_LAUNCHER=1`` and
``GTM_RUN_ISOLATION=container`` (docs/RULES.md, §R21). Pure; imports nothing from ``agent.permissions``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

from .shell_awk import awk_runs_exec
from .shell_indirection import (
    PY_M_CLUSTER_RE,
    PYTHON_INFO_FLAGS,
    split_raw_segments,
    without_redirects,
)
from .shell_programs import is_python_name, program_index, runner_target, tokens_of
from .shell_sed import sed_runs_exec, sed_scripts
from .shell_split import unquoted

_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_PLAIN_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_PY_VALUE_FLAGS = frozenset({"-W", "-X", "--check-hash-based-pycs"})


# ── a module / program name that is not a literal word ────────────────────────────────────────────


def python_args(tokens: list[str]) -> list[str] | None:
    """The words after the Python a segment runs (also under ``uv run``), else ``None``.

    ``uv run -m mod`` is ``python -m mod``; ``uv run python …`` and a path-prefixed binary are Python.
    """
    i = program_index(tokens)
    if i is None:
        return None
    # `uv run -m mod` / `--module=mod`: only when a runner is what led here
    if tokens[i] in ("-m", "--module") or tokens[i].startswith("--module="):
        expanded = (
            ["-m", tokens[i][9:], *tokens[i + 1 :]]
            if tokens[i].startswith("--module=")
            else ["-m", *tokens[i + 1 :]]
        )
        return expanded if any(runner_target(tokens, j) == i for j in range(i)) else None
    return tokens[i + 1 :] if is_python_name(tokens[i].rsplit("/", 1)[-1]) else None


def module_words(args: list[str]) -> list[str] | None:
    """The module words of a Python command line (``-m x``, ``-mx``, ``-um x``, ``-m runpy x``).

    ``None`` when any of them is not a literal dotted name (a variable, a substitution, a glob, an empty
    word): the module cannot be named, so the caller must treat the line as running anything. ``[]`` when
    Python runs a script or no module.
    """
    mods: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        cluster = PY_M_CLUSTER_RE.fullmatch(tok)
        if cluster:
            mod = cluster.group(1) or (args[i + 1] if i + 1 < len(args) else "")
            if not _PLAIN_MODULE.fullmatch(mod):
                return None
            mods.append(mod)
            if mod == "runpy":  # `python -m runpy x` runs module x
                target = args[i + 2 if not cluster.group(1) else i + 1 :][:1]
                if target and not target[0].startswith("-"):
                    if not _PLAIN_MODULE.fullmatch(target[0]):
                        return None
                    mods.append(target[0])
            return mods
        if tok in _PY_VALUE_FLAGS:
            i += 2
            continue
        if not tok.startswith("-"):
            return mods
        i += 1
    return mods


def unresolved_python_module(segment: str) -> bool:
    """True for a Python whose ``-m`` module is a word the shell would still expand."""
    args = python_args(tokens_of(segment))
    return args is not None and module_words(args) is None


def unresolved_python_script(segment: str) -> bool:
    """True for a Python whose script operand still holds a variable, substitution or glob.

    ``python "${CLAUDE_PLUGIN_ROOT}/skills/x.py"`` is documented and fine on its own; it is refused only
    next to a guarded module's name (see :func:`guarded_runner`), where ``S=agent/onboard_cli.py;
    python $S delete-company`` would otherwise assemble the script out of sight.
    """
    args = python_args(tokens_of(segment))
    for tok in args or []:
        if tok in _PY_VALUE_FLAGS:
            continue
        if not tok.startswith("-"):
            return bool(re.search(r"[$`*?\[{]", tok))
        if PY_M_CLUSTER_RE.fullmatch(tok):
            return False
    return False


# ── a program whose code comes from somewhere the checker cannot read ─────────────────────────────

_INFO_FLAGS = PYTHON_INFO_FLAGS | {"-v"}
#: ``interpreter -> (letters whose cluster means "next word / rest is code", flags that take a value)``.
_CODE_INTERPRETERS: dict[str, tuple[str, frozenset[str]]] = {
    "perl": ("eE", frozenset({"-I", "-M", "-m"})),
    "ruby": ("e", frozenset({"-I", "-r", "-C"})),
    "node": ("ep", frozenset({"-r", "--require", "--import", "--loader"})),
    "nodejs": ("ep", frozenset({"-r", "--require", "--import", "--loader"})),
    "php": ("r", frozenset({"-c", "-d", "-f"})),
    "lua": ("e", frozenset({"-l"})),
    "luajit": ("e", frozenset({"-l"})),
    "R": ("e", frozenset({"-f", "--file"})),
    "Rscript": ("e", frozenset()),
    "julia": ("eE", frozenset({"-t", "--threads", "-p", "--procs", "-J", "--sysimage"})),
}
_LONG_CODE_FLAGS = frozenset({"--eval", "--print", "--execute"})


def interpreter_reads_code(base: str, args: list[str]) -> bool:
    """True when ``node``/``perl``/``ruby``/``php``/``lua`` is given inline code or reads its program
    from stdin (no script named, or ``-``): the same class as ``python -c`` and a bare ``python``."""
    spec = _CODE_INTERPRETERS.get(base)
    if spec is None:
        return False
    letters, value_flags = spec
    args, from_process = without_redirects(args)
    if from_process:
        return True
    it = iter(args)
    saw_info = False
    for tok in it:
        if tok == "-" or tok in _LONG_CODE_FLAGS or tok.split("=", 1)[0] in _LONG_CODE_FLAGS:
            return True
        if tok in value_flags:
            next(it, None)
        elif tok.startswith("--"):
            saw_info = saw_info or tok in _INFO_FLAGS
        elif tok.startswith("-"):
            if any(ch in letters for ch in tok[1:]) and tok[:2] not in value_flags:
                return True
            saw_info = saw_info or tok in _INFO_FLAGS
        else:
            return False  # a script file: judged as an exec by the path rules
    return not saw_info


# ── a tool that runs a command string ────────────────────────────────────────────────────────────

#: Programs whose whole purpose is to run text or a script as a command. None has a documented use in a
#: skill, and each reaches ``rm`` / ``curl`` / a destructive verb without ever naming it.
RUNNER_PROGRAMS: frozenset[str] = frozenset(
    {
        # run text or a script
        "osascript", "script", "watch", "parallel", "vim", "vi", "ex", "ed", "nvim", "emacs", "at",
        "batch", "crontab", "launchctl", "expect", "tmux", "screen", "socat", "entr", "systemd-run",
        # zsh keywords that run the commands after them
        "repeat", "emulate",
        # define a name or a trap that is run later (`alias p=rm; p x`, `trap 'rm x' EXIT`)
        "alias", "trap", "hash",
        # wrappers whose operands (a lock file, a CPU mask, a profile) this reader cannot skip safely
        "flock", "taskset", "arch", "su", "chroot", "sandbox-exec", "unshare", "nsenter", "fakeroot",
        "setpriv", "numactl", "strace", "ltrace", "runuser",
        # debuggers, container runtimes and package runners that execute what they are handed
        "lldb", "gdb", "docker", "podman", "nerdctl", "kubectl", "yarn", "pnpm",
        "bun", "bunx", "deno", "corepack",
        # macro and script languages that run a shell command from their own text
        "m4", "tclsh",
    }
)  # fmt: skip

_SQLITE_RUNS = re.compile(r"(^|[\s;'\"])\.(shell|system)\b")
#: PRD-086 HS-R2 item 1: options that run a program, as (program, long name, shortest abbreviation GNU
#: accepts). Every spelling counts: a separate value, ``=value``, and any unique prefix. The first four
#: tar rows were full names only until the 2026-11-17 audit (I6) showed `--checkpoint-act=exec=id`.
_LONG_RUNS = (
    ("tar", "--checkpoint-action", 13),
    ("tar", "--to-command", 5),
    ("tar", "--use-compress-program", 5),
    ("tar", "--rsh-command", 4),
    ("tar", "--info-script", 5),
    ("tar", "--new-volume-script", 6),
    ("split", "--filter", 3),
    ("sort", "--compress-program", 4),
    ("sdiff", "--diff-program", 3),
    ("diff3", "--diff-program", 3),
)


def _long_runs(base: str, tokens: list[str]) -> bool:
    for tok in tokens:
        name = tok.partition("=")[0]
        if any(b == base and len(name) >= n and full.startswith(name) for b, full, n in _LONG_RUNS):
            return True
    return False


def _tar_f_runs(tokens: list[str]) -> bool:
    """``tar -F SCRIPT`` (``--info-script``) or ``-I PROG`` (``--use-compress-program``), glued
    (``-Fx``, ``-Ix.sh``), clustered (``-cF``, ``-xIx.sh``), or old-style (``cF``)."""
    old_style = bool(tokens) and tokens[0].isalpha() and bool(set(tokens[0]) & {"F", "I"})
    return old_style or any(
        t[:1] == "-" and t[1:2] != "-" and bool(set(t[1:]) & {"F", "I"}) for t in tokens
    )


_GIT_VALUE_OPTS = frozenset({"-C", "--git-dir", "--work-tree", "--namespace", "--attr-source"})
_GIT_CONFIG_RUNS = re.compile(
    r"^(alias\.|gpg\.|pager\.|sendemail\.|core\.(pager|editor|sshcommand|fsmonitor|hookspath"
    r"|askpass|alternaterefscommand)|interactive\.difffilter|uploadpack\.packobjectshook"
    r"|diff\.external|diff\..*\.(textconv|command)|credential(\.[^.]+)?\.helper"
    r"|include\.path|includeif\.|sequence\.editor|transfer\.bundleuri|bundle\..*\.uri"
    r"|branch\..*\.(remote|pushremote)|(difftool|mergetool|browser|man)\..*\.cmd"
    r"|submodule\..*\.url|merge\..*\.driver|filter\..*\.(clean|smudge|process))",
    re.IGNORECASE,
)
_FIND_EXEC = re.compile(r"-(exec|execdir|ok|okdir)\b")
_SOURCE_PIPE = re.compile(r"(^|[\s;&|(])(source|\.)\s+(<\(|/dev/(stdin|fd/))")


#: ``git <subcommand>`` forms that run a command they are handed (``rebase --exec``, ``bisect run``,
#: ``submodule foreach``, ``difftool --extcmd``, any ``filter-branch``).
_GIT_EXEC_OPTIONS = {"rebase": ("-x", "--exec"), "difftool": ("-x", "--extcmd")}


def _git_runs(rest: list[str]) -> bool:
    """``git -c k=v``, ``--exec-path``, ``git config alias.x '!cmd'`` (and the other keys git runs), and
    the subcommands that run a command (:data:`_GIT_EXEC_OPTIONS`, ``bisect run``, ``submodule
    foreach``, ``filter-branch``)."""
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        if rest[i].startswith(("-c", "--config-env", "--exec-path")):
            return True
        i += 2 if rest[i] in _GIT_VALUE_OPTS else 1
    sub, args = (rest[i] if i < len(rest) else ""), rest[i + 1 :]
    short, long = _GIT_EXEC_OPTIONS.get(sub, ("", ""))
    if short and any(
        a == long or a.startswith(long + "=") or re.fullmatch(rf"-[A-Za-z]*{short[1]}.*", a)
        for a in args
    ):
        return True
    if sub == "filter-branch" or (sub, args[:1]) == ("bisect", ["run"]):
        return True
    if sub == "submodule" and "foreach" in args:
        return True
    return sub == "config" and any(_GIT_CONFIG_RUNS.match(t) for t in args)


def _option_runs_text(base: str, tokens: list[str]) -> bool:  # noqa: PLR0911 — one early return per shell case
    """A modelled option that hands its value to the shell: ``git -c``, ``tar --checkpoint-action``,
    ``rsync -e``, ``zip -TT``, ``sqlite3 .shell``, ``awk system()``."""
    rest = tokens
    if base == "git":
        return _git_runs(rest)
    if base in ("sed", "gsed"):
        return any(sed_runs_exec(script) for script in sed_scripts(rest))
    if base == "less":  # `less +!cmd` / `+cmd`: a command the pager runs at start
        return any(t.startswith("+") for t in rest)
    if base == "man":  # `man -P cmd`: the pager is a command line
        return any(t.startswith(("-P", "--pager")) for t in rest)
    if base == "nix-shell":
        return any(t.startswith(("--run", "--command")) for t in rest)
    if _long_runs(base, rest) or (base == "tar" and _tar_f_runs(rest)):
        return True  # PRD-086 HS-R2 item 1, on every path
    if base == "rsync":
        return any(
            t in ("-e", "--rsh")
            or t.startswith("--rsh=")
            or (t.startswith("-") and not t.startswith("--") and "e" in t[1:])
            for t in rest
        )
    if base == "zip":
        return any(t in ("-TT", "--unzip-command") for t in rest)
    if base == "rg":
        return any(
            t in ("--pre", "--pre-glob") or t.startswith(("--pre=", "--pre-glob=")) for t in rest
        )
    if base in (
        "make",
        "gmake",
    ):  # a bare `make target` runs the repo's own Makefile; `-f`/`-E`/`-C` runs another
        return any(
            t in ("-f", "--file", "--makefile", "-E", "--eval", "-C", "--directory")
            or t.startswith(("-f", "--file=", "--makefile=", "-E", "--eval=", "-C", "--directory="))
            for t in rest
        )
    if base == "sqlite3":
        return any(_SQLITE_RUNS.search(t) for t in rest)
    if base in ("awk", "gawk", "mawk", "nawk"):
        return any(awk_runs_exec(t) for t in rest)
    return False


def string_runner(program: str, tokens: list[str], raw_segment: str) -> bool:
    """True when this segment's program runs a command string (or a script) the checker cannot read."""
    base = program.rsplit("/", 1)[-1]
    if base in RUNNER_PROGRAMS or _SOURCE_PIPE.search(raw_segment):
        return True
    if base == "{}" and _FIND_EXEC.search(raw_segment):
        return True  # `find -exec {} ;`: the file it found is the command
    at = program_index(tokens)
    rest = tokens[at + 1 :] if at is not None else []
    return _option_runs_text(base, rest) or interpreter_reads_code(base, rest)


def unresolved_module_anywhere(command: str) -> bool:
    """True when any segment runs Python with a ``-m`` module the shell would still expand.

    Raw segments, so a substitution stays in place: ``python -m $(cat f) verb`` reads as the non-literal
    module it is, not as ``python -m verb`` with the substitution lifted out.
    """
    return any(unresolved_python_module(raw) for raw in split_raw_segments(command))


# ── a guarded module's name handed to anything but Python ────────────────────────────────────────

#: What a segment that names a guarded module may run besides Python: read-only text tools. Anything
#: else (``git -c``, ``sqlite3``, ``osascript``, ``tee >(...)``, ``perl -e``, ``make``) could be running
#: the module's command line as text, so it is refused (a refusal here costs a documentation lookup at
#: worst: ``grep`` and ``cat`` of the module's name stay allowed).
MENTION_OK_PROGRAMS: frozenset[str] = frozenset(
    {
        "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "ls", "stat", "sort", "cut",
        "diff", "file", "echo", "printf", "cd", "true", "false", ":", "test", "[", "pwd", "date",
        "basename", "dirname", "tr", "sed", "awk", "gawk",
    }
)  # fmt: skip
_SED_WRITES = re.compile(r"(^|[;{}\s/0-9$])[wWeE]\s*\S")


def _mention_pattern(table: Mapping[str, frozenset[str]]) -> re.Pattern[str]:
    parts = []
    for module, verbs in table.items():
        leaf = re.escape(module.rsplit(".", 1)[-1])
        sibling = r"\w*" if "*" in verbs else ""  # a `*` module also owns `<leaf>_x.py`
        parts.append(re.escape(module))
        parts.append(rf"(?<![\w.-]){leaf}{sibling}\.py\b")
    return re.compile("|".join(parts), re.IGNORECASE)


def mentions_guarded(text: str, table: Mapping[str, frozenset[str]]) -> bool:
    """True when ``text`` contains a guarded module's dotted name or its script file name."""
    return _mention_pattern(table).search(text) is not None


#: ``git`` subcommands whose quoted operands are data (a commit message that explains a command). The
#: dangerous forms (``-c alias.x=!...``) are refused earlier, by :func:`string_runner`.
_GIT_DATA_SUBCOMMANDS = frozenset(
    {"commit", "log", "show", "diff", "status", "blame", "tag", "add"}
)
_GIT_RUNS_A_PROGRAM = ("-O", "--open-files", "--exec", "--ext-diff", "--textconv", "--output")
#: Programs that run a FILE (or a recipe) as commands: next to a guarded module's name anywhere in the
#: same command line they are refused, since the file may be what that name was just written into.
_FILE_EXECUTORS = frozenset({"source", ".", "make", "gmake", "xargs"})
_TEXT_EMITTERS = frozenset({"echo", "printf", "cat", "tee"})
_REDIRECT_OUT = re.compile(r"(?<![<>&\d])>{1,2}(?![&(])")


def _read_only(program: str, tokens: list[str]) -> bool:
    base = program.rsplit("/", 1)[-1]
    if base == "git":
        sub = next((t for t in tokens[1:] if not t.startswith("-")), "")
        return sub in _GIT_DATA_SUBCOMMANDS and not any(
            t.startswith(_GIT_RUNS_A_PROGRAM) for t in tokens[1:]
        )
    if base not in MENTION_OK_PROGRAMS:
        return False
    if base in ("sed", "awk", "gawk"):
        args = tokens[1:]
        script = [t for t in args if not t.startswith("-")][
            :1
        ]  # the files after it are not scripts
        scripts = script + [
            args[i + 1] for i, t in enumerate(args[:-1]) if t in ("-e", "--expression")
        ]
        in_place = any(re.match(r"-[A-Za-z]*i|--in-place", t) for t in args if t.startswith("-"))
        return not in_place and not any(_SED_WRITES.search(t) or awk_runs_exec(t) for t in scripts)
    return True


def _runs_python(program: str, tokens: list[str]) -> bool:
    if is_python_name(program.rsplit("/", 1)[-1]):
        return True
    return program == "uv" and python_args(tokens) is not None


def _assignment_carries_it(tokens: list[str], table: Mapping[str, frozenset[str]]) -> bool:
    """A leading ``NAME=value`` whose VALUE holds a guarded name (a pager, an editor, a ``GIT_*``)."""
    for tok in tokens:
        if not _ASSIGN.fullmatch(tok):
            return False
        if " " in tok and mentions_guarded(tok, table):
            return True
    return False


def _writes_the_name_to_a_file(
    seg: str, program: str | None, table: Mapping[str, frozenset[str]]
) -> bool:
    """A text emitter (``echo``, ``printf``, ``cat``, ``tee``) that names a guarded module AND sends its
    output to a file: the start of "write a script, then run it" in one command line."""
    if program not in _TEXT_EMITTERS or not mentions_guarded(seg, table):
        return False
    # quoted parts blanked, so a `>` in a quoted string is not a redirect
    return program == "tee" or _REDIRECT_OUT.search(unquoted(seg, "''")) is not None


def guarded_runner(
    command: str,
    table: Mapping[str, frozenset[str]],
    program_of: Callable[[str], str | None],
) -> bool:
    """True when a segment names a guarded module and is neither Python nor a read-only text tool.

    ``command`` is the normalised command. Python segments are judged by the module/verb rules
    (``shell_indirection``); this refuses everything else that carries the module's name, so a
    destructive command line cannot ride inside the argument of a tool that executes text.
    """
    if not mentions_guarded(command, table):
        return False
    segments = [raw.strip() for raw in split_raw_segments(command)]
    programs = {seg: program_of(seg) for seg in segments if seg}
    if any(p in _FILE_EXECUTORS for p in programs.values()) or any(
        _writes_the_name_to_a_file(seg, programs[seg], table) for seg in programs
    ):
        return True  # the name was written into a file this line then runs, or is about to be
    for seg, program in programs.items():
        if not mentions_guarded(seg, table):
            continue
        tokens = tokens_of(seg)
        if _assignment_carries_it(tokens, table):
            return True  # `PAGER='python -m ...' git ...`: an environment value a tool will run
        if program is None:
            continue  # only assignments: `M=agent.onboard_cli`
        if not (_runs_python(program, tokens) or _read_only(program, tokens)):
            return True
    return any(unresolved_python_script(seg) for seg in segments)
