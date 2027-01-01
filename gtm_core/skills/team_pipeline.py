"""Canonical manifest for the `team-pipeline` skill.

Prompt body: plugin/skills/team-pipeline/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="team-pipeline",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Produce a sales-leader pipeline view by rep, stage, and risk with coaching moments and coverage. Trigger when the user says "review team pipeline", "leader view of pipeline".'
    ),
)
