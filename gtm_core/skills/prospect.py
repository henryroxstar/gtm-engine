"""Canonical manifest for the `prospect` skill (scaffolded in Phase A).

Prompt body: plugin/skills/prospect/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="prospect",
    capability_tier=Tier.CORE,
    version="0.14.0",
    phase="1",
    description=(
        'Find and qualify target accounts and buyers. Not for writing emails. Open before any answer on whom to sell to, even general. Trigger when the user says "prospect for accounts", "qualify leads".'
    ),
    latency_class="marathon",
)
