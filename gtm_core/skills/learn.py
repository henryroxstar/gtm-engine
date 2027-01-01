"""Canonical manifest for the `learn` skill.

SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="learn",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="UX",
    description=(
        'Extract updates from new company docs, decks, or transcripts with diffs before profile approval. Trigger when the user says "learn from my new material", "learn from this deck".'
    ),
)
