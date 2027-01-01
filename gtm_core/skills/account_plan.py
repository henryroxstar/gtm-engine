"""Canonical manifest for the `account-plan` skill (scaffolded in Phase A).

Prompt body: plugin/skills/account-plan/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="account-plan",
    capability_tier=Tier.CORE,
    version="0.4.0",
    phase="3",
    description=(
        'Build a CRO account plan with MEDDPICC scorecard, buying map, and mutual action plan. Not for quick dossiers. Trigger when the user says "build an account plan for [company]".'
    ),
    latency_class="marathon",
)
