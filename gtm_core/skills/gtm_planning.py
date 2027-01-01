"""Canonical manifest for the `gtm-planning` skill (scaffolded in Phase A).

Prompt body: plugin/skills/gtm-planning/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="gtm-planning",
    capability_tier=Tier.CORE,
    version="0.5.0",
    phase="4",
    description=(
        'Build or refresh a quarterly GTM plan or annual territory, capacity, and quota plan. Not for campaigns. Trigger when the user says "plan my quarter", "annual territory plan".'
    ),
)
