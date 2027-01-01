"""The outcomes ledger: path resolution, append and read.

Split from outcomes.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from ..append_only import append
from ..paths import _safe_segment
from .schema import RATE_OUTCOME_NAMES

__all__ = [
    "_utc_now_iso",
    "outcomes_path",
    "append_outcome",
    "read_outcomes",
]


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def outcomes_path(content_root: Path, profile: str) -> Path:
    # ``profile`` reaches here straight from --profile; guard it as a bare segment
    # before it is joined (CLAUDE.md tenant boundary).
    return content_root / _safe_segment(profile, "profile") / "outcomes.jsonl"


def append_outcome(
    content_root: Path, profile: str, record: dict, *, now: str | None = None
) -> None:
    """Append one outcome record (timestamped if absent) to ``content/<profile>/outcomes.jsonl``.

    Raises ``ValueError`` if ``record["outcome"]`` is a derived-rate name (see
    ``RATE_OUTCOME_NAMES``) — this is a footgun, not a valid outcome: the ledger
    derives rates itself, and a caller appending one would silently collide with
    that derived key under the same name.
    """
    outcome = record.get("outcome")
    if isinstance(outcome, str) and (outcome in RATE_OUTCOME_NAMES or outcome.endswith("_rate")):
        raise ValueError(
            f"outcome {outcome!r} is a derived rate — append the underlying counts "
            "(e.g. impressions/engagements/clicks, or sent/replies) and let "
            "summarize() derive the rate"
        )
    path = outcomes_path(content_root, profile)
    enriched = dict(record)
    enriched.setdefault("ts", now or _utc_now_iso())
    append(path, json.dumps(enriched, ensure_ascii=False) + "\n", torn="terminate", fsync=False)


def read_outcomes(
    content_root: Path,
    profile: str,
    *,
    since_month: str | None = None,
    since: str | None = None,
) -> list[dict]:
    """All outcome rows for ``profile``, optionally windowed by ``ts``.

    ``since_month`` keeps a single ``YYYY-MM``. ``since`` keeps everything on or after a
    ``YYYY-MM-DD``, which is the finer window a mid-week read needs: on a Wednesday,
    month-to-date is three days early in a month and four weeks late in one, so it
    cannot answer "how is this week going". Both apply when both are given — neither
    silently wins.

    Malformed lines are skipped, matching the ledger reader's robustness.
    """
    path = outcomes_path(content_root, profile)
    if not path.is_file():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = record.get("ts", "")
            if since_month:
                if not isinstance(ts, str) or not ts.startswith(since_month):
                    continue
            if since:
                # ISO-8601 timestamps sort lexicographically, so a prefix compare is a
                # date compare — and an unparseable ts is excluded rather than assumed
                # recent, which is the fail-closed direction for a freshness window.
                if not isinstance(ts, str) or ts[:10] < since:
                    continue
            rows.append(record)
    return rows
