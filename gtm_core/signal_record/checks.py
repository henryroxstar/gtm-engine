"""Field-level signal-record checks: verdict/relation, quality columns, observed date.

Split from signal_record.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import datetime
import re

from ..merge_hygiene import Finding
from ..merge_hygiene.signal_dates import signal_age_limit
from .schema import SIGNAL_FIT_COLUMN, SIGNAL_VIRALITY_COLUMN, CategoryRelation, Verdict
from .text import _parse_observed

__all__ = [
    "_AGENT_WORD_RE",
    "_check_verdict_and_relation",
    "_check_quality_columns",
    "_check_observed_date",
]


# --- agent homonym -------------------------------------------------------

_AGENT_WORD_RE = re.compile(r"\bagent(?:s|ic)?\b", re.IGNORECASE)

# --- the per-row check ---------------------------------------------------


def _check_verdict_and_relation(row: dict, company: str, out: list[Finding]) -> None:
    verdict = (row.get("verdict") or "").strip().lower()
    if not verdict:
        out.append(
            Finding("block", "verdict", "verdict-missing", "no send/re-angle/drop verdict on file")
        )
    elif verdict not in {Verdict.SEND, Verdict.REANGLE, Verdict.DROP}:
        out.append(Finding("block", "verdict", "verdict-unknown", f"{verdict!r} is not a verdict"))
    elif verdict != Verdict.SEND and not (row.get("verdict_reason") or "").strip():
        out.append(
            Finding(
                "block",
                "verdict",
                "verdict-reason-missing",
                f"verdict {verdict!r} with no reason — the reason is what makes it re-checkable",
            )
        )

    rel = (row.get("category_relation") or "").strip().lower()
    if not rel or rel == CategoryRelation.UNCLEAR:
        out.append(
            Finding(
                "block",
                "category_relation",
                "relation-unresolved",
                f"{company!r} has no resolved relation (prospect/competitor/partner/adjacent)",
            )
        )
    elif rel == CategoryRelation.COMPETITOR:
        out.append(
            Finding(
                "block",
                "category_relation",
                "relation-competitor",
                f"{company!r} is recorded as a competitor — never a cold-pitch target",
            )
        )
    elif rel == CategoryRelation.REGULATOR:
        out.append(
            Finding(
                "block",
                "category_relation",
                "relation-regulator",
                f"{company!r} is a supervisory/standards body — it writes the rules this pitch appeals to; a commercial cold pitch misreads its role",
            )
        )
    elif rel == CategoryRelation.PARTNER:
        out.append(
            Finding(
                "warn",
                "category_relation",
                "relation-partner",
                f"{company!r} is a partner — a cold outbound pitch is the wrong motion",
            )
        )
    elif rel == CategoryRelation.ADJACENT:
        out.append(
            Finding(
                "warn",
                "category_relation",
                "relation-adjacent",
                f"{company!r} ships something neighbouring — say so, or the pitch reads as not having looked",
            )
        )


def _check_quality_columns(row: dict, out: list[Finding]) -> None:
    for col in (SIGNAL_FIT_COLUMN, SIGNAL_VIRALITY_COLUMN):
        if col in row and row[col] is not None and str(row[col]).strip() != "":
            raw_val = row[col]
            rule_name = f"{col.replace('_', '-')}-invalid"
            try:
                val = int(raw_val)
                if not (0 <= val <= 3):
                    out.append(
                        Finding(
                            "block",
                            col,
                            rule_name,
                            f"{raw_val!r} is out of range — must be an integer between 0 and 3",
                        )
                    )
            except (ValueError, TypeError):
                out.append(
                    Finding(
                        "block",
                        col,
                        rule_name,
                        f"{raw_val!r} is not an integer",
                    )
                )


def _check_observed_date(
    row: dict,
    today: datetime.date,
    clause: str,
    why_now: str,
    out: list[Finding],
    signal_age_days: int | None = None,
) -> None:
    observed = _parse_observed(row.get("signal_observed") or "")
    if observed is None:
        out.append(
            Finding(
                "block",
                "signal_observed",
                "signal-observed-missing",
                f"{(row.get('signal_observed') or '')!r} is not an ISO date (YYYY-MM-DD)",
            )
        )
        return
    age = (today - observed).days
    segment = str(row.get("segment") or "unknown").strip().lower()
    raw_type = (
        str(row.get("signal_kind") or row.get("signal_type") or row.get("type") or "")
        .strip()
        .lower()
    )
    if raw_type in ("funding", "event", "structural"):
        kind = raw_type
    elif "raised" in (clause or why_now).lower() or "funding" in (clause or why_now).lower():
        kind = "funding"
    elif any(
        w in (clause or why_now).lower()
        for w in ("partner", "integration", "compliance", "standard", "stack", "regulator")
    ):
        kind = "structural"
    else:
        kind = "event"
    limit = signal_age_days if signal_age_days is not None else signal_age_limit(segment, kind)
    if age < 0:
        out.append(
            Finding(
                "block", "signal_observed", "signal-observed-future", f"{observed} is in the future"
            )
        )
    elif age > limit:
        out.append(
            Finding(
                "block",
                "signal_observed",
                "signal-stale",
                f"observed {observed} — {age} days old, past the {limit}-day limit",
            )
        )
