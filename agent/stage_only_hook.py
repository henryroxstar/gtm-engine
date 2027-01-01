"""The stage-only rule as a ``PreToolUse`` hook (issue #412).

``can_use_tool`` runs only for a call the permission rules would otherwise *ask* about, so an allow rule in
the project's ``.claude/settings.json`` (``Write``, ``Bash(uv run python -m:*)``) lets a call through without
the callback ever seeing it. A ``PreToolUse`` hook runs before those rules, so the same decision made here
holds on every path that loads the project settings, and for a helper's calls as well as the run's own.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from claude_agent_sdk import HookCallback

from . import permissions

logger = logging.getLogger(__name__)


def make_stage_only_hook(
    pack: str,
    product: str | None,
    profile: str | None,
    on_deny: Callable[[str, dict, str], None] | None = None,
):
    """A hook that denies what :func:`agent.permissions.stage_only_refusal` refuses for ``pack``.

    A sink that raises never turns a denial into an allow.
    """

    async def _hook(input_data: Any, tool_use_id: str | None, context: Any) -> dict:
        data = input_data if isinstance(input_data, dict) else {}
        name = str(data.get("tool_name") or "")
        tool_input = data.get("tool_input")
        tool_input = tool_input if isinstance(tool_input, dict) else {}
        if not permissions.stage_only_refusal(pack, name, tool_input, product, profile):
            return {}
        if on_deny is not None:
            try:
                on_deny(name, tool_input, "deny")
            except Exception as exc:  # noqa: BLE001 — observability must not change the decision
                from gtm_core.observability import audit_write_failed

                audit_write_failed(exc, "stage_only_hook.make_stage_only_hook")
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": permissions.STAGE_ONLY_MESSAGE,
            }
        }

    return _hook


def stage_only_matchers(cfg, profile: str, stage_only: tuple[str, str | None, str | None] | None):
    """The ``PreToolUse`` entries for a stage-only run (every tool, ledgered to ``denials.jsonl``); none
    for any other run."""
    if stage_only is None:
        return []
    from claude_agent_sdk import HookMatcher

    from .denial_log import make_denial_sink

    pack, product, run_profile = stage_only
    sink = make_denial_sink(cfg, profile, "stage-only")
    # The factory's hook is duck-typed on purpose (dict or object inputs across SDK versions).
    return [
        HookMatcher(
            matcher=None,
            hooks=[cast("HookCallback", make_stage_only_hook(pack, product, run_profile, sink))],
        )
    ]


def make_hosted_promote_hook(on_deny: Callable[[str, dict, str], None] | None = None):
    """A hook that denies a judgment promote in a hosted workspace run (A1-R21).

    Installed only on a run confined to a workspace, so it needs no confinement of its own. The
    callback makes the same decision (:func:`agent.permissions.hosted_promote_message`); this copy
    exists because an allow rule in the project settings skips the callback. A sink that raises
    never turns a denial into an allow.
    """

    async def _hook(input_data: Any, tool_use_id: str | None, context: Any) -> dict:
        data = input_data if isinstance(input_data, dict) else {}
        name = str(data.get("tool_name") or "")
        tool_input = data.get("tool_input")
        tool_input = tool_input if isinstance(tool_input, dict) else {}
        if name == "WebFetch" or (
            "firecrawl" in name.lower() and name.rsplit("__", 1)[-1] != "firecrawl_scrape"
        ):
            message = permissions.capture_gate_message("tool-not-allowed")
        else:
            command = tool_input.get("command")
            message = (
                permissions.hosted_promote_message(str(command)) if command is not None else None
            )
        if message is None:
            return {}
        if on_deny is not None:
            try:
                on_deny(name, tool_input, "deny")
            except Exception as exc:  # noqa: BLE001 — observability must not change the decision
                from gtm_core.observability import audit_write_failed

                audit_write_failed(exc, "stage_only_hook.make_hosted_promote_hook")
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": message,
            }
        }

    return _hook


def hosted_promote_matchers(cfg, profile: str, hosted: bool):
    """The ``PreToolUse`` entry for a run confined to a workspace; none for any other run."""
    if not hosted:
        return []
    from claude_agent_sdk import HookMatcher

    from .denial_log import make_denial_sink

    sink = make_denial_sink(cfg, profile, "hosted-stage-only")
    return [HookMatcher(matcher=None, hooks=[cast("HookCallback", make_hosted_promote_hook(sink))])]
