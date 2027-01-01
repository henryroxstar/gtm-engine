"""Shared environment-dump and dangerous-exec-env predicates (PRD-112 R2 & R4d).

Moved out of ``agent/hosted_shell.py`` and ``agent/script_exec.py`` so operator runs and hosted
runs share one source of truth. Hosted's own stricter rules (e.g. refusing every ``ps`` and
every ``set`` with flags) stay in ``agent/hosted_shell.py``.

Pure leaf module: imports nothing from ``agent.permissions`` or ``agent.hosted_shell``.
"""

from __future__ import annotations

import re

from gtm_core.secret_names import is_secret_name

from .shell_programs import (
    COMMAND_INTRODUCERS,
    WRAPPER_PROGRAMS,
    doppler_command_start,
    find_exec_target,
    redirect_width,
    runner_target,
    skip_wrapper_operands,
)

__all__ = [
    "DANGEROUS_EXEC_ENV",
    "awk_reads_environ",
    "compgen_dumps_env",
    "declarer_dumps_env",
    "is_secret_name",
    "jq_reads_env",
    "ps_dumps_env",
    "secret_env_expansion",
    "segment_env_dump",
    "segment_exec_env_prefix",
]

#: Environment variables whose assignment turns an allowed program into arbitrary code execution
#: or a remote network route. Shared by operator runs (PRD-112 R4d) and hosted runs
#: (``agent/script_exec.py`` / ``agent/hosted_shell.py``).
DANGEROUS_EXEC_ENV: frozenset[str] = frozenset(
    (
        "PYTHONPATH PYTHONSTARTUP PYTHONHOME NODE_OPTIONS NODE_PATH PERL5OPT PERL5LIB RUBYOPT "
        "RUBYLIB BASH_ENV ENV LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT DYLD_INSERT_LIBRARIES "
        "DYLD_LIBRARY_PATH TAR_OPTIONS LESSOPEN ZIPOPT UNZIP UNZIPOPT MAKEFLAGS GNUMAKEFLAGS "
        # network proxy, rsync, pip index/config, home/XDG config, and grep/rg config redirects
        "HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy "
        "RSYNC_RSH RSYNC_CONNECT_PROG RSYNC_PROXY "
        "PIP_INDEX_URL PIP_EXTRA_INDEX_URL PIP_FIND_LINKS PIP_CONFIG_FILE "
        "XDG_CONFIG_HOME HOME RIPGREP_CONFIG_PATH GREP_OPTIONS "
        # git runs the program these name (a pager, a diff driver, an ssh command, an editor) or
        # reads a config / repository the run chose
        "GIT_EXTERNAL_DIFF GIT_PAGER GIT_SSH GIT_SSH_COMMAND GIT_ASKPASS GIT_EDITOR "
        "GIT_SEQUENCE_EDITOR GIT_PROXY_COMMAND GIT_EXEC_PATH GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM "
        "GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS GIT_DIR GIT_WORK_TREE "
        # gh routes API calls to a foreign host or executes browser/pager when these are set (R4d)
        "GH_HOST GH_CONFIG_DIR GH_REPO GH_BROWSER BROWSER GH_PAGER GH_FORCE_TTY "
        # uv reads project, interpreter, config, index and sync choices from these, as its flags do
        "UV_PROJECT UV_PROJECT_ENVIRONMENT UV_PYTHON UV_PYTHON_INSTALL_DIR UV_PYTHON_DOWNLOADS "
        "UV_PYTHON_DOWNLOADS_JSON_URL UV_PUBLISH_URL "
        "UV_NO_MANAGED_PYTHON UV_MANAGED_PYTHON UV_CONFIG_FILE UV_ENV_FILE UV_CACHE_DIR UV_INDEX "
        "UV_INDEX_URL UV_EXTRA_INDEX_URL UV_DEFAULT_INDEX UV_FIND_LINKS UV_OVERRIDE UV_CONSTRAINT "
        "UV_BUILD_CONSTRAINT UV_NO_SYNC UV_TOOL_DIR UV_TOOL_BIN_DIR UV_INSTALL_DIR "
        "UV_PREVIEW_FEATURES UV_INSECURE_HOST UV_PYTHON_PREFERENCE UV_KEYRING_PROVIDER "
        "UV_NO_BUILD_ISOLATION UV_EXTRA_BUILD_DEPENDENCIES UV_RUN_RECURSION_DEPTH"
    ).split()
)

_EXPANSION = re.compile(r"\$\{?#?([A-Za-z_][A-Za-z0-9_]*)")
_COMPGEN_VARIABLES = re.compile(r"-A\s*(variable|export)\b")
_JQ_ENV = re.compile(r"(?<![\w$.])env(?![\w])|\$ENV\b")
_JQ_OPT_FLAG_RE = re.compile(r"-(?:[A-Za-z]+|-[A-Za-z0-9-]+)$")
_ASSIGN_NAME_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=")
_BSD_PS_FLAGS_RE = re.compile(r"^[A-Za-z]+$")
_AWK_NAMES: frozenset[str] = frozenset({"awk", "gawk", "mawk", "nawk"})
_DECLARER_DUMPERS: frozenset[str] = frozenset({"declare", "typeset", "export"})
_DECLARER_ASSIGNERS: frozenset[str] = frozenset({"declare", "typeset", "export", "readonly"})
_ENV_VALUE_OPTS: frozenset[str] = frozenset(
    {"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}
)


def secret_env_expansion(text: str) -> str | None:
    """Return ``$NAME`` (or ``${!…}``) when ``text`` expands a secret or indirect variable."""
    if "${!" in text:
        return "${!…}"
    for match in _EXPANSION.finditer(text):
        name = match.group(1)
        if is_secret_name(name):
            return f"${name}"
    return None


def declarer_dumps_env(base: str, args: list[str]) -> str | None:
    """Return the construct when ``declare``/``typeset``/``export`` prints the environment or
    creates a nameref indirection (``declare -n``)."""
    if base not in _DECLARER_DUMPERS:
        return None
    flags = "".join(a[1:] for a in args if a[:1] in "-+" and a not in ("-", "+", "--"))
    operands = [a for a in args if a[:1] not in "-+"]
    if base in ("declare", "typeset") and "n" in flags:
        return f"{base} -n"
    if "p" in flags or not operands:
        return f"{base} {' '.join(args)}".strip()
    return None


def compgen_dumps_env(base: str, args: list[str]) -> str | None:
    """Return the construct when ``compgen`` enumerates environment/shell variables."""
    if base != "compgen":
        return None
    if any(
        a[:1] == "-" and a[1:2] != "-" and set(a[1:]) & {"v", "e"} for a in args
    ) or _COMPGEN_VARIABLES.search(" ".join(args)):
        return f"compgen {' '.join(args)}".strip()
    return None


def ps_dumps_env(base: str, args: list[str]) -> str | None:
    """Return the construct when ``ps`` is asked to print process environments (``e``/``eww``/``-E``).

    ``ps aux`` and POSIX ``ps -ef`` stay allowed on operator runs; hosted keeps its own stricter
    refusal of every ``ps`` invocation.
    """
    if base != "ps":
        return None
    for tok in args:
        if tok == "--":
            break
        if tok in ("--environment", "-E", "-eww"):
            return f"ps {tok}"
        if tok.startswith("-") and not tok.startswith("--") and "E" in tok[1:]:
            return f"ps {tok}"
        if (
            not tok.startswith("-")
            and _BSD_PS_FLAGS_RE.fullmatch(tok)
            and ("e" in tok or "E" in tok)
        ):
            return f"ps {tok}"
    return None


_STDIN_SCRIPT_PREFIXES: tuple[str, ...] = ("/dev/stdin", "/dev/fd/", "/proc/self/fd/", "<(")


def _is_stdin_script(val: str) -> bool:
    v = val.strip()
    return v == "-" or v.startswith(_STDIN_SCRIPT_PREFIXES)


_AWK_SYMTAB_RE = re.compile(r"\b(?:SYMTAB|FUNCTAB)\b")


def awk_reads_environ(base: str, args: list[str]) -> str | None:
    """Return the construct when ``awk`` references ``ENVIRON``/``SYMTAB`` or reads a program from stdin."""
    if base not in _AWK_NAMES:
        return None
    if any("ENVIRON" in a or _AWK_SYMTAB_RE.search(a) for a in args):
        return f"{base} ENVIRON"
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            break
        flag, eq, val = tok.partition("=")
        if flag in ("-f", "-E", "--file", "--exec"):
            target = val if eq else (args[i + 1] if i + 1 < len(args) else "")
            if _is_stdin_script(target):
                return f"{base} {flag} {target}"
            i += 1 if eq else 2
            continue
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            for idx, ch in enumerate(tok[1:]):
                if ch in ("f", "E"):
                    tail = tok[idx + 2 :]
                    target = tail if tail else (args[i + 1] if i + 1 < len(args) else "")
                    if _is_stdin_script(target):
                        return f"{base} -{ch} {target}"
                    i += 1 if tail else 2
                    break
            else:
                i += 1
            continue
        i += 1
    return None


def _gh_jq_reads_env(args: list[str]) -> str | None:
    """Return ``gh --jq env`` when ``gh`` passes an env-reading expression to embedded ``gojq``."""
    i = 0
    while i < len(args):
        tok = args[i]
        val: str | None = None
        if tok in ("--jq", "-q"):
            val = args[i + 1] if i + 1 < len(args) else ""
            i += 2
        elif tok.startswith("--jq="):
            val = tok.split("=", 1)[1]
            i += 1
        elif tok.startswith("-") and not tok.startswith("--") and "q" in tok[1:]:
            q_idx = tok.index("q", 1)
            rest_val = tok[q_idx + 1 :]
            if rest_val:
                val = rest_val
                i += 1
            else:
                val = args[i + 1] if i + 1 < len(args) else ""
                i += 2
        else:
            i += 1
            continue
        if val and (_JQ_ENV.search(val) or "$(" in val or "`" in val):
            return "gh --jq env"
    return None


def jq_reads_env(base: str, args: list[str]) -> str | None:
    """Return the construct when ``jq`` (or ``gh --jq``) reads ``env``/``$ENV`` or stdin scripts."""
    if base == "gh":
        return _gh_jq_reads_env(args)
    if base != "jq":
        return None
    after_dd = False
    i = 0
    while i < len(args):
        a = args[i]
        if not after_dd and a == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd:
            flag, eq, val = a.partition("=")
            if flag in ("-f", "--from-file"):
                target = val if eq else (args[i + 1] if i + 1 < len(args) else "")
                if _is_stdin_script(target):
                    return f"jq {flag} {target}"
                i += 1 if eq else 2
                continue
            if a.startswith("-") and not a.startswith("--") and "f" in a[1:]:
                f_idx = a.index("f", 1)
                tail = a[f_idx + 1 :]
                target = tail if tail else (args[i + 1] if i + 1 < len(args) else "")
                if _is_stdin_script(target):
                    return f"jq -f {target}"
                i += 1 if tail else 2
                continue
            if _JQ_OPT_FLAG_RE.fullmatch(a):
                i += 1
                continue
        if _JQ_ENV.search(a):
            return "jq env"
        i += 1
    return None


def _strip_redirects(tokens: list[str]) -> list[str]:
    """Remove shell redirect tokens (``2>/dev/null``, ``> /tmp/out``, ``2>&1``) from ``tokens``."""
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if width := redirect_width(tokens, i):
            i += width
            continue
        out.append(tokens[i])
        i += 1
    return out


def _program_args(tokens: list[str], program: str) -> list[str]:
    """Strip redirects first, then walk past assignments/introducers/runners/wrappers so a leading
    redirect target naming the builtin (``2>/tmp/set set``) never shadows the actual command."""
    if not program:
        return []
    clean = _strip_redirects(tokens)
    i = 0
    while i < len(clean):
        tok = clean[i]
        if _ASSIGN_NAME_RE.match(tok) or tok in COMMAND_INTRODUCERS:
            i += 1
            continue
        base = tok.rsplit("/", 1)[-1]
        if base == program:
            return clean[i + 1 :]
        if (target := runner_target(clean, i)) is not None:
            i = target
            continue
        if base in WRAPPER_PROGRAMS:
            if base == "doppler" and clean[i + 1 : i + 2] != ["run"]:
                return clean[i + 1 :]
            i = doppler_command_start(clean, i) if base == "doppler" else i + 1
            i = skip_wrapper_operands(clean, i, base)
            continue
        if base in ("find", "gfind") and (target := find_exec_target(clean, i)) is not None:
            i = target
            continue
        break
    return clean[1:] if clean and clean[0].rsplit("/", 1)[-1] == program else []


def segment_env_dump(segment: str, program: str, tokens: list[str]) -> str | None:
    """Return the offending construct if ``segment`` dumps the environment or expands a secret var."""
    if found := secret_env_expansion(segment):
        return found
    base = program.rsplit("/", 1)[-1] if program else ""
    if not base:
        return None
    args = _program_args(tokens, base)
    if base == "set" and not args:
        return "set"
    for check in (
        declarer_dumps_env,
        compgen_dumps_env,
        ps_dumps_env,
        awk_reads_environ,
        jq_reads_env,
    ):
        if hit := check(base, args):
            return hit
    return None


def _scan_env_invocation(tokens: list[str], start: int) -> tuple[str | None, int]:
    """Scan an ``env`` invocation from ``start`` (after ``env``); return ``(bad_var, next_idx)``."""
    j, n = start, len(tokens)
    while j < n:
        t = tokens[j]
        if t == "--":
            return None, j + 1
        if t in _ENV_VALUE_OPTS:
            j += 2
            continue
        if t.startswith("-"):
            j += 1
            continue
        if m := _ASSIGN_NAME_RE.match(t):
            if m.group(1) in DANGEROUS_EXEC_ENV:
                return m.group(1), j
            j += 1
            continue
        break
    return None, j


def _printf_v_targets(clean: list[str]) -> list[str]:
    targets: list[str] = []
    i = 0
    while i < len(clean):
        tok = clean[i]
        if tok == "--":
            break
        if tok.startswith("-") and not tok.startswith("--") and "v" in tok[1:]:
            v_idx = tok.index("v", 1)
            tail = tok[v_idx + 1 :]
            targets.append(tail if tail else (clean[i + 1] if i + 1 < len(clean) else ""))
            i += 1 if tail else 2
            continue
        i += 1
    return targets


def _read_targets(clean: list[str]) -> list[str]:
    targets: list[str] = []
    i = 0
    while i < len(clean):
        tok = clean[i]
        if tok == "--":
            targets.extend(clean[i + 1 :])
            break
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            if "a" in tok[1:]:
                a_idx = tok.index("a", 1)
                tail = tok[a_idx + 1 :]
                targets.append(tail if tail else (clean[i + 1] if i + 1 < len(clean) else ""))
                i += 1 if tail else 2
                continue
            i += 2 if (len(tok) == 2 and tok[1] in "dinNptu") else 1
            continue
        targets.append(tok)
        i += 1
    return targets


def _mapfile_targets(clean: list[str]) -> list[str]:
    pos: list[str] = []
    i = 0
    while i < len(clean):
        tok = clean[i]
        if tok == "--":
            pos.extend(clean[i + 1 :])
            break
        if tok.startswith("-") and len(tok) > 1:
            i += 2 if (len(tok) == 2 and tok[1] in "dnOsuCc") else 1
            continue
        pos.append(tok)
        i += 1
    return pos[-1:]


def _indirect_env_writer(base: str, args: list[str]) -> str | None:
    """Detect ``printf -v VAR``, ``read VAR``, ``mapfile``/``readarray``, ``for``/``select``,
    and ``getopts`` targeting a member of :data:`DANGEROUS_EXEC_ENV`."""
    clean = _strip_redirects(args)
    if base == "printf":
        targets = _printf_v_targets(clean)
    elif base == "read":
        targets = _read_targets(clean)
    elif base in ("mapfile", "readarray"):
        targets = _mapfile_targets(clean)
    elif base in ("for", "select") and clean and not clean[0].startswith("(("):
        targets = [clean[0]]
    elif base == "getopts" and len(clean) >= 2:
        targets = [clean[1]]
    else:
        return None
    for name in targets:
        var = name.split("[", 1)[0]
        if var in DANGEROUS_EXEC_ENV:
            return var
    return None


def segment_exec_env_prefix(tokens: list[str]) -> str | None:  # noqa: C901, PLR0911, PLR0912
    """Return the variable name when ``tokens`` assigns a member of :data:`DANGEROUS_EXEC_ENV`.

    Catches leading prefixes (``UV_INDEX_URL=... uv sync``), assignments passed through chained,
    runner-wrapped, or wrapper-prefixed ``env`` (``uv run env GIT_SSH_COMMAND=...``,
    ``timeout 5 env GIT_SSH_COMMAND=...``), ``export``/``declare``/``typeset``/``readonly`` writes,
    and indirect writers (``printf -v``, ``read``, ``mapfile``, ``for``, ``getopts``).
    """
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if width := redirect_width(tokens, i):
            i += width
            continue
        if m := _ASSIGN_NAME_RE.match(tok):
            if m.group(1) in DANGEROUS_EXEC_ENV:
                return m.group(1)
            i += 1
            continue
        base = tok.rsplit("/", 1)[-1]
        if base == "env":
            bad, i = _scan_env_invocation(tokens, i + 1)
            if bad is not None:
                return bad
            continue
        if base in _DECLARER_ASSIGNERS:
            for arg in _strip_redirects(tokens[i + 1 :]):
                if arg.startswith(("-", "+")):
                    continue
                if m := _ASSIGN_NAME_RE.match(arg):
                    if m.group(1) in DANGEROUS_EXEC_ENV:
                        return m.group(1)
                elif arg in DANGEROUS_EXEC_ENV:
                    return arg
            return None
        if indirect := _indirect_env_writer(base, tokens[i + 1 :]):
            return indirect
        if tok in COMMAND_INTRODUCERS:
            i += 1
            continue
        if (target := runner_target(tokens, i)) is not None:
            i = target
            continue
        if base in WRAPPER_PROGRAMS:
            if base == "doppler" and tokens[i + 1 : i + 2] != ["run"]:
                return None
            i = doppler_command_start(tokens, i) if base == "doppler" else i + 1
            i = skip_wrapper_operands(tokens, i, base)
            continue
        if base in ("find", "gfind") and (target := find_exec_target(tokens, i)) is not None:
            i = target
            continue
        break
    return None
