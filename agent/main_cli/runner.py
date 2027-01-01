"""The one-shot agent run loop (_run_once) and its logging/observability bindings.

Split from agent/__main__.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import logging
import os
import sys

from gtm_core import observability
from gtm_core.locks import profile_lock

from .. import permissions
from ..config import Config
from ..session import build_agent_options, stream_brain_messages

__all__ = [
    "logger",
    "flush_sentry",
    "_run_once",
]


logger = logging.getLogger("agent.__main__")

flush_sentry = observability.flush_sentry


async def _run_once(cfg: Config, profile: str, prompt: str) -> int:
    """Run a single one-shot query and stream assistant text to stdout (returns 0 or 1)."""
    if (
        os.environ.get("GTM_WORKSPACE_ID")
        or os.environ.get("WORKSPACE_ID")
        or not getattr(cfg, "persist_sessions", True)
    ):
        print(
            "[agent] refused in tenant workspace (GTM_WORKSPACE_ID or persist_sessions=False; TI-R12)",
            file=sys.stderr,
        )
        return 1
    from claude_agent_sdk import AssistantMessage, TextBlock

    from ..denial_log import make_denial_sink

    _ledger_sink = make_denial_sink(cfg, profile, "one-shot")

    def _log_deny(tool_name: str, tool_input: dict, decision: str) -> None:
        print(f"[agent] permission policy {decision}: tool={tool_name}", file=sys.stderr)
        _ledger_sink(tool_name, tool_input, decision)

    with observability.bind_log_context(profile=profile, run_type="one-shot"):
        options = build_agent_options(
            cfg,
            profile,
            can_use_tool=permissions.make_headless_can_use_tool(on_deny=_log_deny),
        )
        # W5: this invocation is the helper window. build_agent_options attaches the counter
        # through __dict__ (the SDK dataclass does not declare it), so read it back the same way.
        helpers = options.__dict__["_subagent_counter"]
        try:
            with profile_lock(cfg.content_root, profile, blocking=True):
                async for msg in stream_brain_messages(options, prompt):
                    if isinstance(msg, AssistantMessage):
                        for block in msg.content:
                            if isinstance(block, TextBlock):
                                sys.stdout.write(block.text)
                                sys.stdout.flush()
            sys.stdout.write("\n")
            if helpers.note:
                sys.stdout.write(f"{helpers.note}\n")
            return 0
        except Exception as exc:  # surface, don't swallow — cron needs a nonzero exit
            logger.error("Agent one-shot run failed", exc_info=exc)
            observability.flush_sentry(timeout=5.0)
            print(f"\n[agent] run failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
