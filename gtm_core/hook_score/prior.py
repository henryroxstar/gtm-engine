"""Prior computation: tag prefixes, profile baseline, prior and pattern scores.

Split from hook_score.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import hooks as hk
from .. import hooks_lint as hl
from .. import outcomes as oc
from .weights import _MIN_PRIOR_IMPRESSIONS

__all__ = [
    "_tag_prefix",
    "_profile_baseline",
    "_compute_prior",
    "_compute_pattern",
]


# --------------------------------------------------------------------------- #
# Prior
# --------------------------------------------------------------------------- #


def _tag_prefix(rows: list[dict], hook_id: str, format: str | None) -> dict[str, Any]:
    """Aggregate impressions and engagements for ``hook:<id>`` (and format if given)."""
    impressions = 0.0
    engagements = 0.0
    for row in rows:
        tags = row.get("tags") or []
        if not isinstance(tags, list):
            continue
        tag_set = {str(t) for t in tags}
        if f"hook:{hook_id}" not in tag_set:
            continue
        if format is not None and f"format:{format}" not in tag_set:
            continue
        outcome = str(row.get("outcome", "")).strip().lower()
        try:
            value = float(row.get("value", 1) or 0)
        except (TypeError, ValueError):
            value = 1.0
        if outcome in oc.IMPRESSION_OUTCOMES:
            impressions += value
        if outcome in oc.CONTENT_ENGAGEMENT_OUTCOMES:
            engagements += value
    return {"impressions": impressions, "engagements": engagements}


def _profile_baseline(rows: list[dict], hook_id: str) -> dict[str, float]:
    """Aggregate total impressions and engagements for content outcomes.

    Rows already tagged with ``hook:<id>`` are excluded so the hook is compared to
    the rest of the profile, not to itself.
    """
    impressions = 0.0
    engagements = 0.0
    for row in rows:
        tags = row.get("tags") or []
        if isinstance(tags, list) and f"hook:{hook_id}" in {str(t) for t in tags}:
            continue
        outcome = str(row.get("outcome", "")).strip().lower()
        try:
            value = float(row.get("value", 1) or 0)
        except (TypeError, ValueError):
            value = 1.0
        if outcome in oc.IMPRESSION_OUTCOMES:
            impressions += value
        if outcome in oc.CONTENT_ENGAGEMENT_OUTCOMES:
            engagements += value
    return {"impressions": impressions, "engagements": engagements}


def _compute_prior(
    hook_id: str,
    format: str,
    content_root: Path,
    profile: str,
) -> tuple[int, bool, str]:
    """Return (score 0–100, has_data, fix_or_note)."""
    rows = oc.read_outcomes(content_root, profile)
    hook_stats = _tag_prefix(rows, hook_id, format)
    baseline_stats = _profile_baseline(rows, hook_id)

    hook_impressions = hook_stats["impressions"]
    hook_engagements = hook_stats["engagements"]
    base_impressions = baseline_stats["impressions"]
    base_engagements = baseline_stats["engagements"]

    if hook_impressions < _MIN_PRIOR_IMPRESSIONS:
        return (
            40,
            False,
            "No reliable historical data for this hook × format; ship as a test to collect outcomes.",
        )

    hook_rate = hook_engagements / hook_impressions if hook_impressions else 0.0
    base_rate = base_engagements / base_impressions if base_impressions else 0.0

    if base_rate <= 0:
        # No profile baseline yet — treat this hook as the baseline.
        return (
            50,
            True,
            "Profile baseline unavailable; this hook's own rate is the reference.",
        )

    ratio = hook_rate / base_rate
    score = int(min(100.0, max(0.0, ratio * 50)))

    if ratio >= 1.5:
        note = "Hook is outperforming baseline strongly."
    elif ratio >= 1.1:
        note = "Hook is outperforming baseline."
    elif ratio >= 0.9:
        note = "Hook is tracking baseline."
    elif ratio >= 0.6:
        note = "Hook is underperforming baseline; consider new variants."
    else:
        note = "Hook is well below baseline; revise angle or retire."

    return score, True, note


# --------------------------------------------------------------------------- #
# Pattern
# --------------------------------------------------------------------------- #


def _compute_pattern(
    hook: hk.Hook,
    text: str,
    bank: hk.HookBank,
) -> tuple[int, str, str]:
    """Return (score 0–100, weakest_dim, fix)."""
    errors = hl.lint_text(text, hook, bank.banned)
    if not text or not text.strip():
        return 0, "empty-text", "Text is empty; nothing to score."

    score = max(0, 100 - len(errors) * 20)

    if not errors:
        return score, "pattern-compliance", "Pattern checks passed."

    # Map the first error to a dimension name and the full list to a fix.
    first = errors[0].lower()
    if "payoff" in first:
        weakest = "payoff-presence"
    elif "banned" in first or "stem" in first:
        weakest = "banned-language"
    elif "caption load" in first:
        weakest = "caption-load"
    elif "angle" in first:
        weakest = "hook-angle-presence"
    else:
        weakest = "pattern-compliance"

    fix = "; ".join(errors)
    return score, weakest, fix
