"""Turn transport selection for agent sessions (PRD R3.1).

Coexists cleanly with GTM_FAKE_BRAIN=1 and replay cassettes while keeping
agent/session.py strictly under the 962-line complexity ceiling.
"""

from __future__ import annotations

import os
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any


def is_fake_brain() -> bool:
    """Return True if GTM_FAKE_BRAIN is active."""
    from gtm_core.deploy_env import flag_truthy

    return flag_truthy(os.environ.get("GTM_FAKE_BRAIN"))


async def stream_turn_transport(
    options: Any,
    prompt: str,
    *,
    require_mcp: tuple[str, ...] = (),
    on_mcp_ready: Callable[[int], None] | None = None,
) -> AsyncGenerator[object, None]:
    """Stream messages from the selected brain transport: fake_brain or ClaudeSDKClient."""
    if is_fake_brain():
        from .fake_brain import stream_fake_brain_messages

        if on_mcp_ready is not None:
            on_mcp_ready(0)
        async for msg in stream_fake_brain_messages(options, prompt, require_mcp=require_mcp):
            yield msg
        return

    from claude_agent_sdk import ClaudeSDKClient

    from .session import _await_mcp_servers

    t_start = time.monotonic()
    async with ClaudeSDKClient(options=options) as client:
        if require_mcp:
            await _await_mcp_servers(client, require_mcp)
        mcp_startup_ms = max(0, int(round((time.monotonic() - t_start) * 1000.0)))
        if on_mcp_ready is not None:
            on_mcp_ready(mcp_startup_ms)
        await client.query(prompt)
        async for msg in client.receive_response():
            yield msg
