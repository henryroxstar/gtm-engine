"""Canonical manifest for the `deal-slip-scenario` skill.

Prompt body: plugin/skills/deal-slip-scenario/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="deal-slip-scenario",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Model quota impact if a deal slips, shrinks, or is lost, with gap-to-goal and mitigations. Trigger when the user says "what if [deal/company] slips", "deal risk scenario".'
    ),
)
