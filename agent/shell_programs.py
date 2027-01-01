"""Which word of a segment is the program it runs, and whether that word can be read (PRD-075 A1-R21).

Moved out of ``shell_normalise`` (size) and ``shell_runners`` so every check finds the program one way.
The program is the first word that is not an assignment (``X=1``), a word that only introduces a command
(``if then do ! {``), a redirect with its target (``>f``, ``2>&1``, ``<<EOF``, ``<<< x``: the shell
removes them wherever they stand, so ``>/dev/null rm x`` runs ``rm``), a transparent wrapper with its
own operands (``env -u X``, ``nice -n 5``, ``timeout -s KILL 5``), a runner's ``run`` (``uv run``), or
``find ... -exec`` (whose target is found the same way, past its own wrappers).

:func:`unresolved_program` then refuses a program word the shell would still expand or that hides the
command it starts: a variable, a substitution, ``$'..'``/``$".."``, a glob, a brace list, ``=cmd``, a
``{``/``}`` glued to a word (zsh reads ``{cmd}`` and ``{ cmd}`` as a group), a redirect character, the
keywords ``function`` (its body's first command is not the next word) and ``coproc``, a command after
zsh's ``[[ ... ]]``, and a ``find`` with two ``-exec`` clauses. :func:`unresolved_program_anywhere`
applies it to every segment AND to every ``$( )``, backtick and ``<( )``/``>( )`` body, so a spelling
refused at the top level is refused inside a substitution too. Pure.
"""

from __future__ import annotations

import re
import shlex

from .shell_indirection import split_raw_segments
from .shell_split import is_magic_word, raw_words, substitution_bodies, unquoted

#: Words that introduce a command without being one: the program is the word after them. (``time`` and
#: ``builtin`` are wrappers, below, because a bare one is not a program either.)
COMMAND_INTRODUCERS: frozenset[str] = frozenset(
    {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "coproc"}
)

#: Programs that RUN another program. The floor is a claim about what executes, so these are transparent:
#: the wrapped program is classified, not the wrapper. ``doppler run --`` is one too (its operands are
#: skipped by the caller); ``builtin`` and ``caffeinate``/``unbuffer`` are the same shape, and ``exec``,
#: ``noglob`` and ``nocorrect`` are zsh's/bash's precommand modifiers.
WRAPPER_PROGRAMS: frozenset[str] = frozenset(
    {
        "env", "command", "nice", "nohup", "stdbuf", "setsid", "time", "timeout", "ionice", "chrt",
        "xargs", "busybox", "builtin", "doppler", "caffeinate", "unbuffer", "exec", "noglob",
        "nocorrect", "taskset", "prlimit", "setarch", "linux32", "linux64", "flock",
    }
)  # fmt: skip

#: Shell network clients refused on every run — operator and hosted alike (PRD-112 R3).
#: Imported by ``agent/permissions/refusal.py`` and ``agent/hosted_shell.py`` so both share one set.
NETWORK_CLIENTS: frozenset[str] = frozenset(
    {
        "openssl",
        "getent",
        "nslookup",
        "dig",
        "host",
        "drill",
        "ping",
        "whois",
        "traceroute",
        "tracepath",
        "mtr",
        "nmap",
        "arp",
        "aria2c",
        "lynx",
        "w3m",
        "links",
        "elinks",
        "rclone",
        "s3cmd",
        "aws",
        "gsutil",
        "az",
    }
)

#: Duration operands accepted by GNU ``timeout`` (shared with :mod:`agent.shell_paths` so the
#: two classifiers can never desync on ``infinity``, ``inf``, ``0x1``, scientific or signed forms).
TIMEOUT_DURATION_RE = re.compile(
    r"^(?:0x[0-9a-fA-F]+|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[smhdSMHD]?|inf|infinity)$",
    re.IGNORECASE,
)

#: A wrapper's own operands, skipped while looking for the wrapped program: flags (``-n1``, ``-I{}``,
#: ``--``), a bare duration/niceness/mask (``timeout +5``, ``timeout infinity``, ``taskset 0x1``)
#: and ``find -exec``'s placeholders.
WRAPPER_OPERAND_RE = re.compile(
    r"^(-.*|0x[0-9a-fA-F]+|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[smhdSMHD]?|inf|infinity|\{\}|;|\\;)$",
    re.IGNORECASE,
)

#: Wrapper options that take a SEPARATE value (``env -u X cmd``, ``timeout -s KILL 5 cmd``, ``exec -a N
#: cmd``): the value is not the program. A value glued to its option (``-oL``) is skipped as a flag.
WRAPPER_VALUE_OPTIONS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}),
    "exec": frozenset({"-a"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "stdbuf": frozenset({"-i", "--input", "-o", "--output", "-e", "--error"}),
    "xargs": frozenset(
        "-I -J -L -n -P -R -S -s -d -E -a --arg-file --delimiter --max-args --max-procs "
        "--max-lines --max-chars --eof --process-slot-var".split()
    ),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "--class", "-n", "--classdata", "-p", "-P", "-u"}),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "taskset": frozenset({"-c", "--cpu-list", "-p", "--pid"}),
    "flock": frozenset({"-w", "--timeout", "--wait", "-E", "--conflict-exit-code"}),
    "chrt": frozenset({"-p", "--pid"}),
}

_SETARCH_ARCHS: frozenset[str] = frozenset(
    {"linux32", "linux64", "x86_64", "i386", "i686", "aarch64", "arm64", "uname26"}
)

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)

#: A redirect word: an optional fd, the operator, then its target when glued (``2>&1``, ``>f``, ``<<EOF``).
#: ``<(``/``>(`` is a process substitution (a word, not a redirect).
_REDIRECT = re.compile(r"\d*(?:&>>|&>|<<<|<<-|<<|<&|<>|<|>>|>&|>\||>)[|!]?(.*)", re.DOTALL)
_FIND_EXEC_FLAGS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})


def skip_wrapper_operands(tokens: list[str], at: int, wrapper: str) -> int:
    """Index of the first word at or after ``at`` that is not the wrapper's own flag, flag value,
    duration or ``NAME=value`` assignment: the program it runs."""
    if wrapper == "doppler":
        if at < len(tokens) and tokens[at] == "run":
            return doppler_command_start(tokens, at - 1)
        return at
    if wrapper == "setarch" and at < len(tokens) and tokens[at] in _SETARCH_ARCHS:
        at += 1
    values = WRAPPER_VALUE_OPTIONS.get(wrapper, frozenset())
    while at < len(tokens):
        if tokens[at] in values:
            at += 2
        elif WRAPPER_OPERAND_RE.match(tokens[at]) or _ASSIGNMENT.fullmatch(tokens[at]):
            at += 1
        else:
            break
    if wrapper == "flock" and at < len(tokens):
        at += 1
    return at


def redirect_width(words: list[str], at: int) -> int:
    """How many words the redirect starting at ``words[at]`` takes: 1 (``>f``, ``2>&1`` glued), 2
    (``> f``, ``<< EOF``), or 0 when the word is no redirect. Read from RAW words when the caller has
    them, so a quoted ``">"`` is a word, not an operator."""
    found = _REDIRECT.fullmatch(words[at])
    if found is None or found.group(1).startswith("("):
        return 0
    return 1 if found.group(1) else 2


def find_exec_target(tokens: list[str], at: int) -> int | None:
    """Index of the word ``find ... -exec`` runs (``at`` is ``find``), else ``None``."""
    for j in range(at + 1, len(tokens) - 1):
        if tokens[j] in _FIND_EXEC_FLAGS:
            return j + 1
    return None


# ── what the interpreter name can be ─────────────────────────────────────────────────────────────

#: Every spelling of a Python the shell can start: ``python``, ``python3``, ``python3.13``,
#: ``python3.13t`` (free-threaded), ``pypy3``, ``ipython``. The old test matched ``python3.\d+`` only,
#: so a free-threaded or debug build ran ``-c`` code past the arbitrary-code rule.
PYTHON_NAME_RE = re.compile(r"(?:python|pypy)\d*(?:\.\d+)*[a-z]?|[ib]?python\d*|ptpython\d*")


def is_python_name(base: str) -> bool:
    """True when the program name (path prefix already removed) is some Python."""
    return bool(PYTHON_NAME_RE.fullmatch(base))


def doppler_command_start(tokens: list[str], at: int) -> int:
    """Index of the first word of the command ``doppler run [options] -- cmd`` wraps.

    ``at`` is the index of ``doppler``. Its options may take values (``--project x``), so the command
    starts after the ``--`` when there is one, else right after ``run``.
    """
    rest = tokens[at + 1 :]
    return at + 2 + rest.index("--") if "--" in rest else at + 2


#: Every ``uv`` option (global and ``run``; ``uv --help``, ``uv run --help``) that takes a separate
#: value: the value is not the program. ONE table, read here on the operator floor and by
#: agent/shell_uv.py on the hosted path: a flag one reader knew and the other did not let the
#: unknowing reader take ``--with`` as that flag's value (``uv run -P python --with evil ...``).
UV_VALUE_FLAGS: frozenset[str] = frozenset(
    "--extra --no-extra --group --no-group --only-group --env-file -w --with --with-editable "
    "--with-requirements --package --python-platform --index --default-index -i --index-url "
    "--extra-index-url -f --find-links --index-strategy --keyring-provider -P --upgrade-package "
    "--resolution --prerelease --fork-strategy --exclude-newer --exclude-newer-package "
    "--no-sources-package --reinstall-package --link-mode -C --config-setting "
    "--config-settings-package --no-build-isolation-package --no-build-package "
    "--no-binary-package --cache-dir --refresh-package -p --python --python-preference "
    "--python-fetch --color --allow-insecure-host --directory --project --config-file "
    "--overrides --constraints --build-constraints -m --module".split()
)
#: Every ``uv`` option that takes no value. A hosted run's ``uv`` call may carry only these and
#: :data:`UV_VALUE_FLAGS`; an option in neither set is refused, never skipped (agent/shell_uv.py).
UV_BOOLEAN_FLAGS: frozenset[str] = frozenset(
    "-q --quiet -v --verbose -n --no-cache --offline --no-progress --no-config --native-tls "
    "--no-native-tls --preview --no-preview --managed-python --no-managed-python "
    "--no-python-downloads --allow-python-downloads --locked --frozen --no-sync --no-project "
    "--isolated --no-dev --dev --only-dev --no-default-groups --all-groups --all-extras "
    "--no-all-extras --no-editable --exact --inexact --no-build --no-binary --no-sources "
    "--no-build-isolation --refresh --no-refresh --reinstall --no-reinstall -U --upgrade "
    "--no-upgrade --active --no-active --no-env-file --show-settings --all-packages "
    "--no-workspace --no-index --compile-bytecode --no-compile-bytecode -s --script "
    "--gui-script -h --help -V --version".split()
)

#: Tools that run another program after a subcommand: ``tool -> (subcommand, options with a value)``.
RUNNER_TOOLS: dict[str, tuple[str, frozenset[str]]] = {
    "uv": ("run", UV_VALUE_FLAGS),
    "poetry": ("run", frozenset()),
    "pdm": ("run", frozenset()),
    "hatch": ("run", frozenset()),
    "rye": ("run", frozenset()),
    "pipenv": ("run", frozenset()),
    "conda": ("run", frozenset({"-n", "--name", "-p", "--prefix", "--cwd"})),
    "mamba": ("run", frozenset({"-n", "--name", "-p", "--prefix", "--cwd"})),
    "micromamba": ("run", frozenset({"-n", "--name", "-p", "--prefix", "--cwd"})),
    "pyenv": ("exec", frozenset()),
    "asdf": ("exec", frozenset()),
    "direnv": ("exec", frozenset()),
}


def uv_is_tool_run(tokens: list[str], at: int) -> bool:
    """True when ``tokens[at]`` is ``uv`` and ``tool run`` follows it before any ``--``.

    The global options between are not read: uv accepts options its help does not print
    (``--preview-features <F>`` on 0.10.10), so a table-driven skip can be made to land on the
    value instead of the subcommand. The adjacent pair is found wherever it sits; a false match
    only denies.
    """
    if tokens[at].rsplit("/", 1)[-1] != "uv":
        return False
    rest = tokens[at + 1 :]
    rest = rest[: rest.index("--")] if "--" in rest else rest
    return any(rest[j : j + 2] == ["tool", "run"] for j in range(len(rest)))


def uv_unknown_option(tokens: list[str], at: int) -> bool:
    """True when ``tokens[at]`` is ``uv`` and an option before its program word is in neither
    :data:`UV_VALUE_FLAGS` nor :data:`UV_BOOLEAN_FLAGS`: whether the next word is that option's
    value or the program cannot be known, so the program word is unresolved (the floor denies)."""
    if tokens[at].rsplit("/", 1)[-1] != "uv":
        return False
    i = at + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--" or not tok.startswith("-"):
            if tok != "run":
                return False
            i += 1
            continue  # `uv run <options> <program>`: keep reading the run options
        flag, eq, _ = tok.partition("=")
        if flag not in UV_VALUE_FLAGS and flag not in UV_BOOLEAN_FLAGS:
            return True
        # `--with rich --preview-features x`: the value of a known option is not the program word,
        # so it is stepped over the same way shell_uv._split_option does, and the next option is read.
        # The separator decides, not the value: `--python=` is attached (and empty), so uv reads no
        # separate value and the next word is an option to read
        i += 2 if flag in UV_VALUE_FLAGS and not eq else 1
    return False


def _uv_run_index(tokens: list[str], at: int) -> int | None:
    """Index of ``run`` after ``uv`` and its global options (``uv -q run x``, ``uv --directory . run x``),
    read with the same tables; ``None`` when something else follows. An option in neither table stops
    the walk (``uv_unknown_option`` has already made that segment unresolved)."""
    i = at + 1
    while i < len(tokens) and tokens[i].startswith("-") and tokens[i] != "--":
        flag, eq, _ = tokens[i].partition("=")
        if flag in UV_VALUE_FLAGS:
            i += 1 if eq else 2
        elif flag in UV_BOOLEAN_FLAGS:
            i += 1
        else:
            return None
    return i if tokens[i : i + 1] == ["run"] else None


def runner_target(tokens: list[str], at: int) -> int | None:
    """Index of the program ``uv run`` / ``poetry run`` / ``pyenv exec`` ... starts, else ``None``.

    ``at`` is the index of the runner word. ``uv run rm x`` runs ``rm``; the options before the program
    are skipped with their values (``--with rich``). ``uv run -m mod`` is returned as the ``-m`` itself:
    the program is Python and the caller reads the module from there.
    """
    name = tokens[at].rsplit("/", 1)[-1]
    spec = RUNNER_TOOLS.get(name)
    if spec is None:
        return None
    # `uv -q run rm x` runs `rm`: a global option before `run` must not make `uv` the program word
    sub = (
        _uv_run_index(tokens, at)
        if name == "uv"
        else (at + 1 if tokens[at + 1 : at + 2] == [spec[0]] else None)
    )
    if sub is None:
        return None
    i = sub + 1 + (name == "direnv")  # `direnv exec DIR cmd`
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            return i + 1 if i + 1 < len(tokens) else None
        if tok in ("-m", "--module") or tok.startswith("--module="):
            return i
        if not tok.startswith("-"):
            return i
        i += 2 if tok in spec[1] else 1
    return None


# ── the program word ─────────────────────────────────────────────────────────────────────────────


def tokens_of(segment: str) -> list[str]:
    """Best-effort shlex words of a segment (comments dropped); ``[]`` when quotes do not balance."""
    try:
        return shlex.split(segment, comments=True)
    except ValueError:
        return []


def program_index(tokens: list[str], raw: list[str] | None = None) -> int | None:
    """Index of the word that is the program: past assignments, introducers, redirects, transparent
    wrappers, runners (``uv run``, ``poetry run``, ``pyenv exec``) and ``find -exec``. ``raw`` (the same
    words with their quotes on) decides what is a redirect when the caller has it."""
    words = raw if raw is not None and len(raw) == len(tokens) else tokens
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if width := redirect_width(words, i):
            i += width
        elif _ASSIGNMENT.fullmatch(tok) or tok in COMMAND_INTRODUCERS:
            i += 1
        elif (target := runner_target(tokens, i)) is not None:
            if tokens[target] in ("-m", "--module") or tokens[target].startswith("--module="):
                return target
            i = target
        elif (wrapper := tok.rsplit("/", 1)[-1]) in WRAPPER_PROGRAMS:
            is_doppler_run = wrapper == "doppler" and tokens[i + 1 : i + 2] == ["run"]
            i = doppler_command_start(tokens, i) if is_doppler_run else i + 1
            i = skip_wrapper_operands(tokens, i, wrapper)
        elif wrapper in ("find", "gfind") and (target := find_exec_target(tokens, i)) is not None:
            i = target
        else:
            return i
    return None


#: Keywords whose next word is not the command they run: ``function NAME { cmd; }`` (and zsh's anonymous
#: ``function { cmd }``) and ``coproc NAME { cmd; }``. Nothing a skill writes uses either.
_HIDING_KEYWORDS = frozenset({"function", "coproc"})
_UNRESOLVED_CHARS = re.compile(r"[$`<>]")


def _hides_a_command(tokens: list[str], raw: list[str], first: int) -> bool:
    """A word after zsh's ``[[ ... ]]`` (zsh runs it) or a ``find`` with a second ``-exec`` (only the
    first is read as the program)."""
    if tokens[first] == "[[" and "]]" in raw:
        after = raw.index("]]") + 1
        return after < len(raw) and not redirect_width(raw, after)
    base = tokens[first].rsplit("/", 1)[-1]
    return base in ("find", "gfind") and sum(t in _FIND_EXEC_FLAGS for t in tokens) > 1


def _unreadable_word(word: str, raw: str) -> bool:
    """A program word the shell would still expand, or a ``{``/``}`` glued to it (zsh's group). A lone
    ``}`` closes a group and is no program."""
    if _UNRESOLVED_CHARS.search(word) or is_magic_word(raw):
        return True
    return "}" in unquoted(raw) and len(word) > 1


def unresolved_program(raw_segment: str) -> bool:
    """True when the word in the PROGRAM position (or the program a wrapper or ``find -exec`` runs)
    still contains a variable, a substitution, a glob, a brace list, ``=cmd``, a ``$'..'``/``$".."``
    string or a redirect character, or the segment hides its command (see :func:`_hides_a_command`).

    ``P=rm; $P -rf x`` runs the program ``rm`` and the checker sees ``$P``; ``{r,}m x`` and ``/bin/r?``
    are the same thing spelled with a brace list and a glob. A segment that only assigns
    (``X=$(cmd)``) has no program word and is fine; the substitution body is judged on its own.
    """
    tokens, raw = tokens_of(raw_segment), raw_words(raw_segment)
    words = raw if len(raw) == len(tokens) else tokens
    first, i = None, 0
    while i < len(tokens) and first is None:
        if width := redirect_width(words, i):
            i += width
        elif _ASSIGNMENT.fullmatch(tokens[i]) or tokens[i] in COMMAND_INTRODUCERS | {"(", ")"}:
            i += 1
        else:
            first = i
    if any(t in _HIDING_KEYWORDS for t in tokens[: i + 1]):
        return True  # `function NAME {`, or `coproc` (skipped above as an introducer)
    if first is None:
        return False
    if len(raw) != len(tokens):
        return True  # a spelling the two readers split differently cannot be judged
    wrapped = program_index(tokens, raw)
    if _hides_a_command(tokens, raw, first) or any(
        uv_unknown_option(tokens, k) for k in range(first, len(tokens))
    ):
        return (
            True  # `<wrapper> -- uv run --<hidden-opt> v rm x`: the uv word may sit past a wrapper
        )
    return any(
        _unreadable_word(tokens[k], raw[k]) or tokens[k] in _HIDING_KEYWORDS
        for k in {first, wrapped}
        if k is not None
    )


def unresolved_program_anywhere(command: str) -> bool:
    """True when any segment of the (normalised) command, or of any substitution body in it, has an
    unresolved program word."""
    if any(unresolved_program(raw) for raw in split_raw_segments(command)):
        return True
    return any(unresolved_program_anywhere(body) for body in substitution_bodies(command))
