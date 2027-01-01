"""Canonical manifest for the `creator-partnerships` skill.

Prompt body: plugin/skills/creator-partnerships/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="creator-partnerships",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        "Vet B2B creators and plan newsletter sponsorships with 30-day cooldowns. Trigger when "
        'the user says "plan creator partnerships", "vet B2B newsletters", or "find LinkedIn/'
        'YouTube creators for [topic]".'
    ),
    fallback_note=(
        "Use `WebSearch`, `firecrawl`, or `web_extract` (never `WebFetch`) to inspect public "
        "creator/newsletter media kits and recent issues. Mark unverified sponsorship rates "
        "`[verify]`."
    ),
)
