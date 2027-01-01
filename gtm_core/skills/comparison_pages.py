"""Canonical manifest for the `comparison-pages` skill.

Prompt body: plugin/skills/comparison-pages/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="comparison-pages",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Build honest Brand vs Competitor or Alternatives pages from dated public sources. Trigger when the user says "build a comparison page for [competitor]", "write [X] alternatives page".'
    ),
    fallback_note=(
        "When the competitor is absent from the active profile, use `WebSearch` plus `firecrawl` "
        "or `web_extract` (never `WebFetch`) to gather dated public facts; if both yield zero "
        "verified sources, emit a `[verify]` skeleton with research questions."
    ),
)
