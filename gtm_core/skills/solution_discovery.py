"""Canonical manifest for the `solution-discovery` skill (scaffolded in Phase A).

Prompt body: plugin/skills/solution-discovery/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="solution-discovery",
    capability_tier=Tier.CORE,
    version="0.1.3",
    phase="5",
    requires_capability=("technical-discovery",),
    description=(
        'Profile an account\'s engineering stack and requirements into a discovery brief and question bank. Trigger when the user says "solution discovery for [company]", "profile [company]\'s stack".'
    ),
)
