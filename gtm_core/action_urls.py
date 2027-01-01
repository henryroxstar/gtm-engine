"""Validation and configuration check for the public URLs a staging or production stack hands out.

Each of these ends up in front of a person or an MCP client: a setup, billing or pricing link, the
app address that approval and review links are built on, the MCP address a client is told to
connect to, and the MCP docs link. Most readers keep a placeholder default (``example.com``) so a
laptop works with nothing set; on a hosted stack that placeholder would be handed to real users, so
the api and mcp refuse to boot instead.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

REQUIRED_ACTION_URL_ENVS = (
    "SETUP_URL",
    "BILLING_URL",
    "PRICING_URL",
    "FRONTEND_BASE_URL",  # approval, review and settings links are built on it
    "GTM_GATEWAY_URL",  # the MCP address setup and team bundles give a client
    "MCP_PUBLIC_BASE_URL",  # the origin's OAuth protected-resource address
    "MCP_WEBSITE_URL",  # the MCP docs link
)

#: The documentation domain the code defaults fall back to; never a real address.
_PLACEHOLDER_DOMAIN = "example.com"


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def verify_action_urls_configured(env: Mapping[str, str] | None = None) -> None:
    """Fail closed when ENVIRONMENT is staging or production and a public URL is unset or a placeholder."""
    env_map = os.environ if env is None else env
    raw_env = (env_map.get("ENVIRONMENT") or env_map.get("ENV") or "").strip().lower()
    if raw_env in {"staging", "production"}:
        for var in REQUIRED_ACTION_URL_ENVS:
            val = (env_map.get(var) or "").strip()
            host = _host(val)
            if (
                not val
                or not val.lower().startswith("https://")
                or any(c.isspace() for c in val)
                or not host
                or host == _PLACEHOLDER_DOMAIN
                or host.endswith("." + _PLACEHOLDER_DOMAIN)
            ):
                raise RuntimeError(
                    f"{var} must be configured with a valid https:// URL in {raw_env} (set it in Doppler)"
                )
