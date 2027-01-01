"""Verdict filtering: lane admission, the calibrated-judge drop, and CxO signal triage.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (the verdict-filter
half of the audit section, incl. the generic-lane demotion).
"""

from __future__ import annotations

import datetime
import os
import sys
from typing import Any

from ..merge_hygiene.signal_dates import signal_recency_score
from ..signal_quality import derive_signal_quality_tier, is_cxo, load_signal_quality_config
from .model import (
    _JUDGE_MAY_REMOVE_LANES,
    GENERIC_LANE_ADVISORY,
    LANE_VERDICTS,
    AccountAudit,
    VerdictFilterStats,
)

__all__ = [
    "_demote_generic_lane_findings",
    "_is_generic_advisory",
    "_triage_signal_row",
    "demote_generic_advisory",
    "filter_by_verdict",
]


def _is_generic_advisory(rule: str) -> bool:
    return rule in GENERIC_LANE_ADVISORY


def _triage_signal_row(
    r: dict,
    recency: float,
    config: Any,
    gate_enabled: bool,
    stats: VerdictFilterStats,
) -> bool:
    """Triage a single row in a signal-enabled lane.

    Returns True if row is kept, False if dropped.
    """
    title = r.get("title", "")
    fit_val = r.get("signal_fit")
    has_fit = fit_val is not None and str(fit_val).strip() != ""
    vir_raw = r.get("signal_virality")
    virality_val = vir_raw if vir_raw is not None and str(vir_raw).strip() != "" else 1

    if is_cxo(title):
        if not has_fit:
            if gate_enabled:
                stats.cxo_unverified += 1
                refused_r = dict(r)
                refused_r["refusal_reason"] = "cxo-signal-quality-unverified"
                r["refusal_reason"] = "cxo-signal-quality-unverified"
                stats.refused_rows.append(refused_r)
                return False
            print(
                f"ADVISORY [gate disabled]: CxO {r.get('email') or r.get('company')} "
                f"has unverified signal quality",
                file=sys.stderr,
            )
            return True

        assert fit_val is not None  # the has_fit check above refused a missing fit
        tier = derive_signal_quality_tier(recency, fit_val, virality_val, config=config)
        if tier > 2:
            if gate_enabled:
                stats.cxo_dropped += 1
                refused_r = dict(r)
                refused_r["refusal_reason"] = f"cxo-signal-quality-low (Signal Tier {tier})"
                r["refusal_reason"] = f"cxo-signal-quality-low (Signal Tier {tier})"
                stats.refused_rows.append(refused_r)
                return False
            print(
                f"ADVISORY [gate disabled]: CxO {r.get('email') or r.get('company')} "
                f"has Tier {tier} signal",
                file=sys.stderr,
            )
        r["signal_quality_tier"] = str(tier)
        r["signal_recency_score"] = f"{recency:.2f}"
        return True

    if "signal_fit" in r or has_fit:
        if not has_fit:
            if gate_enabled:
                stats.tier4_dropped += 1
                refused_r = dict(r)
                refused_r["refusal_reason"] = "signal-quality-unverified"
                r["refusal_reason"] = "signal-quality-unverified"
                stats.refused_rows.append(refused_r)
                return False
            print(
                f"ADVISORY [gate disabled]: Recipient {r.get('email') or r.get('company')} "
                f"has unverified signal quality",
                file=sys.stderr,
            )
            return True

        assert fit_val is not None  # the has_fit check above refused a missing fit
        tier = derive_signal_quality_tier(recency, fit_val, virality_val, config=config)
        if tier == 4:
            if gate_enabled:
                stats.tier4_dropped += 1
                refused_r = dict(r)
                refused_r["refusal_reason"] = "signal-quality-tier4-prohibited"
                r["refusal_reason"] = "signal-quality-tier4-prohibited"
                stats.refused_rows.append(refused_r)
                return False
            print(
                f"ADVISORY [gate disabled]: Recipient {r.get('email') or r.get('company')} "
                f"has prohibited Tier 4 signal",
                file=sys.stderr,
            )
        r["signal_quality_tier"] = str(tier)
        r["signal_recency_score"] = f"{recency:.2f}"
    return True


def filter_by_verdict(
    rows: list[dict],
    want: str,
    *,
    lane: str = "",
    profile: str = "",
    as_of: datetime.date | None = None,
    signal_age_days: int | None = None,
) -> tuple[list[dict], VerdictFilterStats]:
    """Keep only rows whose researcher ``verdict`` may enrol in ``lane`` (``want`` alone when
    no lane is named — today's behaviour, unchanged), then apply the calibrated-judge-may-
    remove rule: a CALIBRATED judge's ``drop`` removes a row from the signal lane; an
    uncalibrated one is a ranking signal, reported and not obeyed. Outside the signal lane
    a judge ``drop`` is always advisory (see ``_JUDGE_MAY_REMOVE_LANES``). One
    implementation, so ``main()`` and any other caller (the status dashboard) cannot
    report two different counts for the same list.

    Enforces the Hard CxO Gate and Signal Quality Triage:
    - In generic lane (or unlaned), signal quality check is skipped.
    - In signal/personalised lanes: CxOs require Tier <= 2 signal quality.
    - Non-CxOs require Tier <= 3 (Tier 4 is prohibited).
    - When GTM_CXO_SIGNAL_GATE_ENABLED=false (kill switch), rows are not dropped.
    """
    want = want.strip().lower()
    lane = lane.strip().lower()
    if lane not in LANE_VERDICTS:
        raise ValueError(
            f"unknown lane {lane!r}; expected one of {sorted(k for k in LANE_VERDICTS if k)}"
        )
    wanted = LANE_VERDICTS[lane] if lane else frozenset({want})
    judge_may_remove = lane in _JUDGE_MAY_REMOVE_LANES
    gate_enabled = os.getenv("GTM_CXO_SIGNAL_GATE_ENABLED", "true").lower() != "false"
    is_signal_lane = lane in ("personalised", "signal")
    config = load_signal_quality_config(profile) if profile else None

    stats = VerdictFilterStats(total=len(rows))
    kept: list[dict] = []
    for r in rows:
        if (r.get("verdict") or "").strip().lower() not in wanted:
            continue
        if (r.get("judge_verdict") or "").strip().lower() == "drop":
            if judge_may_remove and (r.get("judge_calibrated") or "").strip().lower() == "true":
                stats.judge_dropped += 1
                continue
            stats.judge_advisory += 1

        fit_val = r.get("signal_fit")
        has_fit = fit_val is not None and str(fit_val).strip() != ""
        recency = signal_recency_score(
            r.get("signal_observed"),
            as_of=as_of,
            why_now=r.get("why_now"),
            max_age_days=signal_age_days,
        )

        why_now = r.get("why_now") or ""
        obs = r.get("signal_observed")
        ak = str(r.get("signal_agent_kind") or "").lower().strip()
        has_signal_fields = bool(why_now or obs or has_fit or ak)

        if is_signal_lane and has_signal_fields:
            if not _triage_signal_row(r, recency, config, gate_enabled, stats):
                continue

        kept.append(r)
    stats.kept = len(kept)
    return kept, stats
    return kept, stats


def demote_generic_advisory(errors: list[str]) -> tuple[list[str], list[str]]:
    """``(errors kept, aggregate warnings)`` — the GENERIC-lane demotion as a pure function.

    Shared with :mod:`gtm_core.preflight_report`, which audits the same rows a day earlier
    and must apply the same rule to the same lane, or the daily unit fails on findings the
    gate would wave through. One implementation, so the two cannot drift.
    """
    keep: list[str] = []
    demoted: dict[str, int] = {}
    for line in errors:
        rule = line.split(":", 1)[0].strip()
        if _is_generic_advisory(rule):
            demoted[rule] = demoted.get(rule, 0) + 1
        else:
            keep.append(line)
    warnings = [
        f"{rule}: {n} finding(s) — advisory in the GENERIC lane, whose body references "
        f"no research; a personalised send would still block on them"
        for rule, n in sorted(demoted.items())
    ]
    return keep, warnings


def _demote_generic_lane_findings(a: AccountAudit, lane: str) -> None:
    """Generic lane only: each advisory class becomes ONE aggregate warning.
    Per row they would saturate the WARN budget on exactly the lists the lane
    exists for (300+ un-researched rows) — the same reason ``leadership-freshness``
    aggregates below. Every other lane is returned untouched.
    """
    if lane.strip().lower() != "generic":
        return
    a.errors, demoted = demote_generic_advisory(a.errors)
    a.warnings.extend(demoted)
    # Every advisory-class line now in the WARN tier, whichever tier it was born in: the
    # demoted aggregates above, and a class `check_row` emits as a WARN natively
    # (`agent-kind-unused` — 34 of 449 rows on the 2026-09-24 generic batch, the one class
    # the first cut of this missed).
    rules = {line.split(":", 1)[0].strip() for line in a.warnings}
    a.advisory = tuple(sorted(rule for rule in rules if _is_generic_advisory(rule)))
