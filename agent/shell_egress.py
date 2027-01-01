"""agent.shell_egress — network, remote-operand, and GitHub allowlist checks (PRD-094 OF-R3, PRD-112 R4/R5).

Pure text-only rules applied on every run:
- ``git``: refuses ``push``, ``remote add|set-url``, URL/``host:path`` operands on
  ``clone``/``fetch``/``pull``/``ls-remote``/``submodule add``, ``archive --remote``, dangerous
  ``-c`` overrides, and ``git config`` writes to remote/URL/HTTP/protocol/SSH keys. Named remotes
  (``origin``, ``upstream``) stay allowed for ``fetch``/``pull``/``ls-remote``, and ``git config``
  reads stay allowed.
- ``uv`` / ``pip*``: refuses remote index/find-links flags, ``--with <URL>``, and URL/``git+``
  requirements while keeping ``uv sync``, ``uv add <pkg>``, and ``uv run python ...`` allowed.
- ``gh``: inverted to a closed read-only allowlist (:data:`GH_READ_VERBS`); ``--hostname`` and any
  non-allowlisted or unknown subcommand are refused by default.
- ``rsync``: refuses remote host operands and ``-e``/``--rsh`` while keeping local copies allowed.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from .shell_egress_gh import (
    GH_HIGH_BLAST_DENY_PREFIXES,
    GH_READ_VERBS,
    _check_gh,
)
from .shell_egress_git import (
    _URL_SCHEME_RE,
    _check_git,
    _skip_global_flags,
)
from .shell_normalise import normalise
from .shell_programs import (
    COMMAND_INTRODUCERS,
    UV_VALUE_FLAGS,
    WRAPPER_PROGRAMS,
    doppler_command_start,
    find_exec_target,
    redirect_width,
    runner_target,
    skip_wrapper_operands,
)
from .shell_split import split_segments

__all__ = [
    "GH_HIGH_BLAST_DENY_PREFIXES",
    "GH_READ_VERBS",
    "segment_egress_reason",
    "segment_egress_refusal",
    "shell_egress_reason",
]

_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_REMOTE_RSYNC_RE = re.compile(
    r"^(?:rsync://|(?:[A-Za-z0-9._-]+@)?(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+):)"
)
_PIP_NAME_RE = re.compile(r"^pip(?:\d+(?:\.\d+)*)?$")

_UV_REMOTE_FLAGS = frozenset(
    "--index-url --extra-index-url --default-index --index -i --find-links -f --publish-url "
    "--mirror --python-downloads-json-url".split()
)
_UV_WITH_FLAGS = frozenset({"-w", "--with", "--with-editable", "--with-requirements", "--from"})
#: Single source of truth from ``agent/shell_programs.py`` (boolean flags like ``--native-tls``,
#: ``--script``, ``--gui-script`` stay excluded so they never eat the following subcommand/flag).
_UV_GLOBAL_VALUE_FLAGS = UV_VALUE_FLAGS
_UV_RUN_VALUE_FLAGS = UV_VALUE_FLAGS | _UV_WITH_FLAGS

_REMOTE_OPERAND_MSG = (
    "DENIED (remote_operand): '{construct}' — shell network access is closed. "
    "Use the MCP tool for the job, or report the blocker."
)
_GH_NOT_ALLOWLISTED_MSG = (
    "DENIED (gh_not_allowlisted): '{construct}' — gh is read-only here. "
    "Commit locally and ask the operator to do this in GitHub."
)


def _unwrap_wrappers_only(tokens: list[str]) -> tuple[str, list[str], int] | None:
    """Return ``(prog, args, idx)`` past redirects, assignments, introducers, transparent wrappers,
    and ``find -exec``, WITHOUT unwrapping ``uv run`` so ``uv`` flags remain visible."""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if width := redirect_width(tokens, i):
            i += width
            continue
        if _ASSIGNMENT_RE.fullmatch(tok) or tok in COMMAND_INTRODUCERS:
            i += 1
            continue
        prog = tok.rsplit("/", 1)[-1]
        if prog in WRAPPER_PROGRAMS:
            if prog == "doppler" and tokens[i + 1 : i + 2] != ["run"]:
                return (prog, tokens[i + 1 :], i)
            i = doppler_command_start(tokens, i) if prog == "doppler" else i + 1
            i = skip_wrapper_operands(tokens, i, prog)
            continue
        if prog in ("find", "gfind") and (target := find_exec_target(tokens, i)) is not None:
            i = target
            continue
        return (prog, tokens[i + 1 :], i)
    return None


def _unwrap_program_and_args(tokens: list[str]) -> tuple[str, list[str]] | None:
    """Return ``(prog, args)`` past env prefixes, introducers, runners, and transparent wrappers."""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if width := redirect_width(tokens, i):
            i += width
            continue
        if _ASSIGNMENT_RE.fullmatch(tok) or tok in COMMAND_INTRODUCERS:
            i += 1
            continue
        prog = tok.rsplit("/", 1)[-1]
        if (target := runner_target(tokens, i)) is not None:
            if tokens[target] in ("-m", "--module") or tokens[target].startswith("--module="):
                return ("python", tokens[target:])
            i = target
            continue
        if prog in WRAPPER_PROGRAMS:
            if prog == "doppler" and tokens[i + 1 : i + 2] != ["run"]:
                return (prog, tokens[i + 1 :])
            i = doppler_command_start(tokens, i) if prog == "doppler" else i + 1
            i = skip_wrapper_operands(tokens, i, prog)
            continue
        if prog in ("find", "gfind") and (target := find_exec_target(tokens, i)) is not None:
            i = target
            continue
        return (prog, tokens[i + 1 :])
    return None


def _is_remote_or_subst(tok: str) -> bool:
    return bool(_URL_SCHEME_RE.search(tok) or "$(" in tok or "`" in tok)


def _check_uv_short_cluster(label: str, tok: str, next_arg: str) -> tuple[str | None, int] | None:
    """Scan a single-dash short-flag cluster like ``-qihttp://...`` or ``-qwhttp://...``."""
    for idx, ch in enumerate(tok[1:]):
        if not ch.isalpha():
            break
        tail = tok[idx + 2 :]
        if ch in ("i", "f"):
            return f"{label} -{ch}", 1
        if ch == "w":
            target = tail if tail else next_arg
            if _is_remote_or_subst(target):
                return f"{label} -w {target}", 1
            return None, (1 if tail else 2)
    return None


def _check_uv_flag(
    label: str,
    args: list[str],
    i: int,
    *,
    stop_at_command: bool,
    value_flags: frozenset[str],
) -> tuple[str | None, int]:
    """Inspect one option token in ``uv``/``pip`` args; return ``(hit, step)``."""
    tok = args[i]
    flag, eq, val = tok.partition("=")
    if flag in _UV_REMOTE_FLAGS:
        return f"{label} {flag}", 1
    if flag in _UV_WITH_FLAGS:
        target = val if eq else (args[i + 1] if i + 1 < len(args) else "")
        if _is_remote_or_subst(target):
            return f"{label} {flag} {target}", 1
        return None, (1 if eq else 2)
    if not tok.startswith("--") and len(tok) > 2:
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if cluster_res := _check_uv_short_cluster(label, tok, nxt):
            return cluster_res
    if _is_remote_or_subst(tok):
        return f"{label} {tok}", 1
    return None, (2 if (stop_at_command and not eq and flag in value_flags) else 1)


def _check_uv_or_pip_args(
    label: str,
    args: list[str],
    *,
    check_url_positionals: bool,
    stop_at_command: bool = False,
    value_flags: frozenset[str] = frozenset(),
) -> str | None:
    """Check ``uv``/``pip`` arguments for remote index flags, ``--with <URL>``, or URL requirements.

    When ``stop_at_command=True`` (used for ``uv run`` and ``uv tool run``), scanning stops at the
    first non-flag positional (the target command) so the child program's own ``-f``/``-i`` flags
    are never misread as ``uv --find-links``/``--index-url``.
    """
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            if not stop_at_command and check_url_positionals:
                return next((f"{label} {t}" for t in args[i + 1 :] if _is_remote_or_subst(t)), None)
            break
        if tok.startswith("-") and tok != "-":
            hit, step = _check_uv_flag(
                label, args, i, stop_at_command=stop_at_command, value_flags=value_flags
            )
            if hit is not None:
                return hit
            i += step
            continue
        if check_url_positionals and _is_remote_or_subst(tok):
            return f"{label} {tok}"
        if stop_at_command:
            break
        i += 1
    return None


def _check_uv(args: list[str]) -> str | None:
    """Refuse remote index flags, ``--with <URL>``, ``uv publish``, and URL/``git+`` requirements
    on ``uv`` (R4c), including global flags placed before the subcommand."""
    rest = _skip_global_flags(args, _UV_GLOBAL_VALUE_FLAGS)
    sub_idx = len(args) - len(rest)
    leading = args[:sub_idx]
    if leading and (bad_lead := _check_uv_or_pip_args("uv", leading, check_url_positionals=False)):
        return bad_lead
    if not rest:
        return None
    sub, sub_args = rest[0], rest[1:]
    if sub == "publish":
        return "uv publish"
    if sub == "tool":
        tool_rest = _skip_global_flags(sub_args, _UV_GLOBAL_VALUE_FLAGS)
        tool_lead = sub_args[: len(sub_args) - len(tool_rest)]
        if tool_lead and (
            bad_tool_lead := _check_uv_or_pip_args(
                "uv tool", tool_lead, check_url_positionals=False
            )
        ):
            return bad_tool_lead
        if not tool_rest:
            return None
        tool_sub, tool_args = tool_rest[0], tool_rest[1:]
        return _check_uv_or_pip_args(
            f"uv tool {tool_sub}".strip(),
            tool_args,
            check_url_positionals=True,
            stop_at_command=(tool_sub == "run"),
            value_flags=_UV_RUN_VALUE_FLAGS,
        )
    return _check_uv_or_pip_args(
        f"uv {sub}",
        sub_args,
        check_url_positionals=sub in ("pip", "add", "sync", "lock", "run"),
        stop_at_command=(sub == "run"),
        value_flags=_UV_RUN_VALUE_FLAGS,
    )


def _check_rsync(args: list[str]) -> str | None:
    for tok in args:
        if (
            tok in ("-e", "--rsh")
            or tok.startswith("--rsh=")
            or (tok.startswith("-") and not tok.startswith("--") and "e" in tok[1:])
        ):
            return f"rsync {tok}"
        if not tok.startswith("-") and _REMOTE_RSYNC_RE.match(tok):
            return f"rsync {tok}"
    return None


def segment_egress_refusal(
    segment: str, *, tokens: list[str] | None = None
) -> tuple[str, str] | None:
    """Return ``("gh_not_allowlisted" | "remote_operand", construct)`` if ``segment`` performs
    refused network/remote/GitHub egress, else ``None``. Never raises."""
    if tokens is None:
        try:
            tokens = shlex.split(segment, comments=True)
        except ValueError:
            return None

    # Check `uv` before runner unwrapping so `uv run --with https://... python -m p` is caught.
    outer = _unwrap_wrappers_only(tokens)
    if outer is not None and outer[0] == "uv" and (bad_uv := _check_uv(outer[1])):
        return ("remote_operand", bad_uv)

    unwrapped = _unwrap_program_and_args(tokens)
    if unwrapped is None:
        return None
    prog, args = unwrapped
    if prog == "gh":
        return ("gh_not_allowlisted", bad_gh) if (bad_gh := _check_gh(args)) else None
    remote_hit: str | None = None
    if prog == "git":
        remote_hit = _check_git(args)
    elif prog == "rsync":
        remote_hit = _check_rsync(args)
    elif _PIP_NAME_RE.fullmatch(prog):
        remote_hit = _check_uv_or_pip_args(prog, args, check_url_positionals=True)
    return ("remote_operand", remote_hit) if remote_hit else None


def segment_egress_reason(segment: str) -> str | None:
    """Return a teaching denial message if ``segment`` performs network/write egress, else None."""
    found = segment_egress_refusal(segment)
    if found is None:
        return None
    code, construct = found
    if code == "gh_not_allowlisted":
        return _GH_NOT_ALLOWLISTED_MSG.format(construct=construct)
    return _REMOTE_OPERAND_MSG.format(construct=construct)


def shell_egress_reason(tool_name: str, tool_input: Any) -> str | None:
    """Return a teaching denial reason for ``Bash``/``Monitor`` egress calls, else ``None``."""
    if not isinstance(tool_input, dict):
        return None
    if tool_name != "Bash" and not (tool_name == "Monitor" and "command" in tool_input):
        return None
    raw = str(tool_input.get("command") or "")
    norm = normalise(raw)
    if norm is None:
        return None
    for seg in split_segments(norm):
        s = seg.strip()
        if not s:
            continue
        if reason := segment_egress_reason(s):
            return reason
    return None
