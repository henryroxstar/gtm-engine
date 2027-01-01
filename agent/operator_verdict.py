"""agent.operator_verdict — in-process ``PreToolUse`` classifier hook for operator runs (PRD-089 OP-R1).

Mirrors :meth:`agent.hosted_verdict.HostedVerdict.hook` in shape (``polices`` scope, never answers
``allow``, fails closed on errors) with one intentional difference: instead of maintaining its own
strike ladder and denial sink, it delegates refusals through the session's own ``can_use_tool``
callback so the cockpit's approve-and-resume counter, Telegram global loop notice, runtime canary
attempt list, and run-path denial labels remain unchanged.
"""

from __future__ import annotations

from typing import Any

from . import permissions
from .hosted_verdict import polices
from .permissions import classify_tool

_ORIG_CLASSIFY_TOOL = classify_tool


def _callback_policy(can_use_tool: Any) -> tuple[dict, bool]:
    """Read ``classify_kw`` / ``asks_on_escalate`` or validated ``base_policy``; refuse unmarked."""
    classify_kw = getattr(can_use_tool, "classify_kw", None)
    if isinstance(classify_kw, dict):
        return dict(classify_kw), bool(getattr(can_use_tool, "asks_on_escalate", False))
    if getattr(can_use_tool, "base_policy", False) is True:
        return {"confine": getattr(can_use_tool, "confine", None)}, False
    raise ValueError(
        "an operator build's can_use_tool must come from a permissions factory carrying "
        "classify_kw or be explicitly marked base_policy=True"
    )


def _deny_output(message: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": message,
        }
    }


def operator_verdict_matchers(
    cfg: Any, profile: str, can_use_tool: Any, hosted_verdict: Any
) -> list:
    """Build the ``PreToolUse`` :class:`HookMatcher` list for an operator session, or ``[]``."""
    if not getattr(cfg, "persist_sessions", True) or hosted_verdict is not None:
        return []
    classify_kw, asks_on_escalate = _callback_policy(can_use_tool)
    from claude_agent_sdk import HookMatcher

    from .denial_log import make_denial_sink
    from .operator_allowlist import observe_operator_shell

    drift_sink = make_denial_sink(cfg, profile, "operator-verdict-drift")

    async def _operator_verdict_hook(
        input_data: Any, _tool_use_id: str | None, context: Any
    ) -> Any:
        data = input_data if isinstance(input_data, dict) else {}
        name = str(data.get("tool_name") or "")
        raw_input = data.get("tool_input")
        tool_input = raw_input if isinstance(raw_input, dict) else {}
        if not (
            polices(name, tool_input)
            or (
                name == "NotebookRead"
                and (polices("Read", tool_input) or polices("Grep", tool_input))
            )
        ):
            return {}
        try:
            judge = (
                permissions.classify_tool if classify_tool is _ORIG_CLASSIFY_TOOL else classify_tool
            )
            decision = judge(name, tool_input, **classify_kw)
            if decision == "allow":
                observe_operator_shell(cfg, profile, name, tool_input)
                return {}
            if decision == "escalate" and asks_on_escalate:
                return {}
            verdict = await can_use_tool(name, tool_input, context)
            if getattr(verdict, "behavior", None) == "deny":
                message = getattr(verdict, "message", "") or permissions.deny_message(
                    name, decision
                )
                return _deny_output(str(message))
            message = permissions.denied_after_error_message(drift_sink, name, tool_input)
        except Exception:  # noqa: BLE001 — fail closed on judging/callback error
            message = permissions.denied_after_error_message(drift_sink, name, tool_input)
        return _deny_output(message)

    return [HookMatcher(matcher=None, hooks=[_operator_verdict_hook])]
