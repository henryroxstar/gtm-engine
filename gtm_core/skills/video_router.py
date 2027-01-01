"""Canonical manifest for the `video-router` skill.

Design notes, build history and provider measurements for this skill are part of the
hosted product and are not included in this distribution. The declared interface is the
``GTMSkill(...)`` call below, and the prompt interface is the generated
``plugin/skills/video-router/SKILL.md``.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="video-router",
    capability_tier=Tier.CORE,
    version="0.8.0",
    phase="6",
    description=(
        'Route any video request to the right production lane based on footage and goals. Trigger when the user says "make a video", "I want a reel", "clip my video", "make a demo clip".'
    ),
    latency_class="instant",
)
