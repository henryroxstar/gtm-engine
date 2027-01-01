"""The denial ladder: per-call and global strike state, and the message it escalates to."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agent.protected_state import (
    MENTIONS_PROTECTED_MESSAGE,
    protected_brain_message,
    protected_write_kind,
    segment_touches_protected_state,
)

from ..path_confinement import denial_record
from ..shell_normalise import normalise
from ..shell_programs import unresolved_program_anywhere
from ..shell_runners import (
    python_args,
    string_runner,
    unresolved_module_anywhere,
    unresolved_python_module,
)
from ..shell_split import split_segments as _split_segments
from .destructive import (
    DESTRUCTIVE_MESSAGE,
    UNREADABLE_COMMAND_MESSAGE,
    _shell_command,
    destructive_refusal,
    unreadable_command,
)
from .mcp import Decision
from .messages import (
    GLOBAL_STRIKE_LIMIT,
    STRIKE_LIMIT,
    _attempt_key,
    _hosted,
    capture_gate_message,
    deny_message,
    global_hard_stop_message,
    hard_stop_message,
    hosted_fallback_message,
    hosted_global_hard_stop_message,
    hosted_hard_stop_message,
    hosted_shell_message,
)
from .promote import hosted_promote_refusal
from .refusal import Refusal, command_refusal, shell_refusal
from .shell import (
    _DANGEROUS_PROGRAMS,
    _is_arbitrary_python_args,
    _is_python_program,
    _segment_program,
    _segment_tokens,
)
from .stage_only import (
    STAGE_ONLY_MESSAGE,
    stage_only_refusal,
)

if TYPE_CHECKING:
    from gtm_core.capture_manifest import CaptureGate

    from ..path_confinement import Confinement

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "DenialLadder",
    "_mentions_protected_only",
    "_protected_state_message",
    "deny_with_ladder",
]


@dataclass
class DenialLadder:
    """The strike state of one session: per-call attempts and the session total (PRD-086 HS-R5). One
    ladder is shared by a confined session's callback and its ``PreToolUse`` hook."""

    attempts: dict[tuple[str, str], int] = field(default_factory=dict)
    total: int = 0


def _mentions_protected_only(command: str) -> bool:
    """True when ``command`` triggers non-read-only protected-state mention without another floor hit."""
    norm = normalise(command)
    if norm is None or unresolved_program_anywhere(norm) or unresolved_module_anywhere(norm):
        return False
    mentioned = False
    for raw_seg in _split_segments(norm):
        seg = raw_seg.strip()
        if not seg:
            continue
        prog = _segment_program(seg)
        if not prog:
            continue
        toks = _segment_tokens(seg)
        # PRD-112 R0: delegate secret/egress/env checks to unified shell_refusal instead of
        # re-deriving a duplicate copy of the predicates here.
        if (
            shell_refusal(seg, prog) is not None
            or prog in _DANGEROUS_PROGRAMS
            or string_runner(prog, toks, seg)
            or unresolved_python_module(seg)
            or (
                _is_python_program(prog)
                and _is_arbitrary_python_args(python_args(toks) or toks[1:])
            )
        ):
            return False
        if segment_touches_protected_state(seg, prog, toks):
            mentioned = True
    return mentioned


def _protected_state_message(
    tool_name: str, tool_input: Any, *, confined: bool = False
) -> str | None:
    """Return per-kind protected-write copy, mentions copy, or PRD-112 refusal text (PRD-089 OP-R1, PRD-112 R0)."""
    if (kind := protected_write_kind(tool_name, tool_input)) is not None:
        return protected_brain_message(kind)
    cmd = _shell_command(tool_input)
    if cmd is not None and tool_name in ("Bash", "Monitor") and _mentions_protected_only(cmd):
        return MENTIONS_PROTECTED_MESSAGE
    if (ref := command_refusal(tool_name, tool_input, confined=confined)) is not None:
        return ref.message
    return None


def _denial_payload(
    gate_reason: str | None,
    confined: dict[str, object] | None,
    shell_ref: Refusal | None,
    tool_input: dict[str, object] | None,
) -> dict[str, object]:
    """Build the typed ``on_deny`` payload so ledger reason fields come only from policy objects."""
    from agent.denial_log import GateDenial, ShellDenial  # typed reason wrappers (§R5 / PRD-112 R0)

    if gate_reason:
        return GateDenial(reason=gate_reason)
    if confined:
        return confined
    if shell_ref is not None:
        return ShellDenial(
            tool_input or {},
            reason=shell_ref.code.value,
            reason_message=shell_ref.message,
        )
    return tool_input or {}


def deny_with_ladder(  # noqa: PLR0911, PLR0913 — one message per class; the classify inputs
    ladder: DenialLadder,
    on_deny: Callable[[str, dict[str, object], Decision], None] | None,
    tool_name: str,
    tool_input: dict[str, object] | None,
    decision: Decision,
    *,
    allowed_skills: frozenset[str] | None = None,
    capture_gate: CaptureGate | None = None,
    confine: Confinement | None = None,
    pack: str | None = None,
    product: str | None = None,
    profile: str | None = None,
) -> str:
    """Advance the shared counters, write the ``denied`` row once, and pick the message: global cap,
    then per-call cap, then the class message. The callback and the hook both call this."""
    gate_reason = capture_gate.last_reason if capture_gate is not None else None
    confined = denial_record(tool_name, tool_input, confine, allowed_skills)
    shell_ref = (
        None
        if _hosted(confine)
        else command_refusal(tool_name, tool_input, confined=confine is not None)
    )
    key = _attempt_key(tool_name, tool_input)
    count = ladder.attempts[key] = ladder.attempts.get(key, 0) + 1
    ladder.total += 1
    if on_deny is not None:
        try:
            on_deny(
                tool_name,
                _denial_payload(gate_reason, confined, shell_ref, tool_input),
                decision,
            )
        except Exception as exc:  # noqa: BLE001 — the row is best effort; report loudly via Sentry, decision unchanged (PRD-113 M-R6)
            from gtm_core.observability import audit_write_failed

            audit_write_failed(exc, "permissions.ladder.deny_with_ladder")
    # Global cap first: a rephrasing loop (many distinct blocked commands) is bounded here,
    # since the per-key counter alone resets on every new wording.
    if ladder.total >= GLOBAL_STRIKE_LIMIT:
        if _hosted(confine):
            return hosted_global_hard_stop_message(ladder.total)
        return global_hard_stop_message(
            ladder.total, reason=shell_ref.message if shell_ref is not None else None
        )
    if count >= STRIKE_LIMIT:
        return (
            hosted_hard_stop_message(count)
            if _hosted(confine)
            else hard_stop_message(
                tool_name, count, reason=shell_ref.message if shell_ref is not None else None
            )
        )
    if gate_reason:
        return capture_gate_message(gate_reason)
    if unreadable_command(tool_name, tool_input):
        return UNREADABLE_COMMAND_MESSAGE
    if destructive_refusal(tool_name, tool_input):
        return DESTRUCTIVE_MESSAGE
    if stage_only_refusal(pack, tool_name, tool_input, product, profile):
        return STAGE_ONLY_MESSAGE
    if (hosted := hosted_promote_refusal(confine, tool_name, tool_input)) is not None:
        return hosted
    if (shell := hosted_shell_message(confine, tool_name, tool_input)) is not None:
        return shell
    if _hosted(confine):
        return hosted_fallback_message(confine, tool_name, tool_input)
    if shell_ref is not None:
        return shell_ref.message
    if (
        protected := _protected_state_message(tool_name, tool_input, confined=confine is not None)
    ) is not None:
        return protected
    return deny_message(tool_name, decision)
