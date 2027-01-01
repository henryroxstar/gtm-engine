"""Canonical manifest for the `seo-audit` skill.

Prompt body: plugin/skills/seo-audit/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="seo-audit",
    capability_tier=Tier.CORE,
    version="0.2.0",
    phase="3D",
    description=(
        'Audit technical SEO, indexation, page health. Not for AI search/AEO. Open before any answer on Google indexing, rankings or site faults, even general. Trigger when the user says "audit SEO for [URL]".'
    ),
    fallback_note=(
        "When `openseo` MCP tools are unavailable, inspect public pages and sitemaps using "
        "`WebSearch` plus `firecrawl` or `web_extract` (never `WebFetch`), and use `chrome` MCP "
        "for rendered DOM schema checks. Mark any unmeasured traffic or backlink metric `unverified`."
    ),
    latency_class="marathon",
    recommended_role="brain_radar",
)
