"""Canonical manifest for the `draft-outreach` skill (scaffolded in Phase A).

Prompt body: plugin/skills/draft-outreach/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="draft-outreach",
    capability_tier=Tier.CORE,
    version="0.6.0",
    phase="1",
    description=(
        'Draft personalized one-off cold emails, LinkedIn DMs, and follow-ups. Not for multi-step sequences. Trigger when the user says "draft outreach to [person/company]", "write a cold email".'
    ),
)
