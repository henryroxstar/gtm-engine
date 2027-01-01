"""Unified shell refusal codes, teaching messages, and text-only checks (PRD-112 R0/R1c/R3).

One home for every PRD-112 refusal reason:
- ``agent/permissions/shell.py`` calls :func:`shell_refusal` to decide ``deny``.
- ``agent/permissions/ladder.py`` and ``agent/permissions/gate.py`` call :func:`command_refusal`
  so the brain's denial text, cockpit stop text, and ``denials.jsonl`` ``reason`` field all come
  from the same :class:`Refusal` value.

Pure text-only: never touches the filesystem, never spawns a subprocess, never raises on
malformed input (T-A4 / T-A10).
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from ..shell_egress import segment_egress_refusal
from ..shell_env_reads import segment_env_dump, segment_exec_env_prefix
from ..shell_indirection import split_raw_segments
from ..shell_normalise import normalise
from ..shell_programs import NETWORK_CLIENTS
from ..shell_split import split_segments
from ..shell_substitutions import extract_substitutions
from .recursive_reads import (
    SECRET_ROOTS,
    cd_secret_root_refusal,
    find_pipe_xargs_refusal,
    find_subst_secret_refusal,
    recursive_secret_refusal,
)
from .secret_operands import secret_operand_refusal
from .secret_paths import _raw_words, _unquote_word

__all__ = [
    "SECRET_ROOTS",
    "Refusal",
    "ShellRefusal",
    "command_refusal",
    "pipeline_refusal",
    "recursive_secret_refusal",
    "shell_refusal",
]


class ShellRefusal(StrEnum):
    """Closed set of PRD-112 shell refusal reason codes (pinned by T-A5)."""

    SECRET_PATH = "secret_path"  # nosec B105 — closed reason code, not a credential
    SECRET_GLOB = "secret_glob"  # nosec B105 — closed reason code, not a credential
    SECRET_RECURSIVE = "secret_recursive"  # nosec B105 — closed reason code, not a credential
    ENV_DUMP = "env_dump"
    NETWORK_CLIENT = "network_client"
    REMOTE_OPERAND = "remote_operand"
    EXEC_ENV_PREFIX = "exec_env_prefix"
    GH_NOT_ALLOWLISTED = "gh_not_allowlisted"


@dataclass(frozen=True)
class Refusal:
    """One structured shell refusal: closed code plus brain-facing message naming the construct."""

    code: ShellRefusal
    message: str


_DEV_SOCKET_RE = re.compile(r"/dev/(?:tcp|udp)/[^\s<>|&;()'\"`]+")

_TEMPLATES: dict[ShellRefusal, str] = {
    ShellRefusal.SECRET_PATH: (
        "DENIED (secret_path): '{construct}' looks like a secret file. "
        "Read the .example file instead, or ask the operator for the one value needed."
    ),
    ShellRefusal.SECRET_GLOB: (
        "DENIED (secret_glob): '{construct}' is a glob that can match a secret file. "
        "Read the .example file instead, or ask the operator for the one value needed."
    ),
    ShellRefusal.SECRET_RECURSIVE: (
        "DENIED (secret_recursive): '{construct}' runs a recursive read of this root that can "
        "print secret files. Use rg or the Grep tool (which honour .gitignore), or name a source "
        "directory."
    ),
    ShellRefusal.ENV_DUMP: (
        "DENIED (env_dump): '{construct}' prints every environment variable or reads a secret "
        "variable. Ask the operator for the one setting by name."
    ),
    ShellRefusal.NETWORK_CLIENT: (
        "DENIED (network_client): '{construct}' — shell network access is closed. "
        "Use the MCP tool for the job, or report the blocker."
    ),
    ShellRefusal.REMOTE_OPERAND: (
        "DENIED (remote_operand): '{construct}' — shell network access is closed. "
        "Use the MCP tool for the job, or report the blocker."
    ),
    ShellRefusal.EXEC_ENV_PREFIX: (
        "DENIED (exec_env_prefix): '{construct}' changes what the program runs or where it "
        "connects. Run the command without it."
    ),
    ShellRefusal.GH_NOT_ALLOWLISTED: (
        "DENIED (gh_not_allowlisted): '{construct}' — gh is read-only here. "
        "Commit locally and ask the operator to do this in GitHub."
    ),
}


def _make_refusal(code: ShellRefusal, construct: str) -> Refusal:
    clean = (construct or code.value).strip()[:80]
    return Refusal(code=code, message=_TEMPLATES[code].format(construct=clean))


def _safe_tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment, comments=True)
    except ValueError:
        return segment.split()


def _dev_socket_match(segment: str, tokens: list[str]) -> str | None:
    """Detect ``/dev/tcp/...`` and ``/dev/udp/...`` across raw, unquoted, and ANSI-C forms."""
    if "/" not in segment:
        return None
    if m := _DEV_SOCKET_RE.search(segment):
        return m.group(0)
    for tok in tokens:
        if m := _DEV_SOCKET_RE.search(tok):
            return m.group(0)
    if "$'" in segment or '$"' in segment:
        for raw in _raw_words(segment):
            unq, _ = _unquote_word(raw)
            if m := _DEV_SOCKET_RE.search(unq):
                return m.group(0)
    return None


def shell_refusal(segment: str, program: str, *, confined: bool = False) -> Refusal | None:  # noqa: PLR0911
    """Single source of truth for PRD-112 refusals on one shell command segment (R0).

    Pure text-only: never raises on malformed input. Returns ``None`` when no PRD-112 rule fires
    (other floors such as ``_DANGEROUS_PROGRAMS`` or ``python -c`` still run in ``shell.py``).
    """
    if not segment or not segment.strip():
        return None
    tokens = _safe_tokens(segment)
    prog = program.rsplit("/", 1)[-1] if program else ""

    # 1. R4d: dangerous execution/network env assignment prefix.
    if env_name := segment_exec_env_prefix(tokens):
        return _make_refusal(ShellRefusal.EXEC_ENV_PREFIX, env_name)
    # 2. R3: bash /dev/tcp or /dev/udp socket redirect, or a network client program.
    if dev_socket := _dev_socket_match(segment, tokens):
        return _make_refusal(ShellRefusal.NETWORK_CLIENT, dev_socket)
    if prog in NETWORK_CLIENTS:
        return _make_refusal(ShellRefusal.NETWORK_CLIENT, prog)
    # 3. R4a/b/c & R5: git/uv/pip/rsync remote operands and gh read-only allowlist.
    if egress := segment_egress_refusal(segment, tokens=tokens):
        return _make_refusal(ShellRefusal(egress[0]), egress[1])
    # 4. R2: environment dumps and secret-shaped variable expansions.
    if env_construct := segment_env_dump(segment, prog, tokens):
        return _make_refusal(ShellRefusal.ENV_DUMP, env_construct)
    # 5. R1c: unguarded recursive readers over repo/home/deploy roots or with ignore disabled.
    if rec_construct := recursive_secret_refusal(segment, tokens, prog, confined=confined):
        return _make_refusal(ShellRefusal.SECRET_RECURSIVE, rec_construct)
    # 6. R1 / R1b: any operand (or assignment value / redirect target) naming or globbing a secret.
    if sec_hit := secret_operand_refusal(segment, prog):
        return _make_refusal(ShellRefusal(sec_hit[0]), sec_hit[1])
    return None


def pipeline_refusal(
    segments: list[str], *, confined: bool = False, normalised: str = ""
) -> Refusal | None:
    """Check cross-segment recursive pipelines (``find <secret_root> | xargs``) and pre-split
    egress commands whose subcommand/operand uses ``$(...)`` or backticks."""
    if normalised and ("$(" in normalised or "`" in normalised):
        for raw_seg in split_raw_segments(normalised):
            s = raw_seg.strip()
            if s and ("$(" in s or "`" in s) and (egress := segment_egress_refusal(s)):
                return _make_refusal(ShellRefusal(egress[0]), egress[1])
        _, inner_cmds = extract_substitutions(normalised)
        if inner_cmds:
            inner_tok_lists = [
                [_safe_tokens(seg) for seg in split_segments(inner) if seg.strip()]
                for inner in inner_cmds
            ]
            if hit := find_subst_secret_refusal(inner_tok_lists, confined=confined):
                return _make_refusal(ShellRefusal.SECRET_RECURSIVE, hit)
    if len(segments) >= 2:
        tok_lists = [_safe_tokens(seg) for seg in segments if seg]
        if hit := find_pipe_xargs_refusal(tok_lists, confined=confined):
            return _make_refusal(ShellRefusal.SECRET_RECURSIVE, hit)
        if hit := cd_secret_root_refusal(tok_lists, confined=confined):
            return _make_refusal(ShellRefusal.SECRET_RECURSIVE, hit)
    return None


def command_refusal(
    tool_name: str, tool_input: Mapping[str, object] | None, *, confined: bool = False
) -> Refusal | None:
    """Return the first :class:`Refusal` across all segments of a ``Bash``/``Monitor`` call."""
    if not isinstance(tool_input, Mapping):
        return None
    if tool_name != "Bash" and not (tool_name == "Monitor" and "command" in tool_input):
        return None
    raw = tool_input.get("command")
    if not isinstance(raw, str) or not raw.strip():
        return None
    norm = normalise(raw)
    if norm is None:
        return None
    from .shell import _segment_program

    cleaned = [seg.strip() for seg in split_segments(norm) if seg.strip()]
    for seg in cleaned:
        prog = _segment_program(seg)
        if prog == "":
            continue  # unparseable: handled as escalate/UNREADABLE_COMMAND_MESSAGE
        if found := shell_refusal(seg, prog or "", confined=confined):
            return found
    return pipeline_refusal(cleaned, confined=confined, normalised=norm)
