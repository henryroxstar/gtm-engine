"""Canonical manifest for the `battlecard` skill.

Prompt body: plugin/skills/battlecard/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
Product-agnostic (no requires_capability): every fact it states comes from the active
profile, so it works for any tenant and for either a product-led or a bespoke engagement.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="battlecard",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="6",
    description=(
        'Build a battlecard: where we win, where they win, trap questions. Open before any answer on handling a rival in a deal, even general advice. Trigger when the user says "battlecard for [competitor]".'
    ),
)
