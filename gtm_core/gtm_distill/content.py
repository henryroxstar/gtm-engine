"""Content-performance distiller — summarize by hook/pattern/portfolio axes and write models.

Split from gtm_distill.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

from .. import hooks as hk
from .. import outcomes as oc
from .. import tweet_patterns as tp
from ..paths import resolve_profiles_root
from .buckets import _by_axis, _check_lift, _pool_content_buckets, _tag_value
from .funnel import diagnose_content_funnel
from .learnings import _period_label

__all__ = [
    "summarize_content",
    "write_content_models",
    "distill_content",
    "_promote_candidates",
    "_demote_candidates",
]


def summarize_content(
    content_root: Path,
    profile: str,
    *,
    profiles_root: Path | None = None,
    period: str | None = None,
    since_month: str | None = None,
    min_impressions: float = 500,
    lift: float = 1.3,
) -> dict:
    """Aggregate content outcomes by hook × format × platform, and separately by
    X tweet-pattern × format × platform.

    Returns a dict with ``baseline``, ``by_hook``, ``promote_candidates``, ``demote_candidates``,
    ``fatigued_hooks``, ``pattern_baseline``, and ``by_pattern``. The two axes are independent:
    ``by_pattern`` is keyed on the ``pattern:<id>`` tag alone and does not require a row to also
    carry a ``hook:`` tag, and ``pattern_baseline`` (rows with no ``pattern:`` tag) is a distinct
    population from ``baseline`` (rows with no ``hook:`` tag) — reusing one for the other would
    compare a pattern's lift against a population it was never a subset of. Rows whose
    ``pattern:`` value isn't in the committed tweet-pattern registry are dropped from
    ``by_pattern`` (mirrors the existing unknown-hook-id drop below). Does NOT write files — use
    :func:`write_content_models` to persist the JSON model files.
    """
    _check_lift(lift)
    profiles_root = profiles_root or resolve_profiles_root()
    rows = oc.read_outcomes(content_root, profile, since_month=since_month)

    bank = hk.load_hooks(profiles_root, profile, content_root=content_root)
    hook_ids = {h.id for h in bank.hooks}

    # Five learning axes, one helper. Each computes its OWN baseline (rows carrying no tag for
    # that axis) — reusing one axis's baseline for another would compare a bucket's lift against
    # a population it was never a subset of.
    #
    # The two registry-backed axes pass `valid=`; the three portfolio axes deliberately do not.
    # `journey_stage` and `goal` are engine-fixed enums in schemas/content-item.schema.json and
    # `pillar` is tenant config, so an unexpected value there is a data bug worth seeing in the
    # output, not a row to hide.
    baseline, by_hook = _by_axis(rows, lambda r: _tag_value(r, "hook"), valid=hook_ids)
    pattern_baseline, by_pattern = _by_axis(
        rows, lambda r: _tag_value(r, "pattern"), valid=tp.pattern_ids()
    )
    journey_baseline, by_journey_stage = _by_axis(rows, lambda r: _tag_value(r, "journey_stage"))
    goal_baseline, by_goal = _by_axis(rows, lambda r: _tag_value(r, "goal"))
    pillar_baseline, by_pillar = _by_axis(rows, lambda r: _tag_value(r, "pillar"))

    # Funnel diagnosis per hook. With every row hook-tagged the untagged baseline is empty, so
    # compare against the pool of all hooks instead of dividing by nothing.
    funnel_baseline = (
        baseline
        if baseline["impressions"]
        else _pool_content_buckets([d["totals"] for d in by_hook.values()])
    )
    for data in by_hook.values():
        data["funnel_diagnosis"] = diagnose_content_funnel(
            data["totals"], funnel_baseline, min_impressions=min_impressions, lift=lift
        )

    promote = _promote_candidates(by_hook, baseline, min_impressions=min_impressions, lift=lift)
    demote = _demote_candidates(by_hook, baseline, min_posts=3, lift=lift)
    fatigued = [
        {
            "hook_id": h.id,
            "max_impressions": h.max_impressions,
            "fatigue_window_days": h.fatigue_window_days,
        }
        for h in bank.hooks
        if h.status != "candidate" and hk.is_fatigued(content_root, profile, h.id, bank)
    ]

    today = date.today()
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "period": period or _period_label(today),
        "baseline": baseline,
        "by_hook": dict(sorted(by_hook.items())),
        "promote_candidates": promote,
        "demote_candidates": demote,
        "fatigued_hooks": fatigued,
        "pattern_baseline": pattern_baseline,
        "by_pattern": dict(sorted(by_pattern.items())),
        "axes": {
            "journey_stage": {
                "baseline": journey_baseline,
                "by_value": dict(sorted(by_journey_stage.items())),
            },
            "goal": {"baseline": goal_baseline, "by_value": dict(sorted(by_goal.items()))},
            "pillar": {"baseline": pillar_baseline, "by_value": dict(sorted(by_pillar.items()))},
        },
    }


def write_content_models(
    content_root: Path,
    profile: str,
    summary: dict,
) -> dict[str, Path]:
    """Persist ``summary`` to ``content/<profile>/models/*.json``."""
    models_dir = content_root / profile / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    paths = {
        "hook_performance": models_dir / "hook_performance.json",
        "promote_candidates": models_dir / "promote_candidates.json",
        "demote_candidates": models_dir / "demote_candidates.json",
        "fatigued_hooks": models_dir / "fatigued_hooks.json",
        "pattern_performance": models_dir / "pattern_performance.json",
        "axis_performance": models_dir / "axis_performance.json",
    }
    paths["hook_performance"].write_text(
        json.dumps(
            {
                "generated_at": summary["generated_at"],
                "period": summary["period"],
                "baseline": summary["baseline"],
                "by_hook": summary["by_hook"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    paths["promote_candidates"].write_text(
        json.dumps(summary["promote_candidates"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    paths["demote_candidates"].write_text(
        json.dumps(summary["demote_candidates"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    paths["fatigued_hooks"].write_text(
        json.dumps(summary["fatigued_hooks"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    paths["pattern_performance"].write_text(
        json.dumps(
            {
                "generated_at": summary["generated_at"],
                "period": summary["period"],
                "baseline": summary["pattern_baseline"],
                "by_pattern": summary["by_pattern"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # One file for the three portfolio axes, not three files: cockpit/hooks.py locates models by
    # filename and a contract test asserts model filenames appear in the skill body, so every new
    # filename is a new contract surface. These axes are also read together — the question is
    # "what mix shipped", not "how did journey_stage do".
    paths["axis_performance"].write_text(
        json.dumps(
            {
                "generated_at": summary["generated_at"],
                "period": summary["period"],
                **summary["axes"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return paths


def distill_content(
    content_root: Path,
    profile: str,
    *,
    profiles_root: Path | None = None,
    period: str | None = None,
    since_month: str | None = None,
    min_impressions: float = 500,
    lift: float = 1.3,
) -> dict[str, Path]:
    """Run the content distiller and write model files."""
    summary = summarize_content(
        content_root,
        profile,
        profiles_root=profiles_root,
        period=period,
        since_month=since_month,
        min_impressions=min_impressions,
        lift=lift,
    )
    return write_content_models(content_root, profile, summary)


def _promote_candidates(
    by_hook: dict,
    baseline: dict,
    *,
    min_impressions: float,
    lift: float,
) -> list[dict]:
    baseline_rate = baseline.get("engagement_rate")
    if baseline_rate is None:
        return []
    out = []
    for hook_id, data in by_hook.items():
        totals = data["totals"]
        rate = totals.get("engagement_rate")
        impressions = totals.get("impressions", 0)
        if rate is None or impressions < min_impressions:
            continue
        if rate >= baseline_rate * lift:
            out.append(
                {
                    "hook_id": hook_id,
                    "engagement_rate": rate,
                    "baseline_rate": baseline_rate,
                    "impressions": impressions,
                    "posts": totals.get("posts", 0),
                    "direction": "outperforms",
                }
            )
    out.sort(key=lambda c: -c["engagement_rate"])
    return out


def _demote_candidates(
    by_hook: dict,
    baseline: dict,
    *,
    min_posts: int,
    lift: float,
) -> list[dict]:
    baseline_rate = baseline.get("engagement_rate")
    if baseline_rate is None:
        return []
    out = []
    for hook_id, data in by_hook.items():
        totals = data["totals"]
        rate = totals.get("engagement_rate")
        posts = totals.get("posts", 0)
        if rate is None or posts < min_posts:
            continue
        if rate <= baseline_rate / lift:
            out.append(
                {
                    "hook_id": hook_id,
                    "engagement_rate": rate,
                    "baseline_rate": baseline_rate,
                    "impressions": totals.get("impressions", 0),
                    "posts": posts,
                    "direction": "underperforms",
                }
            )
    out.sort(key=lambda c: c["engagement_rate"])
    return out
