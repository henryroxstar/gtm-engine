"""Canonical manifest for the `campaign-plan` skill (Phase 4).

Prompt body: plugin/skills/campaign-plan/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen — never hand-edit it.

Standalone skill: it runs directly via the Skill tool / Telegram and is not wired into any pack.
If tenant gating is ever wanted it could later be added as a 4th independent root node in
`packs/planning/graphs/planning.toml` (document-only output → no external gate, `model_role =
"brain_plan"`) alongside gtm-plan / account-plan / event-plan; deferred for now.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="campaign-plan",
    capability_tier=Tier.CORE,
    version="0.5.0",
    phase="4",
    description=(
        'Build an executive outbound campaign plan from prospect data, signals, and messaging. Not for quarterly GTM plans. Trigger when the user says "build the campaign plan", "outbound program plan".'
    ),
)
