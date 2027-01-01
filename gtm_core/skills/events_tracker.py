"""Canonical manifest for the `events-tracker` skill (scaffolded in Phase A).

Prompt body: plugin/skills/events-tracker/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="events-tracker",
    capability_tier=Tier.CORE,
    version="1.1.0",
    phase="2",
    description=(
        'Scan upcoming industry events, compute travel budgets, track ROI, and extract attendees. Trigger when the user says "run my events scan", "track events", "what events are coming up".'
    ),
)
