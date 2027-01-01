"""Canonical manifest for the `account-dossier` skill (scaffolded in Phase A).

Prompt body: plugin/skills/account-dossier/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="account-dossier",
    capability_tier=Tier.CORE,
    version="0.4.0",
    phase="4",
    description=(
        'Generate an account research dossier and meeting-prep pack in docx or markdown. Not for MEDDPICC plans. Trigger when the user says "make a dossier for [account]", "account dossier".'
    ),
    latency_class="marathon",
)
