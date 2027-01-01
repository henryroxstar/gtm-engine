"""Canonical manifest for the `offer-design` skill.

Prompt body: plugin/skills/offer-design/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="offer-design",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        "Design B2B offers, pilot structures, and tier packaging upstream of proposals. Trigger "
        'when the user says "design an offer", "structure our pilot offer", or "package pricing '
        'tiers for [segment]".'
    ),
)
