"""Canonical manifest for the `profile-deepen` skill (PRD-111 PD-R6).

Prompt body: plugin/skills/profile-deepen/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="profile-deepen",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="5",
    description=(
        'Deepen a profile with outside-in ICP, regulator, rival, and intent research staged for approval. Not for setup. Trigger when the user says "deepen my profile", "deepen wave 1".'
    ),
    local_visibility="auto",
    recommended_role="brain_plan",
    latency_class="marathon",
)
