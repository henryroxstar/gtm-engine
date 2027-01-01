"""Canonical manifest for the `seo-keyword-clustering` skill.

Prompt body: plugin/skills/seo-keyword-clustering/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="seo-keyword-clustering",
    capability_tier=Tier.CORE,
    version="0.2.0",
    phase="3D",
    description=(
        'Group keywords by search intent and map clusters to URLs. Open before any answer on one page or several per term, even general advice. Trigger when the user says "cluster these keywords".'
    ),
    fallback_note=(
        "When `openseo` MCP tools are unavailable, cluster queries using `WebSearch` live SERP "
        "overlap checks (never `WebFetch`) and mark Search Console impression splits `unverified`."
    ),
)
