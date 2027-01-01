"""Canonical manifest for the `implementation-runbook` skill (was `gateway-runbook`).

Prompt body: plugin/skills/implementation-runbook/body_template.md (verbatim).
SKILL.md is generated from this manifest by gtm_core.skills.codegen.

Product-agnostic (no requires_capability): the skill carries the shape of a runbook and the honesty
rules; every product fact comes from the active product's `references/runbook-spine.md`, and the
optional demo-scenario export from its `references/demo-export.toml`. A product without those files
gets a generic runbook and no export.
"""

from __future__ import annotations

from ..tiers import Tier
from .base import GTMSkill

SKILL = GTMSkill(
    name="implementation-runbook",
    capability_tier=Tier.CORE,
    version="0.6.0",
    phase="5",
    description=(
        "Generate an account-tailored implementation runbook with step checks and optional demo "
        'export. Trigger when the user says "write the implementation runbook for [company]", '
        '"setup steps for [use case]", or "deployment runbook for [company]".'
    ),
    local_visibility="pack_stage",
)
