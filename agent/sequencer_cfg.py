"""The active sequencer for a profile, and the workspace key for it — one place the backend asks.

``email_tool`` in ``PROFILE.md`` is the single selector (PRD S12.6). A profile that names none of the
engine's sequencers (or whose file cannot be read) is a Saleshandy profile, exactly as before.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from gtm_core.sequencer_vocab import PROVIDERS, phrase


def active_sequencer(cfg: Any, profile: str | None) -> str:
    """The profile's sequencer slug; ``saleshandy`` when it names none we drive or cannot be read."""
    if not profile:
        return "saleshandy"
    try:
        from gtm_core.capability_preflight import read_email_tool

        tool = read_email_tool(profile, getattr(cfg, "profiles_root", None))
    except (FileNotFoundError, ValueError, OSError):
        return "saleshandy"
    return tool if tool in PROVIDERS else "saleshandy"


def sequencer_key(cfg: Any, provider: str) -> str | None:
    """The workspace's BYOK key for ``provider`` (never another vendor's, never a platform key)."""
    return getattr(cfg, f"{provider}_api_key", None)


def not_configured_copy(provider: str, *, done: str) -> str:
    """``no <Vendor> API key configured for this workspace — <done>``; Saleshandy's wording is today's."""
    return f"no {phrase(provider, 'noun')} API key configured for this workspace — {done}"


def connect_next_step(provider: str) -> str:
    return f"Connect your {phrase(provider, 'noun')} account in Settings → Integrations"


def sequencer_for(cfg: Any, profile: str) -> str | None:
    """The vendor the shared sequencer server should speak to, or ``None`` (not spawned).

    Reads the profile's ``email_tool``; a vendor outside Instantly/Smartlead/lemlist, one this deployment
    does not admit for staging, or one with no key in ``cfg`` yields ``None`` — fail closed, and the skill
    falls back to its manual path."""
    from gtm_core.capability_preflight import read_email_tool
    from gtm_core.sequencer_admission import sequencer_admitted

    try:
        provider = read_email_tool(profile, cfg.profiles_root)
    except (FileNotFoundError, ValueError, OSError):
        return None
    if provider not in ("instantly", "smartlead", "lemlist"):
        return None
    if not getattr(cfg, f"{provider}_api_key", None):
        return None
    return provider if sequencer_admitted(provider, "stage") else None


def sequencer_servers(cfg: Any, profile: str) -> dict[str, dict]:
    """``{"sequencer": spec}`` when the shared sequencer server should run, else ``{}``."""
    provider = sequencer_for(cfg, profile)
    if not provider:
        return {}
    return {
        "sequencer": {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.sequencer", "--transport", "stdio"],
            "env": {
                "GTM_SEQUENCER_PROVIDER": provider,
                "GTM_SEQUENCER_API_KEY": getattr(cfg, f"{provider}_api_key"),
                "GTM_SEQUENCER_PROVIDERS_ENABLED": os.environ.get(
                    "GTM_SEQUENCER_PROVIDERS_ENABLED", "saleshandy"
                ),
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
            },
        }
    }
