"""Canonical manifest for the `web-copywriting` skill.

Prompt body: plugin/skills/web-copywriting/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="web-copywriting",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Draft conversion web copy (homepage, product, pricing, landing pages) with a 7-pass anti-AI edit. Trigger when the user says "write homepage copy", "draft landing page copy".'
    ),
)
