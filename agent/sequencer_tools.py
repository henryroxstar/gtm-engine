"""The read tools the opt-out sweep (and any other Python reader) calls, for whichever sequencer a profile uses.

Saleshandy keeps calling its own server's functions, exactly as before. Instantly, Smartlead and lemlist go
through the shared adapter, which returns the same Saleshandy-shaped JSON, so the consumers (thread paging,
watermark, opt-out matching) gain no vendor branch. A vendor with no key in ``cfg`` answers with the shared
``NOT_CONFIGURED`` string — the sentinel the sweep already treats as "nothing wired", never as an error.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from agent.sequencer_cfg import active_sequencer, sequencer_key
from gtm_core.sequencer_vocab import NOT_CONFIGURED as SEQUENCER_NOT_CONFIGURED


@dataclass(frozen=True)
class ReadTools:
    provider: str
    not_configured: str
    get_inbox_threads: Any
    get_thread: Any
    get_unibox_categories: Any
    get_outcomes: Any
    get_dnc_items: Any
    list_dnc_lists: Any
    #: The adapters' one-call read of the whole Do Not Contact list. ``None`` for Saleshandy, which pages.
    dnc_values: Callable[[], Awaitable[object]] | None = None

    @property
    def inbox_key_prefix(self) -> str:
        """The history dedup key prefix. Saleshandy's literal ``saleshandy-inbox`` is kept byte for byte."""
        return f"{self.provider}-inbox"


def read_tools(cfg: Any, profile: str) -> ReadTools:
    provider = active_sequencer(cfg, profile)
    if provider == "saleshandy":
        from agent.mcp.saleshandy import server as sh

        key = sequencer_key(cfg, provider)

        def keyed(fn: Any) -> Any:
            """Run Saleshandy's own read tool with THIS config's key bound (None => not configured), so a
            tenant's reads can never use the operator's env key. On the VPS ``cfg`` carries that same env
            key, so behaviour there is unchanged."""

            async def call(*args: Any, **kwargs: Any) -> str:
                token = sh.bind_key(key)
                try:
                    return await fn(*args, **kwargs)
                finally:
                    sh.unbind_key(token)

            return call

        return ReadTools(
            provider,
            sh.NOT_CONFIGURED,
            keyed(sh.get_inbox_threads),
            keyed(sh.get_thread),
            keyed(sh.get_unibox_categories),
            keyed(sh.get_outcomes),
            keyed(sh.get_dnc_items),
            keyed(sh.list_dnc_lists),
        )
    from agent.mcp.sequencer.adapters import get_adapter_class

    cls = get_adapter_class(provider)
    key = sequencer_key(cfg, provider)

    def bound(name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> str:
            if cls is None or not key:
                return SEQUENCER_NOT_CONFIGURED
            adapter = cls(api_key=key, limiter=getattr(cfg, "sequencer_limiter", None))
            return await getattr(adapter, name)(*args, **kwargs)

        return call

    return ReadTools(
        provider,
        SEQUENCER_NOT_CONFIGURED,
        bound("get_inbox_threads"),
        bound("get_thread"),
        bound("get_unibox_categories"),
        bound("get_outcomes"),
        bound("get_dnc_items"),
        bound("list_dnc_lists"),
        dnc_values=bound("dnc_values"),
    )
