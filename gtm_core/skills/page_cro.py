"""Canonical manifest for the `page-cro` skill.

Prompt body: plugin/skills/page-cro/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="page-cro",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Audit a live URL or Markdown draft for conversion friction and an A/B test backlog. Not for technical SEO. Trigger when the user says "audit page CRO", "review conversion on [URL]".'
    ),
    fallback_note=(
        "When `chrome` MCP is unavailable, inspect live URLs with `firecrawl` or `web_extract` "
        "(never `WebFetch`), or review unpublished Markdown drafts directly from "
        "`content/<active>/web-copy/`."
    ),
)
