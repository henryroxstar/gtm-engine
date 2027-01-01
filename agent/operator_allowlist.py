"""agent.operator_allowlist — log-only Bash program allowlist for operator runs (PRD-094 OF-R4).

Observes ``Bash`` (and ``Monitor`` with ``command``) calls that ``classify_tool`` allowed on
operator sessions (``confine=None``). Any resolved segment program outside
:data:`OPERATOR_ALLOWED_PROGRAMS` writes a ``would_deny`` observation to ``denials.jsonl`` via
:func:`agent.denial_log.record_permission_event` when ``GTM_OPERATOR_SHELL_ALLOWLIST=log``
(the default). Enforcement is deferred until 7 days of staging census data show zero false
positives.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from .denial_log import record_permission_event
from .permissions import _segment_program
from .shell_normalise import normalise
from .shell_split import split_segments

_log = logging.getLogger(__name__)

_ALLOWLIST_MODE_ENV = "GTM_OPERATOR_SHELL_ALLOWLIST"
_VALID_MODES = frozenset({"off", "log"})
_WARNED_INVALID_MODES: set[str] = set()

#: Initial census-backed program allowlist derived from ``plugin/skills/**`` and ``packs/**``.
OPERATOR_ALLOWED_PROGRAMS: frozenset[str] = frozenset(
    {
        "uv",
        "python",
        "python3",
        "git",
        "gh",
        "grep",
        "rg",
        "egrep",
        "fgrep",
        "open",
        "find",
        "node",
        "date",
        "make",
        "cut",
        "mkdir",
        "awk",
        "diff",
        "cmp",
        "touch",
        "ls",
        "stat",
        "file",
        "echo",
        "printf",
        "wc",
        "sort",
        "uniq",
        "tr",
        "sed",
        "jq",
        "cat",
        "head",
        "tail",
        "less",
        "more",
        "sh",
        "pwd",
        "which",
        "test",
        "[",
        "true",
        "false",
        "basename",
        "dirname",
        "realpath",
        "rsync",
    }
)


def allowlist_mode() -> str:
    """Return ``'off'`` or ``'log'``; unknown values warn and fall back to ``'log'``."""
    raw = os.getenv(_ALLOWLIST_MODE_ENV, "log").strip().lower()
    if not raw:
        return "log"
    if raw in _VALID_MODES:
        return raw
    if raw not in _WARNED_INVALID_MODES:
        _WARNED_INVALID_MODES.add(raw)
        _log.warning(
            "%s=%r is not supported (valid: off, log); falling back to 'log'",
            _ALLOWLIST_MODE_ENV,
            raw,
        )
    return "log"


def unlisted_programs(command: str) -> list[str]:
    """Return resolved segment programs in ``command`` not in :data:`OPERATOR_ALLOWED_PROGRAMS`."""
    norm = normalise(command)
    if norm is None:
        return []
    out: list[str] = []
    for raw_seg in split_segments(norm):
        seg = raw_seg.strip()
        if not seg:
            continue
        prog = _segment_program(seg)
        if prog and prog not in OPERATOR_ALLOWED_PROGRAMS:
            out.append(prog)
    return out


def observe_operator_shell(cfg: Any, profile: str, tool_name: str, tool_input: Any) -> None:
    """Log a ``would_deny`` row for unlisted operator shell programs when mode is ``'log'``."""
    if tool_name != "Bash" and not (
        tool_name == "Monitor" and isinstance(tool_input, dict) and "command" in tool_input
    ):
        return
    if allowlist_mode() != "log":
        return
    if not isinstance(tool_input, dict):
        return
    cmd = str(tool_input.get("command") or "")
    if not cmd.strip():
        return
    if not unlisted_programs(cmd):
        return
    try:
        record_permission_event(
            cfg,
            profile,
            tool_name=tool_name,
            tool_input=tool_input,
            decision="would_deny",
            outcome="would_deny",
            source="operator-log-only",
        )
    except Exception:  # noqa: BLE001 — observation must never break an allowed call
        _log.debug("operator_allowlist: failed to record would_deny event", exc_info=True)
