"""Canonical manifest for the `seo-keyword-research` skill.

Prompt body: plugin/skills/seo-keyword-research/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="seo-keyword-research",
    capability_tier=Tier.CORE,
    version="0.2.0",
    phase="3D",
    description=(
        'Discover high-intent SEO keywords, classify SERP formats, and prioritize BOFU targets. Trigger when the user says "find keywords for [topic]", "keyword research for [domain]".'
    ),
    fallback_note=(
        "When `openseo` MCP tools are unavailable, derive candidate queries from `WebSearch` "
        "SERP inspection and `firecrawl`/`web_extract` competitor heading sweeps (never `WebFetch`), "
        "and mark search volume and difficulty `unverified`."
    ),
)
