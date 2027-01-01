"""Canonical manifest for the `vocabulary-refresh` skill.

Prompt body: plugin/skills/vocabulary-refresh/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="vocabulary-refresh",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="2",
    description=(
        "Scan unmapped web hits and titles to propose updates to web-sweep.toml and "
        'role-vocabulary.toml. Trigger when the user says "refresh vocabulary", '
        '"scan unmapped web hits", or "update role vocabulary".'
    ),
)
