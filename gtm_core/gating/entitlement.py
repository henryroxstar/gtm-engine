"""Entitlement queries: commercial floor, entitled skills, tier floor, OSS visibility.

Split from gating.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from ..capabilities import Entitlement
from ..skills.base import GTMSkill
from ..skills.registry import all_skills
from ..tiers import Tier
from .policy import _TIER_DEFAULT_KEY, GatingPolicy, _policy

__all__ = [
    "_skills_by_name",
    "commercial_floor",
    "entitled_skills",
    "tier_floor",
    "oss_visibility",
    "stub_list",
]


def _skills_by_name() -> dict[str, GTMSkill]:
    return {s.name: s for s in all_skills()}


def commercial_floor(skill_name: str, *, policy: GatingPolicy | None = None) -> str:
    """The minimum entitlement a workspace needs to reach ``skill_name``.

    Fail-closed on an unrecognised name: floors at the highest rung (``pro_plus``)
    rather than the lowest — an unknown skill must never resolve as more available
    than a known one.
    """
    policy = policy or _policy()
    override = policy.skill_overrides.get(skill_name)
    if override and "min_entitlement" in override:
        return override["min_entitlement"]
    skill = _skills_by_name().get(skill_name)
    if skill is None:
        return Entitlement.PRO_PLUS.value
    return policy.defaults[_TIER_DEFAULT_KEY[skill.capability_tier]]


def entitled_skills(
    entitlement: Entitlement | str, *, policy: GatingPolicy | None = None
) -> frozenset[str]:
    """Every REGISTERED skill whose :func:`commercial_floor` ``entitlement`` clears.

    The commercial axis on its own, over the whole skill registry — no pack
    reachability. This is the skill scope for the backend's **prompt mode**, where
    there is no graph to price and no pack to narrow against: the caller types free
    text, so the only question the request itself answers is "what is this workspace
    entitled to reach". ``gtm_core.packs.reachability.entitled_skills_for_profile``
    is the pack-mode peer — the same commercial filter intersected with the profile's
    activated packs.

    Deliberately NOT the pack-reachable set: 27 of the 58 registered skills sit in no
    pack graph today (``account-dossier``, ``call-prep``, ``linkedin-reply``, …), so
    scoping free-text runs to the pack union would make them unreachable — a
    functional narrowing the entitlement boundary never asked for.

    Fail-closed on both sides: an unregistered name is not in the registry so it is
    never emitted, and :func:`commercial_floor` floors an unknown skill at
    ``pro_plus`` anyway.
    """
    policy = policy or _policy()
    from ..capabilities import entitlement_meets

    return frozenset(
        name
        for name in _skills_by_name()
        if entitlement_meets(entitlement, commercial_floor(name, policy=policy))
    )


def tier_floor(tier: Tier, *, policy: GatingPolicy | None = None) -> str:
    """The ``[defaults]`` commercial floor for a technical tier, with no per-skill
    override applied.

    For gating a whole *capability class* rather than one named skill — the backend's
    ``require_tier`` dependency, which guards endpoints ("can this plan reach PIPELINE
    features at all?") and has no skill to resolve. Use
    :func:`commercial_floor` whenever a skill name exists: it is the one that honours
    ``[skills.*]`` overrides, and an override is exactly what makes a tier's default
    the wrong answer for a specific skill.
    """
    policy = policy or _policy()
    return policy.defaults[_TIER_DEFAULT_KEY[tier]]


def oss_visibility(skill_name: str, *, policy: GatingPolicy | None = None) -> str:
    """``"public"`` (ships in the OSS carve) or ``"private"`` (stubbed at export).

    Defaults from the skill's TECHNICAL tier (``[defaults].oss_private_tiers``), never
    from its commercial floor — a paid CORE/PIPELINE skill must still default public, and
    a cheaper PRODUCTION skill must still default private. Fail-closed on an unrecognised
    skill name: private, not public.
    """
    policy = policy or _policy()
    override = policy.skill_overrides.get(skill_name)
    if override and "oss" in override:
        return override["oss"]
    skill = _skills_by_name().get(skill_name)
    if skill is None:
        return "private"
    tier_key = _TIER_DEFAULT_KEY[skill.capability_tier]
    return "private" if tier_key in policy.oss_private_tiers else "public"


def stub_list(*, policy: GatingPolicy | None = None) -> frozenset[str]:
    """Every skill name whose resolved ``oss_visibility`` is ``"private"``."""
    policy = policy or _policy()
    return frozenset(
        name for name in _skills_by_name() if oss_visibility(name, policy=policy) == "private"
    )
