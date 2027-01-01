"""Bash classification: secret-path reads, the dangerous-program floor, segments, Python exec forms."""

from __future__ import annotations

import re
import shlex

from agent.protected_state import protected_write_refusal, segment_touches_protected_state

from ..shell_indirection import (
    PY_C_CLUSTER_RE,
    PY_M_CLUSTER_RE,
    PYTHON_INFO_FLAGS,
    STDIN_DEVICE_PREFIXES,
    without_redirects,
)
from ..shell_normalise import normalise
from ..shell_programs import (
    COMMAND_INTRODUCERS,
    WRAPPER_PROGRAMS,
    doppler_command_start,
    find_exec_target,
    is_python_name,
    redirect_width,
    runner_target,
    skip_wrapper_operands,
    unresolved_program_anywhere,
    uv_is_tool_run,
)
from ..shell_runners import (
    python_args,
    string_runner,
    unresolved_module_anywhere,
    unresolved_python_module,
)
from ..shell_split import split_segments as _split_segments
from .mcp import Decision
from .refusal import pipeline_refusal, shell_refusal
from .secret_paths import (
    _SECRET_PATH_EXCEPTIONS,
    _SECRET_PATH_RE,
    _is_secret_path,
)

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "_ASSIGNMENT_RE",
    "_DANGEROUS_PROGRAMS",
    "_FILE_READ_PROGRAMS",
    "_NESTED_SHELLS",
    "_PYTHON_ARBITRARY_MODULES",
    "_SECRET_PATH_EXCEPTIONS",
    "_SECRET_PATH_RE",
    "_WRAPPER_PROGRAMS",
    "_classify_bash",
    "_env_splits_a_string",
    "_is_arbitrary_python_args",
    "_is_python_program",
    "_is_secret_path",
    "_segment_program",
    "_segment_reads_secret",
    "_segment_redirects_from_secret",
    "_segment_tokens",
]

# --------------------------------------------------------------------------- #
# Secret-path read denial (AIRQ D-04 / OWASP ASI06; self-assessment §6 item 8)
# --------------------------------------------------------------------------- #
# The brain has no reason to read raw secret material: outbound credentials live with the code
# (Doppler → worker env), never in the model's context. Reading a `.env`/key file would only widen
# the blast radius of a goal-hijack (§1). PRD-112 R1/R1b moved the canonical pattern and glob
# matching to `agent/permissions/secret_paths.py` so every shell operand AND the `Read`/`Grep`/
# `Glob`/`NotebookRead` built-ins import the exact same compiled regex by identity.

#: Legacy shell file-reader list kept exported for callers/tests; PRD-112 R1 judges secret paths
#: by operand across EVERY program rather than gating on this program list.
_FILE_READ_PROGRAMS: frozenset[str] = frozenset(
    {
        "cat",
        "head",
        "tail",
        "less",
        "more",
        "strings",
        "xxd",
        "od",
        "base64",
        "source",
        ".",
        "cp",
        "mv",
    }
)


# --------------------------------------------------------------------------- #
# Bash classification
# --------------------------------------------------------------------------- #

#: Programs that are denied outright wherever they appear in a Bash command (ASI05 floor).
#:
#: This set — via ``DANGEROUS_TOOL_DENY_RULES`` → the SDK's ``disallowed_tools`` — is the
#: **complete** declarative floor. ``.claude/settings.json`` carries only a PARTIAL mirror (it
#: omits ``exec``, ``ftp``, ``kill``, ``killall``, ``mkfifo``, ``ncat``, ``netcat``, ``pip3``,
#: ``pkill``, ``sftp``, ``telnet``). That is safe — deny beats allow and ``disallowed_tools`` is
#: passed on every run (``agent/session.py``) — but an earlier comment here claimed the two were
#: "kept in sync", which was false. ``test_settings_deny_is_a_subset_of_the_code_floor`` pins the
#: real relationship: settings.json must be a SUBSET, never a superset, of this set.
#:
#: ``ffmpeg``/``ffprobe`` are here for PIPELINE INTEGRITY, not ASI05 — they are the one pair whose
#: risk is a wrong artifact rather than a dangerous host action (2026-08-18). A raw ``ffmpeg``
#: subprocess trips neither the §R6 semgrep import scan (``languages: [python]``, matches imports —
#: a subprocess never trips it) nor any egress gate, the blind spot already documented in
#: ``gtm_core/media_fetch.py``. Left open, a hand-authored filter chain silently bypasses
#: ``gtm_core.video_finish``, which owns grading, Pillow caption overlays and -14 LUFS loudness
#: and asserts the single-grade invariant — the module's OWN ``subprocess`` call is unaffected by
#: this set, because it never routes through the permission callback. ``ffprobe`` is denied
#: alongside it so verification routes through ``gtm_core.video_lint`` rather than ad-hoc probing.
_DANGEROUS_PROGRAMS: frozenset[str] = frozenset(
    {
        "rm",
        "rmdir",
        "curl",
        "wget",
        "npx",
        "uvx",  # npx's twin: fetches and executes an arbitrary package
        "npm",
        # Doppler injects every secret as a process env var, so printing the environment
        # dumps the lot into the transcript — the secret-echo ban by a route the secret-PATH
        # check cannot see, because no file is read. `env <cmd>` still resolves to <cmd>
        # (see _segment_program); only a bare dump lands here.
        "env",
        "printenv",
        "pip",
        "pip3",
        "sudo",
        "ssh",
        "scp",
        "sftp",
        "openssl",  # #860: `s_client` sends data to any host
        "socat",  # #860: nc's twin
        "nc",
        "ncat",
        "netcat",
        "telnet",
        "ftp",
        "dd",
        "chmod",
        "chown",
        "mkfifo",
        "eval",
        "exec",
        "kill",
        "pkill",
        "killall",
        "ffmpeg",
        "ffprobe",
    }
)

#: Programs that RUN another program. The floor is a claim about what executes, so these are
#: transparent: the wrapped program is classified, not the wrapper. Without this,
#: ``env curl …``, ``xargs curl …`` and ``timeout 5 curl …`` were all allowed while a bare
#: ``curl`` was denied — the denylist was matching first tokens, not shell semantics.
_WRAPPER_PROGRAMS = WRAPPER_PROGRAMS  # one home: agent/shell_programs.py

_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_PIP_NAME_RE = re.compile(r"^pip(?:\d+(?:\.\d+)*)?$")


def _env_splits_a_string(args: list[str]) -> bool:
    """True when ``env``'s options include ``-S``/``--split-string`` (it runs the string as a command)."""
    for tok in args:
        if _ASSIGNMENT_RE.fullmatch(tok):
            continue
        if not tok.startswith("-"):
            return False
        if tok.startswith("--split-string") or re.fullmatch(r"-[A-Za-z]*S.*", tok):
            return True
    return False


def _segment_program(segment: str) -> str | None:  # noqa: PLR0911 — one early return per shell case
    """Return the program a command segment actually RUNS.

    Skips ``FOO=bar`` env prefixes, and sees through transparent wrappers
    (:data:`_WRAPPER_PROGRAMS`) and ``find -exec`` to the program they execute — a denylist
    that stops at the first token is not a floor, it is a spelling test.

    Returns ``None`` for an empty/unparseable segment (treated as benign by the caller).
    """
    try:
        tokens = shlex.split(segment, comments=True)
    except ValueError:
        return ""  # unbalanced quotes etc. — unparseable ⇒ caller escalates

    i = 0
    saw_wrapper = False
    while i < len(tokens):
        tok = tokens[i]
        if width := redirect_width(tokens, i):  # `>f rm x`: a redirect is removed wherever it is
            i += width
            continue
        if _ASSIGNMENT_RE.fullmatch(tok) or tok in COMMAND_INTRODUCERS:
            i += 1  # `KEY=v rm x`, `then rm x`, `{ rm x`, `! rm x`: the program is the word after
            continue
        prog = tok.rsplit("/", 1)[-1]  # strip path prefix: /usr/bin/curl -> curl
        if uv_is_tool_run(tokens, i):
            return "uvx"  # `uv [<global-opt>...] tool run x` fetches and runs a package: uvx's twin, on the floor
        if (target := runner_target(tokens, i)) is not None:
            if tokens[target] in ("-m", "--module") or tokens[target].startswith("--module="):
                return "python"  # `uv run -m mod`
            i = target  # `uv run rm x`: the program is what the runner starts
            continue
        if prog == "doppler" and tokens[i + 1 : i + 2] != ["run"]:
            return prog  # only `doppler run -- cmd` wraps a command
        if prog in _WRAPPER_PROGRAMS:
            saw_wrapper = True
            if prog == "env" and _env_splits_a_string(tokens[i + 1 :]):
                return "env"  # `env -S 'cmd'` runs a string: report the floor program
            i = doppler_command_start(tokens, i) if prog == "doppler" else i + 1
            i = skip_wrapper_operands(tokens, i, prog)  # its flags, flag VALUES, durations
            continue

        if prog in ("find", "gfind") and (target := find_exec_target(tokens, i)) is not None:
            i = target  # `find … -exec <prog> …` runs <prog>: found like any program, past wrappers
            continue

        return prog

    # Nothing but wrappers and their operands. A bare `env` prints the whole environment —
    # and Doppler injects every secret as a process env var, so that is a secret dump by a
    # route the secret-PATH check cannot see (no file is read). Report it as `env` so the
    # denylist decides.
    return "env" if saw_wrapper else None


def _segment_tokens(segment: str) -> list[str]:
    """Best-effort shlex tokenization of a segment; ``[]`` on unbalanced quotes."""
    try:
        return shlex.split(segment, comments=True)
    except ValueError:
        return []


def _segment_reads_secret(segment: str) -> bool:
    """True when a file-reading segment targets a secret path in any of its arguments.

    Skips the program token and flag tokens (``-n5``); checks every remaining operand with
    ``_is_secret_path`` so ``cat .env``, ``head -n5 server.pem``, ``source .env`` all trip.
    """
    tokens = _segment_tokens(segment)
    saw_program = False
    for tok in tokens:
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tok):
            continue  # env-assignment prefix
        if not saw_program:
            saw_program = True  # first non-env token is the program name
            continue
        if tok.startswith("-"):
            continue  # a flag, not a path operand
        if _is_secret_path(tok):
            return True
    return False


def _segment_redirects_from_secret(segment: str) -> bool:
    """True when the segment reads a secret file via an input redirect (``cmd < .env``)."""
    for match in re.finditer(r"<\s*([^\s<>|&]+)", segment):
        if _is_secret_path(match.group(1)):
            return True
    return False


_NESTED_SHELLS: frozenset[str] = frozenset(
    {
        "bash",
        "sh",
        "zsh",
        "dash",
        "ash",
        "ksh",
        "csh",
        "tcsh",
        "fish",
    }
)


def _is_python_program(prog: str) -> bool:
    """Return True if prog is some Python: python, python3, python3.13t, pypy3, ipython."""
    return is_python_name(prog)


#: Standard Python modules whose invocation (-m <mod>) runs arbitrary in-memory code,
#: starts an interactive REPL/evaluator, opens an exfiltration network server, or executes packages.
_PYTHON_ARBITRARY_MODULES: frozenset[str] = frozenset(
    {
        "timeit",
        "trace",
        "profile",
        "cprofile",
        "pdb",
        "code",
        "codeop",
        "idlelib",
        "http",
        "http.server",
        "pip",
        "venv",
        "ensurepip",
        "pydoc",
        "webbrowser",
        "urllib",
        "urllib.request",
        # modules that read code (or a pickle, or SQL) from stdin: `echo '...' | python -m asyncio`
        "asyncio",
        "pickle",
        "sqlite3",
        "ipython",
        "ipykernel",
        "jupyter",
        "bpython",
        "ptpython",
        "pyrepl",
        "_pyrepl",
        "doctest",
        "tarfile",
        "zipfile",
    }
)


def _is_arbitrary_python_args(tokens: list[str]) -> bool:
    """Return True if tokens represent arbitrary python execution (-c, -, stdin, or eval/exec modules).

    A python that names no program (no script, no ``-m``) reads one from stdin, which is whatever the
    shell pipes in: ``python <<'EOF'``, ``echo … | python``, ``python < f.py`` are the same class as
    ``python -c`` and are denied the same way (PRD-075 A1-R21 audit). ``--version`` and ``-h`` read
    nothing and stay allowed.
    """
    tokens, from_process = without_redirects(tokens)
    if from_process:
        return True
    i = 0
    opt_takes_arg = frozenset({"-W", "-X", "--check-hash-based-pycs"})
    saw_info_flag = False
    while i < len(tokens):
        tok = tokens[i]
        if tok == "-c" or tok.startswith("-c") or tok == "-" or PY_C_CLUSTER_RE.fullmatch(tok):
            return True
        m_cluster = PY_M_CLUSTER_RE.fullmatch(tok)
        if m_cluster:
            mod = m_cluster.group(1) or (tokens[i + 1] if i + 1 < len(tokens) else "")
            mod_clean = mod.lower().split(":")[0]
            mod_base = mod_clean.split(".")[0]
            return (
                not mod
                or mod_clean in _PYTHON_ARBITRARY_MODULES
                or mod_base in _PYTHON_ARBITRARY_MODULES
            )
        if tok == "--":
            return bool(i + 1 < len(tokens) and tokens[i + 1] == "-")
        if not tok.startswith("-"):
            # A script file name/path; a device that carries a program from a pipe is not one.
            return tok.startswith(STDIN_DEVICE_PREFIXES)
        saw_info_flag = saw_info_flag or tok in PYTHON_INFO_FLAGS
        i += 2 if tok in opt_takes_arg else 1
    return not saw_info_flag  # no program named: stdin is the program


def _classify_segment(segment: str, program: str, *, confined: bool = False) -> Decision:
    # PRD-112 R0-R5: check unified text-only refusals (secret operands/globs, recursive readers,
    # env dumps, network clients, remote operands, dangerous env prefixes, non-allowlisted gh).
    if shell_refusal(segment, program, confined=confined) is not None:
        return "deny"
    if program in _DANGEROUS_PROGRAMS or _PIP_NAME_RE.fullmatch(program):
        return "deny"
    if segment_touches_protected_state(segment, program, _segment_tokens(segment)):
        # The brain may not settle its own "outcome unknown", write ledgers/cockpit state, or egress.
        return "deny"
    if string_runner(program, _segment_tokens(segment), segment) or unresolved_python_module(
        segment
    ):
        return "deny"  # a tool that runs a command string, or a module still to be expanded
    if _is_python_program(program):
        # Block raw arbitrary code exec forms:
        #   python -c '...'   — explicit inline flag
        #   python - <<'HD'   — stdin heredoc (semantically identical to -c; the `-` arg means
        #                       "read from stdin", which is whatever the shell pipes in)
        #   python -m <module> where module executes arbitrary code or provides interactive shell/egress
        # Script paths, safe module calls (-m), and other invocation forms are allowed.
        toks = _segment_tokens(segment)
        args_tokens = python_args(toks)  # also past `uv run`, `poetry run`, `pyenv exec`
        if args_tokens is None:  # a Python found past a `find -exec` or a wrapper
            py_idx = next(
                (j for j, t in enumerate(toks) if _is_python_program(t.rsplit("/", 1)[-1])), -1
            )
            args_tokens = toks[py_idx + 1 :] if py_idx != -1 else toks[1:]
        return "deny" if _is_arbitrary_python_args(args_tokens) else "allow"
    if program in _NESTED_SHELLS:
        return "escalate"  # nested shell can run anything ⇒ never auto-allow
    return "allow"  # PRD-094: non-egress, non-dangerous program


def _classify_bash(command: str, *, confined: bool = False) -> Decision:  # noqa: PLR0911 — one early return per shell case
    """Classify a Bash command by inspecting every chained segment's program.

    Precedence across segments: any ``deny`` ⇒ deny; else any ``escalate`` ⇒ escalate;
    else ``allow``. Empty commands are escalated (nothing to vet ⇒ fail closed).
    """
    if not command or not command.strip():
        return "escalate"

    # Join shell line-continuations (a trailing ``\`` before a newline) into one logical line
    # BEFORE splitting. The brain routinely emits multi-line commands with ``\`` continuations
    # (every skill that documents a wrapped command does this). Without this, splitting on ``\n``
    # produced segments ending in a dangling backslash, which ``shlex.split`` cannot parse →
    # ``_segment_program`` returned ``""`` → the whole command wrongly **escalated** (and was
    # denied). That was the real, systemic block: it hit any skill with a multi-line command,
    # including the account-dossier visuals/build steps. Single-line commands were unaffected,
    # which is exactly why earlier single-line tests passed while the live multi-line calls failed.
    # (Done by `normalise`, which REMOVES them as the shell does: joining with a space turned
    # ``r\<newline>m`` into ``r m`` and let it past the floor, the destructive table and the ledger rule.)
    normalised = normalise(command)
    if (
        normalised is None
        or unresolved_program_anywhere(normalised)
        or unresolved_module_anywhere(normalised)
    ):
        return "deny"  # a control character, `$P -rf x` or `-m $M`: nothing can say what would run
    command = normalised

    if protected_write_refusal("Bash", {"command": command}):
        return "deny"  # check write destinations/settle before split_segments lifts `$(...)` out

    cleaned = [s.strip() for s in _split_segments(command) if s.strip()]
    if pipeline_refusal(cleaned, confined=confined, normalised=command) is not None:
        return "deny"

    worst: Decision = "allow"
    for segment in cleaned:
        program = _segment_program(segment)
        if program is None:
            # Pure assignment or bare redirect segments (`X=.env`, `UV_INDEX_URL=...`, `< .env`)
            # carry no program word but are still checked by PRD-112 R1/R4d before continuing.
            if shell_refusal(segment, "", confined=confined) is not None:
                return "deny"
            continue  # nothing executable in this segment
        if program == "":
            return "escalate"  # unparseable ⇒ fail closed immediately

        seg_decision = _classify_segment(segment, program, confined=confined)
        if seg_decision == "deny":
            return "deny"
        if seg_decision == "escalate":
            worst = "escalate"
    return worst
