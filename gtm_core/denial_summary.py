"""One shape for the denial summary, whichever store holds the rows (PRD-089, PRD-112).

``Ledgers.denials_summary`` reads ``denials.jsonl`` and ``runtime_state_sql.summarize_denials`` reads
``workspace_denial_events``. Each normalises its own rows into the same record keys, then both bucket
them here, so the two stores cannot answer the same question differently.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

#: What one ``recent`` entry carries.
RECENT_KEYS = ("ts", "tool", "decision", "outcome", "source", "reason", "detail")


def reason_code(reason: object, outcome: object) -> str | None:
    """``reason`` when it says more than the outcome does, else ``None``.

    The single store writes ``reason or outcome or 'denied'`` into one column, so a value equal to
    the outcome is a placeholder and not a reason code. The same rule applies to the file rows.
    """
    if isinstance(reason, str) and reason and reason != str(outcome or "denied"):
        return reason
    return None


def _count(bucket: dict, key: str) -> None:
    bucket[key] = bucket.get(key, 0) + 1


def summarize(profile: str, days: int, recent: int, records: Iterable[Mapping]) -> dict:
    """Bucket normalised denial records. ``reason`` must already have been through
    :func:`reason_code`. ``would_deny`` shadow rows are counted apart and never reach the real
    totals or ``recent`` (OF-T18)."""
    out: dict = {
        "profile": profile,
        "days": days,
        "total": 0,
        "by_tool": {},
        "by_decision": {},
        "by_outcome": {},
        "by_source": {},
        "by_reason": {},
        "recent": [],
        "would_deny_total": 0,
        "would_deny_by_tool": {},
        "would_deny_by_reason": {},
    }
    rows: list[Mapping] = []
    for rec in records:
        if rec.get("decision") == "would_deny":
            out["would_deny_total"] += 1
            _count(out["would_deny_by_tool"], str(rec.get("tool", "unknown")))
            if rec.get("reason"):
                _count(out["would_deny_by_reason"], str(rec["reason"]))
            continue
        rows.append(rec)
        for field in ("tool", "decision", "outcome"):
            _count(out[f"by_{field}"], str(rec.get(field, "unknown")))
        _count(out["by_source"], str(rec.get("source") or "unknown"))
        if rec.get("reason"):
            _count(out["by_reason"], str(rec["reason"]))
    out["total"] = len(rows)
    out["recent"] = (
        [{k: rec.get(k) for k in RECENT_KEYS} for rec in rows[-recent:]] if recent > 0 else []
    )
    return out
