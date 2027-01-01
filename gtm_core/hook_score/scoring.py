"""score / score_with_model — the blended hook score and its band.

Split from hook_score.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .. import hooks as hk
from ..paths import _safe_segment, resolve_content_root, resolve_profiles_root
from .prior import _compute_pattern, _compute_prior
from .retention import build_retention_prompt, normalize_retention, parse_retention_response
from .weights import (
    _BAND_HIGH,
    _BAND_LOW,
    _BAND_MEDIUM,
    DEFAULT_WEIGHTS,
    ScoreError,
    ScoreResult,
    load_weights,
)

__all__ = [
    "_band_for",
    "score",
    "score_with_model",
]


# --------------------------------------------------------------------------- #
# Composite score
# --------------------------------------------------------------------------- #


def _band_for(score: int, prior_has_data: bool) -> str:
    """Return band. Missing prior data forces 'uncertain' (fail-closed)."""
    if not prior_has_data:
        return "uncertain"
    if score >= _BAND_HIGH:
        return "high"
    if score >= _BAND_MEDIUM:
        return "medium"
    if score >= _BAND_LOW:
        return "low"
    return "uncertain"


def score(
    hook_id: str,
    format: str,
    text: str,
    profile: str,
    *,
    profiles_root: Path | None = None,
    content_root: Path | None = None,
    retention_component: dict[str, Any] | None = None,
    platform: str | None = None,
    weights: dict[str, float] | None = None,
) -> ScoreResult:
    """Compute the composite hook score.

    ``retention_component`` is the parsed output of :func:`parse_retention_response`.
    If omitted, the retention signal is treated as missing and the band is capped
    to ``medium`` (the scorer refuses a "high" band without historical data).
    """
    profiles_root = profiles_root or resolve_profiles_root()
    content_root = content_root or resolve_content_root()

    bank = hk.load_hooks(profiles_root, profile, content_root=content_root)
    hook = bank.by_id(hook_id)
    if hook is None:
        raise ScoreError(f"hook {hook_id!r} not found")
    if format not in hook.formats:
        raise ScoreError(
            f"format {format!r} is not declared for hook {hook_id!r}; "
            f"declared formats: {hook.formats!r}"
        )

    _safe_segment(profile, "profile")

    # Retention
    if retention_component is not None:
        raw = int(retention_component.get("part_a_score", 0))
        retention_score = normalize_retention(raw)
        retention_weakest = retention_component.get("weakest_dims") or []
        retention_fix = retention_component.get("fix", "")
    else:
        retention_score = 0
        retention_weakest = []
        retention_fix = "No retention-rubric model score available."

    # Prior
    prior_score, prior_has_data, prior_fix = _compute_prior(hook_id, format, content_root, profile)

    # Pattern
    pattern_score, pattern_weakest, pattern_fix = _compute_pattern(hook, text, bank)

    # Weights
    w = weights or load_weights(content_root, profile)
    total_w = sum(w.values())
    if total_w <= 0:
        w = DEFAULT_WEIGHTS
        total_w = sum(w.values())

    blended = int(
        round(
            retention_score * (w["retention"] / total_w)
            + prior_score * (w["prior"] / total_w)
            + pattern_score * (w["pattern"] / total_w)
        )
    )
    blended = max(0, min(100, blended))

    # Weakest dimension + fix
    component_map = {
        "retention": (
            retention_score,
            retention_weakest[0] if retention_weakest else "retention-craft",
            retention_fix,
        ),
        "prior": (prior_score, "prior", prior_fix),
        "pattern": (pattern_score, pattern_weakest, pattern_fix),
    }
    weakest_component = min(component_map, key=lambda k: component_map[k][0])
    _, weakest_dim, fix = component_map[weakest_component]
    band = _band_for(blended, prior_has_data)

    return ScoreResult(
        hook_id=hook_id,
        format=format,
        score=blended,
        band=band,
        components={
            "retention": retention_score,
            "prior": prior_score,
            "pattern": pattern_score,
        },
        weakest_dim=weakest_dim,
        fix=fix,
        prior_has_data=prior_has_data,
    )


# --------------------------------------------------------------------------- #
# Optional model call
# --------------------------------------------------------------------------- #


async def score_with_model(
    hook_id: str,
    format: str,
    text: str,
    profile: str,
    *,
    model_caller: Callable[[str], Awaitable[str]],
    profiles_root: Path | None = None,
    content_root: Path | None = None,
    platform: str | None = None,
    weights: dict[str, float] | None = None,
) -> ScoreResult:
    """Full score including a ``brain_radar`` retention-rubric call.

    ``model_caller`` must be provided by the caller (typically ``agent/session.py``),
    so ``gtm_core`` never imports ``agent`` and the layering contract is preserved.
    Tests inject a fake caller to avoid SDK dependencies.
    """
    profiles_root = profiles_root or resolve_profiles_root()
    content_root = content_root or resolve_content_root()

    bank = hk.load_hooks(profiles_root, profile, content_root=content_root)
    hook = bank.by_id(hook_id)
    if hook is None:
        raise ScoreError(f"hook {hook_id!r} not found")

    prompt = build_retention_prompt(hook, format, text, platform=platform)
    response = await model_caller(prompt)

    retention_component = parse_retention_response(response)
    return score(
        hook_id,
        format,
        text,
        profile,
        profiles_root=profiles_root,
        content_root=content_root,
        retention_component=retention_component,
        platform=platform,
        weights=weights,
    )
