"""Canonical manifest for the `seo-competitor-analysis` skill.

Prompt body: plugin/skills/seo-competitor-analysis/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="seo-competitor-analysis",
    capability_tier=Tier.CORE,
    version="0.2.0",
    phase="3D",
    description=(
        'Analyze a competitor\'s organic footprint, keyword gaps, and content clusters with dated evidence. Trigger when the user says "analyze competitor SEO for [domain]", "competitor keyword gap".'
    ),
    fallback_note=(
        "When `openseo` MCP tools are unavailable, inspect the competitor's public sitemap, "
        "docs, and comparison pages via `WebSearch` plus `firecrawl` or `web_extract` (never "
        "`WebFetch`), and mark volume or backlink estimates `unverified`."
    ),
)
