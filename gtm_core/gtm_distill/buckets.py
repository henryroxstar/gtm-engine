"""Content-outcome bucket mechanics — accumulation, finalization, and per-axis aggregation.

Split from gtm_distill.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection

from .. import outcomes as oc

__all__ = [
    "_blank_content_bucket",
    "_add_content",
    "_finalize_content",
    "_row_platform",
    "_FUNNEL_RATES",
    "_pool_content_buckets",
    "_check_lift",
    "_aggregate_content_rows",
    "_by_axis",
    "_tag_value",
]


def _blank_content_bucket() -> dict:
    return {
        "posts": 0,
        "impressions": 0.0,
        "content_engagements": 0.0,
        "clicks": 0.0,
        "retention_seconds": 0.0,
        "saves": 0.0,
        "profile_visits": 0.0,
        "shares_comments": 0.0,
        "platform_impressions": {},
        "metric_platforms": {},
        "counts": {},
        "predictor_bands": {},
    }


def _add_content(bucket: dict, row: dict) -> None:
    outcome = str(row.get("outcome", "")).strip().lower()
    if not outcome or outcome == "hook_score":
        return
    try:
        value = float(row.get("value", 1) or 0)
    except (TypeError, ValueError):
        value = 1.0
    if not math.isfinite(value) or value < 0:
        return  # inf/nan, or a negative count the importer never writes: unreadable, unmeasured

    bucket["counts"][outcome] = bucket["counts"].get(outcome, 0) + value

    if outcome == "published":
        bucket["posts"] += value
    if outcome in oc.IMPRESSION_OUTCOMES:
        bucket["impressions"] += value
        per_platform = bucket["platform_impressions"]
        per_platform[_row_platform(row)] = per_platform.get(_row_platform(row), 0) + value
    if outcome in oc.CONTENT_ENGAGEMENT_OUTCOMES:
        bucket["content_engagements"] += value
    if outcome in oc.CONTENT_CLICK_OUTCOMES:
        bucket["clicks"] += value
    if outcome == "retention_seconds":
        bucket["retention_seconds"] += value
    for _rate_key, total_key, names in _FUNNEL_RATES:
        if outcome in names:
            bucket[total_key] += value
            reporters = bucket["metric_platforms"].setdefault(total_key, [])
            if _row_platform(row) not in reporters:
                reporters.append(_row_platform(row))

    tags = row.get("tags") or []
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str) and tag.startswith("predictor_band:"):
                band = tag.split(":", 1)[1]
                bucket["predictor_bands"][band] = bucket["predictor_bands"].get(band, 0) + 1


def _finalize_content(bucket: dict) -> dict:
    impressions = bucket["impressions"]
    posts = bucket["posts"]
    bucket["engagement_rate"] = (
        round(bucket["content_engagements"] / impressions, 4) if impressions else None
    )
    bucket["click_rate"] = round(bucket["clicks"] / impressions, 4) if impressions else None
    bucket["avg_retention_seconds"] = (
        round(bucket["retention_seconds"] / posts, 2) if posts else None
    )
    # Funnel rates are over the impressions of platforms that REPORTED the metric only, so a
    # platform that never does (LinkedIn/Buffer) cannot dilute them. No reporter = None
    # (unmeasured), never 0.0; a reporter with a recorded 0 is a measured 0.0.
    for rate_key, total_key, _names in _FUNNEL_RATES:
        reporters = bucket["metric_platforms"].get(total_key, [])
        n = sum(bucket["platform_impressions"].get(p, 0) for p in reporters)
        bucket[f"{rate_key}_impressions"] = n
        bucket[rate_key] = round(bucket[total_key] / n, 4) if n else None
    return bucket


def _row_platform(row: dict) -> str:
    return _tag_value(row, "platform") or str(row.get("channel", "unknown")).strip().lower()


_FUNNEL_RATES = (
    ("save_rate", "saves", oc.CONTENT_SAVE_OUTCOMES),
    ("profile_visit_rate", "profile_visits", oc.CONTENT_PROFILE_VISIT_OUTCOMES),
    ("share_comment_rate", "shares_comments", oc.CONTENT_SHARE_COMMENT_OUTCOMES),
)


def _pool_content_buckets(buckets: Collection[dict]) -> dict:
    """Sum finalized buckets into one finalized bucket (the all-hooks-tagged baseline)."""
    pooled = _blank_content_bucket()
    for b in buckets:
        for key, value in b.items():
            if key in ("counts", "platform_impressions"):
                for name, n in value.items():
                    pooled[key][name] = pooled[key].get(name, 0) + n
            elif key == "metric_platforms":
                for metric, platforms in value.items():
                    merged = pooled[key].setdefault(metric, [])
                    merged.extend(p for p in platforms if p not in merged)
            elif key in pooled and isinstance(value, int | float):
                pooled[key] += value
    return _finalize_content(pooled)


def _check_lift(lift: float) -> None:
    if not (1 < lift < math.inf):
        raise ValueError(f"lift must be a finite ratio above 1, got {lift!r}")


def _aggregate_content_rows(rows: list[dict]) -> dict:
    bucket = _blank_content_bucket()
    for row in rows:
        _add_content(bucket, row)
    return bucket


def _by_axis(
    rows: list[dict],
    key_of: Callable[[dict], str | None],
    *,
    valid: Collection[str] | None = None,
) -> tuple[dict, dict[str, dict]]:
    """Aggregate content rows along one learning axis. Returns ``(baseline, buckets)``.

    ``key_of`` maps a row to its value on this axis, or ``None`` when the row does not carry it.
    ``valid``, when given, is a closed vocabulary: rows whose key falls outside it are dropped.
    Pass it only for registry-backed axes (hook bank, tweet-pattern registry).

    Three properties this centralises, each previously restated per axis:

    * **The baseline is per-axis** — rows where ``key_of`` is ``None``. A hook's lift is measured
      against untagged-by-hook rows, a pattern's against untagged-by-pattern rows. These are
      different populations and must not be shared.
    * **A row with a present-but-invalid key belongs to neither** the buckets nor the baseline.
      That is deliberate and pre-existing: the baseline tests tag *presence* while the bucket
      tests *validity*, so an unknown hook id is excluded from both rather than silently
      inflating the population it is being compared against.
    * Buckets are keyed ``<value> -> {"totals", "by_format_platform"}`` with the
      ``f"{fmt}|{platform}"`` composite key, finalized (rates derived) on the way out.
    """
    baseline = _finalize_content(_aggregate_content_rows([r for r in rows if key_of(r) is None]))

    buckets: dict[str, dict] = {}
    for row in rows:
        key = key_of(row)
        if key is None or (valid is not None and key not in valid):
            continue
        fmt = _tag_value(row, "format") or "unknown"
        platform = _row_platform(row)
        fp_key = f"{fmt}|{platform}"

        bucket = buckets.setdefault(
            key, {"totals": _blank_content_bucket(), "by_format_platform": {}}
        )
        bucket["by_format_platform"].setdefault(fp_key, _blank_content_bucket())
        _add_content(bucket["totals"], row)
        _add_content(bucket["by_format_platform"][fp_key], row)

    for data in buckets.values():
        data["totals"] = _finalize_content(data["totals"])
        data["by_format_platform"] = {
            k: _finalize_content(v) for k, v in data["by_format_platform"].items()
        }

    return baseline, buckets


def _tag_value(row: dict, prefix: str) -> str | None:
    tags = row.get("tags") or []
    if not isinstance(tags, list):
        return None
    for tag in tags:
        if isinstance(tag, str) and tag.startswith(f"{prefix}:"):
            return tag.split(":", 1)[1]
    return None
