"""One module per vendor. ``get_adapter`` maps a provider slug to its class; a slug with no module (or
whose module is not shipped yet) yields ``None`` and the server refuses every tool."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent.mcp.sequencer.adapter import SequencerAdapter

_MODULES = {
    "instantly": ("agent.mcp.sequencer.adapters.instantly", "InstantlyAdapter"),
    "smartlead": ("agent.mcp.sequencer.adapters.smartlead", "SmartleadAdapter"),
    "lemlist": ("agent.mcp.sequencer.adapters.lemlist", "LemlistAdapter"),
}


def get_adapter_class(provider: str) -> type[SequencerAdapter] | None:
    target = _MODULES.get((provider or "").strip().casefold())
    if target is None:
        return None
    try:
        return getattr(importlib.import_module(target[0]), target[1])
    except (ImportError, AttributeError):
        return None
