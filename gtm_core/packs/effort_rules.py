"""Fail-closed validation for PackNode effort, latency_class, and tier downgrades (PRD-102 ER-R2.2).

Kept standalone (<= 90 LOC, zero ``Any``) so ``gtm_core/packs/loader.py`` stays strictly under its
frozen 688-line ``complexity_allowlist.txt`` ceiling.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from gtm_core.models import ModelSpec, resolve_model
from gtm_core.skills.base import GTMSkill

EffortLevel = Literal["low", "medium", "high"]
LatencyClass = Literal["instant", "interactive", "marathon"]
VALID_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high"})
VALID_LATENCY_CLASSES: frozenset[str] = frozenset({"instant", "interactive", "marathon"})


def validate_node_effort_and_tier(
    *,
    node_id: str,
    model_role: str,
    spec: ModelSpec,
    skill_name: str | None,
    effort: str | None,
    latency_class: str | None,
    role_override_reason: str | None,
    skills_by_name: Mapping[str, GTMSkill],
    error_cls: type[Exception],
) -> None:
    """Validate ``effort``, ``latency_class``, and ``tier_rank`` downgrades for one ``PackNode``."""
    if effort is not None:
        if not isinstance(effort, str) or effort not in VALID_EFFORTS:
            raise error_cls(
                "invalid_effort",
                f"node {node_id!r}: effort={effort!r} must be one of {sorted(VALID_EFFORTS)}",
            )
        if not spec.supports_effort:
            raise error_cls(
                "effort_unsupported_by_role",
                f"node {node_id!r}: effort={effort!r} is not supported by model_role={model_role!r} "
                f"({spec.model!r} has supports_effort=false)",
            )
    if latency_class is not None and (
        not isinstance(latency_class, str) or latency_class not in VALID_LATENCY_CLASSES
    ):
        raise error_cls(
            "invalid_latency_class",
            f"node {node_id!r}: latency_class={latency_class!r} must be one of "
            f"{sorted(VALID_LATENCY_CLASSES)}",
        )
    if role_override_reason is not None and not isinstance(role_override_reason, str):
        raise error_cls(
            "invalid_role_override_reason",
            f"node {node_id!r}: role_override_reason must be a string",
        )
    if skill_name is not None and skill_name in skills_by_name:
        skill = skills_by_name[skill_name]
        try:
            rec_spec = resolve_model(skill.recommended_role)
        except ValueError:
            rec_spec = None
        if (
            rec_spec is not None
            and spec.tier_rank < rec_spec.tier_rank
            and not (role_override_reason or "").strip()
        ):
            raise error_cls(
                "unjustified_role_downgrade",
                f"node {node_id!r}: model_role={model_role!r} (tier_rank={spec.tier_rank}) is below "
                f"skill {skill_name!r}'s recommended_role={skill.recommended_role!r} "
                f"(tier_rank={rec_spec.tier_rank}); set role_override_reason",
            )
