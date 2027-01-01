"""Canonical manifest for the `ai-search-visibility` skill.

Prompt body: plugin/skills/ai-search-visibility/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="ai-search-visibility",
    capability_tier=Tier.CORE,
    version="0.1.0",
    phase="3D",
    description=(
        'Audit AI search: crawler access, schema, answer blocks. Open before any answer on llms.txt or being cited by AI assistants, even general. Trigger when the user says "audit AI search visibility".'
    ),
    fallback_note=(
        "When `openseo` MCP tools are unavailable, inspect `robots.txt`, `llms.txt`, and public "
        "pages using `WebSearch` plus `firecrawl` or `web_extract` (never `WebFetch`), and use "
        "`chrome` MCP for rendered DOM schema checks. Mark any unmeasured AI citation share "
        "`unverified`."
    ),
    recommended_role="brain_radar",
)
