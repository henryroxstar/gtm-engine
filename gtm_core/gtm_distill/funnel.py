"""Tournament-Method funnel diagnosis for one content hook (PRD-077 R6).

Split from gtm_distill.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import math

from ..power import detectable_lift
from .buckets import _check_lift

__all__ = ["_MIN_EXPECTED_FOR_ZERO", "_FUNNEL_STAGES", "_funnel_ratio", "diagnose_content_funnel"]


#: Seeing 0 events is only evidence when >= this many were expected (P(0) = e^-5 < 1%).
_MIN_EXPECTED_FOR_ZERO = 5

#: (stage, rate key, bottleneck if it under-performs, pillar to upgrade). Strict funnel order.
#: Shares/comments has no named bottleneck: it can only withhold ``resonant_winner``.
_FUNNEL_STAGES = (
    ("views", None, "hook_bottleneck", "visual"),
    ("saves", "save_rate", "payoff_bottleneck", "concept"),
    ("profile_visits", "profile_visit_rate", "authority_bottleneck", "messaging"),
    ("shares_comments", "share_comment_rate", None, None),
)


def _funnel_ratio(
    rate_key: str | None, bucket: dict, baseline: dict, min_impressions: float
) -> tuple[float, float] | None:
    """``(hook/baseline ratio, smaller sample)`` for one stage; ``None`` = skip the stage."""
    if rate_key is None:  # views: impressions per published post (not a proportion)
        mine = bucket["impressions"] / bucket["posts"] if bucket.get("posts") else None
        base = baseline["impressions"] / baseline["posts"] if baseline.get("posts") else None
        n = bucket["impressions"]
    else:
        mine, base = bucket.get(rate_key), baseline.get(rate_key)
        # hand-built buckets without a per-metric denominator fall back to all impressions
        n_key = f"{rate_key}_impressions"
        n = min(
            bucket.get(n_key, bucket.get("impressions") or 0),
            baseline.get(n_key, baseline.get("impressions") or 0),
        )
        if n < min_impressions:
            return None
    if mine is None or not base:
        return None
    return mine / base, n


def diagnose_content_funnel(
    bucket: dict,
    baseline: dict,
    *,
    min_impressions: float = 500,
    min_posts: int = 1,
    lift: float = 1.3,
) -> dict:
    """Tournament Method diagnosis: which funnel stage is this hook losing at? (PRD-077 R6)

    Stages run strictly in order: Views (impressions per post) -> Saves -> Profile Visits ->
    Shares/Comments. A stage "under-performs" when its ratio to the baseline is below ``1/lift``.
    The first under-performing stage is the bottleneck and evaluation STOPS there (a downstream
    rate is conditional on the upstream one): views -> ``hook_bottleneck`` (pillar ``visual``),
    saves -> ``payoff_bottleneck`` (``concept``), profile visits -> ``authority_bottleneck``
    (``messaging``). ``lift`` must be a finite ratio above 1 (``ValueError`` otherwise).
    Choices where the PRD is silent:

    * A stage is SKIPPED (not read as 0) when the hook's or the baseline's value is ``None``, the
      baseline is 0, or either side's sample for that metric (the impressions of platforms that
      reported it, ``<rate>_impressions``) is below ``min_impressions``.
    * ``insufficient_data`` is decided first: hook or baseline ``impressions < min_impressions``,
      ``posts < min_posts``, or no stage comparable at all.
    * ``resonant_winner``: no stage under-performs, at least one post-views stage was evaluated
      and EVERY evaluated post-views stage is >= ``lift`` x baseline. Otherwise ``baseline_parity``.
    * Shares/comments under-performing is not a named bottleneck; it only denies the winner label.
    * Power: views is a count per post, not a proportion, so ``detectable_lift`` is taken on the
      earliest evaluated proportion stage at the SMALLER of the two samples. ``powered`` needs
      that stage's effect magnitude (``r`` or ``1/r``) >= the MDE; a ``None`` MDE never grants it,
      and a zero rate (infinite effect) is powered only when the baseline rate expects at least
      ``_MIN_EXPECTED_FOR_ZERO`` events in the hook's sample (cf. the outreach reader, where zero
      is never powered). Hence a views-only verdict is always ``watch``.
    * The caller supplies the baseline: untagged rows, or the pooled all-hooks bucket when every
      row carries a hook tag (the pool includes the hook under test, which biases toward parity).
    """
    _check_lift(lift)
    insufficient = {
        "bottleneck_stage": "insufficient_data",
        "sequence_evaluated": [],
        "recommended_pillar_upgrade": None,
        "mde": None,
        "powered": False,
        "confidence": "watch",
    }
    if (bucket.get("impressions") or 0) < min_impressions or (
        baseline.get("impressions") or 0
    ) < min_impressions:
        return insufficient
    if (bucket.get("posts") or 0) < min_posts:
        return insufficient

    evaluated: list[str] = []
    ratios: dict[str, tuple[float, float]] = {}
    bottleneck = pillar = None
    for stage, rate_key, label, upgrade in _FUNNEL_STAGES:
        found = _funnel_ratio(rate_key, bucket, baseline, min_impressions)
        if found is None:
            continue
        evaluated.append(stage)
        ratios[stage] = found
        if found[0] < 1 / lift and label:
            bottleneck, pillar = label, upgrade
            break
    if not evaluated:
        return insufficient

    later = [ratios[s][0] for s in evaluated if s != "views"]
    if bottleneck:
        stage_name = bottleneck
    elif ratios.get("views", (1.0, 0))[0] >= 1 / lift and later and all(r >= lift for r in later):
        stage_name = "resonant_winner"
    else:
        stage_name = "baseline_parity"

    mde, powered = None, False
    for stage, rate_key, _label, _upgrade in _FUNNEL_STAGES:
        if rate_key and stage in ratios:
            r, n = ratios[stage]
            mde = detectable_lift(n, baseline[rate_key])
            if r == 0:
                hook_n = bucket.get(f"{rate_key}_impressions", bucket.get("impressions") or 0)
                observed = math.inf if baseline[rate_key] * hook_n >= _MIN_EXPECTED_FOR_ZERO else 0
            else:
                observed = r if r >= 1 else 1 / r
            powered = bool(mde is not None and observed >= mde)
            break
    return {
        "bottleneck_stage": stage_name,
        "sequence_evaluated": evaluated,
        "recommended_pillar_upgrade": pillar,
        "mde": mde,
        "powered": powered,
        "confidence": "powered" if powered else "watch",
    }
