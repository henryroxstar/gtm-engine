"""Outcome summarization buckets.

Split from outcomes.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from .schema import (
    ATTEMPT_OUTCOMES,
    CONTENT_CLICK_OUTCOMES,
    CONTENT_ENGAGEMENT_OUTCOMES,
    IMPRESSION_OUTCOMES,
    MEETING_OUTCOMES,
    REPLY_OUTCOMES,
)

__all__ = [
    "_blank_bucket",
    "_add",
    "_finalize",
    "summarize",
]


def _blank_bucket() -> dict:
    return {
        "counts": {},
        "sent": 0,
        "replies": 0,
        "meetings": 0,
        # content-performance counters (§5.4)
        "impressions": 0,
        "content_engagements": 0,
        "clicks": 0,
    }


def _add(bucket: dict, outcome: str, value: float) -> None:
    bucket["counts"][outcome] = bucket["counts"].get(outcome, 0) + value
    if outcome in ATTEMPT_OUTCOMES:
        bucket["sent"] += value
    if outcome in REPLY_OUTCOMES:
        bucket["replies"] += value
    if outcome in MEETING_OUTCOMES:
        bucket["meetings"] += value
    if outcome in IMPRESSION_OUTCOMES:
        bucket["impressions"] += value
    if outcome in CONTENT_ENGAGEMENT_OUTCOMES:
        bucket["content_engagements"] += value
    if outcome in CONTENT_CLICK_OUTCOMES:
        bucket["clicks"] += value


def _finalize(bucket: dict) -> dict:
    sent = bucket["sent"]
    bucket["reply_rate"] = round(bucket["replies"] / sent, 4) if sent else None
    bucket["meeting_rate"] = round(bucket["meetings"] / sent, 4) if sent else None
    # Content rates share the shape but not the denominator: impressions, not sends. ``None`` when
    # there is no denominator, exactly like the outreach rates — a tag with engagements but no
    # impression row is genuinely unrateable, and must not silently read as 0%.
    impressions = bucket["impressions"]
    bucket["engagement_rate"] = (
        round(bucket["content_engagements"] / impressions, 4) if impressions else None
    )
    bucket["click_rate"] = round(bucket["clicks"] / impressions, 4) if impressions else None
    return bucket


def summarize(rows: list[dict]) -> dict:
    """Aggregate outcome rows by channel and by tag, with reply/meeting rates where a ``sent``
    denominator exists. ``by_tag`` is the learning axis — it answers "which angle/persona wins?"."""
    by_channel: dict[str, dict] = {}
    by_tag: dict[str, dict] = {}
    totals = _blank_bucket()

    for r in rows:
        outcome = str(r.get("outcome", "")).strip().lower()
        if not outcome:
            continue
        try:
            value = float(r.get("value", 1) or 0)
        except (TypeError, ValueError):
            value = 1.0
        channel = str(r.get("channel", "unknown")).strip().lower() or "unknown"

        _add(totals, outcome, value)
        _add(by_channel.setdefault(channel, _blank_bucket()), outcome, value)
        tags = r.get("tags") or []
        if isinstance(tags, list):
            for tag in tags:
                _add(by_tag.setdefault(str(tag), _blank_bucket()), outcome, value)

    return {
        "totals": _finalize(totals),
        "by_channel": {k: _finalize(v) for k, v in sorted(by_channel.items())},
        "by_tag": {k: _finalize(v) for k, v in sorted(by_tag.items())},
    }
