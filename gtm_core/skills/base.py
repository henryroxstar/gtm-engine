"""The GTMSkill manifest — the canonical, runtime-agnostic description of a skill.

A manifest is **data, not an executor**. Every runtime still executes a skill the
same way it does today: by handing the prompt (the generated SKILL.md / its body)
to the Claude Agent SDK, which interprets it and calls MCP tools. The manifest
exists so that metadata (tier, schemas, requires_capability) is structured and
shared, and so SKILL.md can be generated rather than hand-maintained.

Pure Python, zero Agent-SDK imports (gtm_core is the foundation, never a consumer).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..errors import InvalidInput
from ..tiers import Tier

LocalVisibility = Literal["auto", "manual", "pack_stage"]
VALID_LOCAL_VISIBILITIES: frozenset[str] = frozenset({"auto", "manual", "pack_stage"})
RecommendedEffort = Literal["low", "medium", "high"]
SkillLatencyClass = Literal["instant", "interactive", "marathon"]
VALID_RECOMMENDED_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high"})
VALID_SKILL_LATENCY_CLASSES: frozenset[str] = frozenset({"instant", "interactive", "marathon"})


@dataclass(frozen=True)
class GTMSkill:
    """Canonical manifest for one skill.

    Fields that drive SKILL.md frontmatter: name, description, version, phase,
    capability_tier, requires_capability. The rest are consumed by code runtimes
    (Phase B tier resolution, Phase D/E request/response validation) and are not
    yet emitted into frontmatter — keeping the generated file minimal.
    """

    name: str
    description: str  # normalised single-line prose (folded into frontmatter)
    version: str
    capability_tier: Tier

    requires_capability: tuple[str, ...] = ()  # product capabilities this skill needs
    phase: str | None = None  # historical build phase (informational)
    license: str | None = None  # per-skill license, if the SKILL.md declared one

    # References to the canonical contracts in schemas/<name>.schema.json — NOT a new
    # schema system. Used by code runtimes to validate I/O at the API boundary.
    input_schema: str | None = None
    output_schema: str | None = None

    # Informational; the real tool surface is resolved by the runtime / MCP config.
    tools: tuple[str, ...] = ()

    # The fallback INSTRUCTION emitted into the prompt for SDK runtimes when paid
    # connectors are absent (one spec, two emitters — see the program plan, fix #2).
    # A pure-Python fallback() hook for non-SDK callers arrives with the backend (Phase D).
    fallback_note: str | None = None

    # Local IDE discovery surface (PRD-093 Phase B):
    # - "auto": primary entry-point skill visible in ambient IDE discovery
    # - "manual": operator utility (/budget, /status, /setup, /capabilities)
    # - "pack_stage": internal DAG stage invoked via packs/*.toml or parent router
    local_visibility: LocalVisibility = "auto"

    # Cognitive tiering & latency UX metadata (PRD-102 ER-R2.2).
    recommended_role: str = "brain_plan"
    recommended_effort: RecommendedEffort | None = None
    latency_class: SkillLatencyClass = "interactive"

    def __post_init__(self) -> None:
        if self.local_visibility not in VALID_LOCAL_VISIBILITIES:
            raise InvalidInput(
                message=(
                    f"{self.name}: invalid local_visibility {self.local_visibility!r}; "
                    f"expected one of {sorted(VALID_LOCAL_VISIBILITIES)}"
                )
            )
        if (
            self.recommended_effort is not None
            and self.recommended_effort not in VALID_RECOMMENDED_EFFORTS
        ):
            raise InvalidInput(
                message=(
                    f"{self.name}: invalid recommended_effort {self.recommended_effort!r}; "
                    f"expected one of {sorted(VALID_RECOMMENDED_EFFORTS)}"
                )
            )
        if self.latency_class not in VALID_SKILL_LATENCY_CLASSES:
            raise InvalidInput(
                message=(
                    f"{self.name}: invalid latency_class {self.latency_class!r}; "
                    f"expected one of {sorted(VALID_SKILL_LATENCY_CLASSES)}"
                )
            )
