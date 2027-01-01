"""One-shot brain turns: MCP readiness wait and the stream_brain_messages transport wrapper."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable

#: How long a stage waits for the MCP servers it cannot run without to finish starting. The CLI gives
#: each server its own startup timeout; this only has to outlast that on a loaded host.
MCP_READY_TIMEOUT_S = 90.0


class RequiredMcpServersUnavailable(RuntimeError):
    """A server the stage cannot run without did not connect. Raised before the first turn, so nothing
    was spent. ``servers`` maps each such server to the status the CLI last reported for it.

    The class name carries none of the tokens ``gtm_core.models.is_retryable_error`` treats as
    transient, so the model fallback chain re-raises it at once instead of retrying on another model."""

    def __init__(self, servers: dict[str, str]):
        self.servers = servers
        detail = ", ".join(f"{name} ({status})" for name, status in sorted(servers.items()))
        super().__init__(f"required MCP server(s) did not start: {detail}")


async def _await_mcp_servers(client, required, timeout_s: float = MCP_READY_TIMEOUT_S) -> None:
    """Hold the first turn until every ``required`` server has left ``pending``; raise unless connected.

    The CLI does not wait for its MCP servers before the first model turn: on a CPU-starved host the turn
    starts with them still ``pending`` and their tools missing, and the model reports the tool absent
    (client issue #337, run 82e84540). Reproduced in the backend image at 0.25 CPU: the turn began at
    ~33 s with every server pending; waiting here put all four RocketReach tools in that first turn."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        status = await client.get_mcp_status()
        seen = {s.get("name"): s.get("status") for s in (status or {}).get("mcpServers", [])}
        states = {name: seen.get(name, "absent") for name in required}
        if not any(state == "pending" for state in states.values()) or loop.time() >= deadline:
            break
        await asyncio.sleep(0.5)
    if missing := {name: state for name, state in states.items() if state != "connected"}:
        raise RequiredMcpServersUnavailable(missing)


async def stream_brain_messages(
    options,
    prompt: str,
    *,
    require_mcp: tuple[str, ...] = (),
    on_mcp_ready: Callable[[int], None] | None = None,
) -> AsyncGenerator[object, None]:
    """Drive one one-shot brain turn over the active turn transport and yield each message.

    Uses persistent client to keep SDK<->CLI control stream open for permission round-trips.
    Cleans up any ephemeral tenant launch plan on exit. ``require_mcp`` names servers the turn cannot
    run without: the prompt is not sent until they connect, and
    :class:`RequiredMcpServersUnavailable` is raised (before any spend) if one does not.
    """
    from ..turn_transport import stream_turn_transport

    try:
        inner = (
            stream_turn_transport(
                options, prompt, require_mcp=require_mcp, on_mcp_ready=on_mcp_ready
            )
            if on_mcp_ready is not None
            else stream_turn_transport(options, prompt, require_mcp=require_mcp)
        )
        async for msg in inner:
            yield msg
    finally:
        if plan := getattr(options, "_tenant_plan", None):
            plan.discard()
        if lease := getattr(options, "_relay_lease", None):
            lease.revoke()
