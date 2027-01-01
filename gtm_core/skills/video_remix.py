"""Canonical manifest for the `video-remix` skill.

Design notes, build history and provider measurements for this skill are part of the
hosted product and are not included in this distribution. The declared interface is the
``GTMSkill(...)`` call below, and the prompt interface is the generated
``plugin/skills/video-remix/SKILL.md``.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="video-remix",
    capability_tier=Tier.PRODUCTION,
    version="0.1.0",
    phase="P4",
    description=(
        'Produce an on-brand music-driven or visual video remix from reference media, beat grids, cartoon mouth tracks, and greenscreen footage behind a 3-gate human approval pipeline. Trigger when the user says "remix this video", "make a video remix", "parody this clip", or "music-driven video remix".'
    ),
    local_visibility="pack_stage",
)
