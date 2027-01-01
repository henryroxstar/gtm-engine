"""Canonical manifest for the `product-launch` skill.

Prompt body: plugin/skills/product-launch/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="product-launch",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        "Plan a tiered B2B product launch (rollout, handoffs, QA). Trigger when the user says "
        '"plan a product launch", "launch checklist for [feature]", or "release rollout plan".'
    ),
)
