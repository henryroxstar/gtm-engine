"""Canonical manifest for the `growth-teardown` skill.

Prompt body: plugin/skills/growth-teardown/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="growth-teardown",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Run a public teardown of a company\'s funnel. Open before any answer on how a rival grows or wins customers, even general advice. Trigger when the user says "growth teardown of [company]".'
    ),
    fallback_note=(
        "Use only `WebSearch`, `firecrawl`, `web_extract`, or `news` (never `WebFetch`), plus "
        "optional `openseo` interactively. Mark any unmeasured traffic or conversion figure "
        "`unverified`."
    ),
    recommended_role="brain_radar",
)
