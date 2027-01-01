"""Structured permission-event ledger sinks (assessment P0-1).

Every run path already had an ``on_deny`` hook on its permission callback, but the sinks
only printed to stderr — a denial was grep-able in journald and nowhere else. These
helpers turn each denied/escalated tool call (and each operator approve/deny on the
cockpit ask path) into one secret-free record in ``content/<profile>/denials.jsonl`` via
:class:`gtm_core.ledgers.Ledgers` (hash-chained like the other ledgers). The ledger is the
feedback loop that interactive Claude Code gets for free by putting a human in front of
every borderline call.

Best-effort by construction: a ledger failure must never change a permission decision or
break a run, so every write path swallows exceptions (logged at debug).

Record shape (``ts`` + ``prev_sha256`` stamped by the ledger appender)::

    {"tool": "Bash", "decision": "deny", "outcome": "denied",
     "detail": "npm run export …", "source": "pipeline"}

``detail`` is deliberately narrow: the Bash command head, the Read/Grep target path, or
the Skill name — never a full MCP payload (MCP args can carry prospect PII; the
``mcp__<server>__<leaf>`` tool name already identifies the call). Truncated to 300 chars,
matching the cockpit's blocked-tool notice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from gtm_core.observability import audit_write_failed

logger = logging.getLogger(__name__)


class GateDenial(dict):
    """The ``tool_input`` a capture-gate denial hands the sink: ``{"reason": <code>}``.

    A reason is read only from this type, never from a key of an ordinary dict: the brain builds
    an MCP call's arguments, so a ``reason`` key in one of those is the brain writing to the ledger.
    """


class ConfineDenial(dict):
    """The ``tool_input`` a path-confinement denial hands the sink: reason, the path, the workspace.

    Like :class:`GateDenial`, read only from this type — an ordinary dict's keys are the brain's own
    words and must not reach the ledger as if the policy had written them."""


class SubagentCapDenial(dict):
    """The ``tool_input`` a helper-limit denial hands the sink: ``{"reason": "subagent_cap", "limit": N}``.

    Typed for the same reason as :class:`ConfineDenial`: only the limit's own hook builds one."""


class ShellDenial(dict):
    """The ``tool_input`` a PRD-112 shell refusal hands the sink and cockpit notifier (PRD-112 R0).

    Holds the original ``tool_input`` keys for :func:`denial_detail` (the Bash command head),
    plus typed ``reason`` (closed :class:`agent.permissions.refusal.ShellRefusal` code) and
    ``reason_message`` attributes. Typed so an ordinary brain-supplied dict carrying a ``reason``
    key can never forge a ledger reason field.
    """

    def __init__(
        self,
        data: dict[str, object] | None = None,
        *,
        reason: str = "",
        reason_message: str = "",
    ) -> None:
        super().__init__(data or {})
        self.reason = reason
        self.reason_message = reason_message


_MAX_DETAIL = 300

#: Outcomes a permission event can record. "denied" = the policy denied it outright;
#: "approved"/"declined"/"timeout" = the cockpit ask path consulted the operator.
OUTCOMES = ("denied", "approved", "declined", "timeout")


def _gate_reasons() -> tuple[str, ...]:
    from gtm_core.capture_manifest import REASONS

    return REASONS


def denial_detail(tool_name: str, tool_input: dict | None) -> str:
    """A short, secret-free description of what was attempted (for ledgers + notices)."""
    if not isinstance(tool_input, dict):
        return ""
    if isinstance(tool_input, ConfineDenial):
        raw = (
            f"{tool_input.get('reason')} (workspace {tool_input.get('workspace_id')}): "
            f"{tool_input.get('path')}"
        )
    elif isinstance(tool_input, SubagentCapDenial):
        raw = f"{tool_input.get('reason')} (limit {tool_input.get('limit')})"
    elif tool_name == "Bash" or (tool_name == "Monitor" and "command" in tool_input):
        raw = str(tool_input.get("command", ""))
    elif tool_name == "Skill":
        raw = str(tool_input.get("skill") or tool_input.get("name") or "")
    elif tool_name.startswith("mcp__"):
        # The tool name already carries server+leaf; args may hold payload/PII. A capture-gate
        # denial passes only its reason code, read from a GateDenial and checked against the
        # closed set, so nothing the brain wrote can reach the ledger through here.
        reason = tool_input.get("reason") if isinstance(tool_input, GateDenial) else None
        raw = f"capture-gate: {reason}" if reason in _gate_reasons() else ""
    else:
        raw = str(
            tool_input.get("file_path") or tool_input.get("path") or tool_input.get("pattern") or ""
        )
    raw = raw.strip()
    if len(raw) > _MAX_DETAIL:
        return raw[:_MAX_DETAIL] + "…"
    return raw


def _shell_refusal_codes() -> frozenset[str]:
    from agent.permissions.refusal import ShellRefusal

    return frozenset(c.value for c in ShellRefusal)


def record_permission_event(
    cfg,
    profile: str,
    *,
    tool_name: str,
    tool_input: dict | None,
    decision: str,
    outcome: str,
    source: str,
) -> None:
    """Append one permission event to the profile's ``denials.jsonl``; never raises."""
    from gtm_core.errors import GtmError
    from gtm_core.runtime_state import RuntimeStateUnavailable

    try:
        from gtm_core.ledgers import Ledgers

        row: dict[str, str] = {
            "tool": tool_name,
            "decision": decision,
            "outcome": outcome,
            "detail": denial_detail(tool_name, tool_input),
            "source": source,
        }
        # PRD-112 R0: stamp typed shell refusal reason code only from a ShellDenial wrapper.
        if isinstance(tool_input, ShellDenial) and tool_input.reason in _shell_refusal_codes():
            row["reason"] = tool_input.reason
        Ledgers(cfg, profile).append_denial(row)
    except (OSError, ValueError, RuntimeError, RuntimeStateUnavailable, GtmError) as exc:
        audit_write_failed(exc, f"denial_log.record_permission_event({profile})")


def make_denial_sink(cfg, profile: str, source: str) -> Callable[[str, dict, str], None]:
    """Build an ``on_deny`` sink for the permission callbacks → ``denials.jsonl``.

    ``source`` labels the run path ("cockpit", "pipeline", "one-shot", "backend",
    "headless-default") so a weekly review can tell a cron denial from a chat one.
    """

    def _sink(tool_name: str, tool_input: dict, decision: str) -> None:
        record_permission_event(
            cfg,
            profile,
            tool_name=tool_name,
            tool_input=tool_input,
            decision=decision,
            outcome="denied",
            source=source,
        )

    return _sink
