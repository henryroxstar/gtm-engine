"""Lane-group helpers shared by the preflight checks.

Split from preflight_report.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from collections import Counter

__all__ = [
    "_minus",
    "_across_groups",
    "_lane_groups",
    "_lane_detail",
    "_LANE_SKIPPED",
    "_LANE_PENDING",
]


# --- the roster ------------------------------------------------------------
#
# Each entry returns errors and warnings as plain "rule: detail" strings, the shape
# `finding_budget.split_rule` already reads, so the aggregate verdict needs no per-check
# special casing.


def _minus(findings: list[str], already: Counter) -> list[str]:
    """``findings`` less what another check already reported, multiset-wise."""
    if not already:
        return list(findings)
    budgeted = Counter(already)
    out: list[str] = []
    for f in findings:
        if budgeted.get(f, 0):
            budgeted[f] -= 1
            continue
        out.append(f)
    return out


def _across_groups(findings: list[str], seen: set[str]) -> list[str]:
    """``findings`` less any this check already emitted for an EARLIER lane group.

    Intra-group multiplicity is kept (the same finding twice in one lane is two real rows);
    only a repeat across groups is dropped, because that is one account being audited once
    per lane it appears in rather than one fact occurring twice. ``seen`` is mutated.
    """
    out = [f for f in findings if f not in seen]
    seen.update(out)
    return out


def _lane_groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """``rows`` partitioned by their ``lane`` column, in file order within each group.

    ``ready-to-load.csv`` is a MIXED-lane file — ``consolidate`` stamps each row with the
    lane the router chose, blank while unrouted — and the gate's rules differ by lane:
    ``audit_rows(..., lane="generic")`` demotes the research-record findings to advisory,
    because a generic body references no research. Until 2026-09-23 this module audited the
    whole file unlaned, so a routed generic row failed the daily unit on ``signal-*`` and
    ``why-now-not-a-signal`` errors the gate itself would have waved through: the P6 defect
    ("a wrapper around a gate becomes part of the gate while inheriting none of its tests")
    one door over. A blank lane is audited unlaned, exactly as before; sorted so it comes
    first and the report order is stable.

    **The column is taken on trust here, and that is deliberate.** The enrollment gate does
    not trust it alone — `account_integrity` calls `_refuse_lane_state_mismatch`, because a
    stale or hand-edited lane must not enrol on an old column's strength. This module is a
    read-only daily report that enrols nothing, so the worst a wrong lane can do is soften
    or harden one morning's advisory tier; the refusal still runs at the door that spends
    money. Re-running the mismatch check here would also re-read `lanes-state.jsonl` on
    every timer fire for a verdict nothing acts on. If this report ever gates an action,
    that trade stops holding and the refusal has to come with it.
    """
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault((r.get("lane") or "").strip().lower(), []).append(r)
    return sorted(groups.items())


def _lane_detail(groups: list[tuple[str, list[dict]]]) -> str:
    return ", ".join(f"{lane or 'unrouted'}={len(rows)}" for lane, rows in groups)


#: The two lanes the router uses to structurally set a row aside rather than route it to a
#: send lane (`gtm_core.lanes.model.LANES`). Neither is a key in `LANE_VERDICTS`, so before
#: this module accounted for them, auditing them here for verdict admission reported EVERY
#: verdict they carried as `verdict-inadmissible` — not because the row is wrong, but
#: because the lookup's default admits nothing for a lane that was never a `LANE_VERDICTS`
#: member. `enrollment_gate._refuse_parked_lanes` and `prospect_readiness._PARKED` already
#: agree these two rows never enrol from THIS list; this module's checks now agree too.
#:
#: `excluded` is a settled decision (blocklist, opt-out, competitor, already-enrolled …), so
#: its findings are dropped the same way a suppressed row is skipped by default elsewhere in
#: this gate — auditing content nothing will ever send is moot. `hold` is a row waiting to
#: be re-routed, so its findings stay visible, but as advisory, non-blocking warnings
#: (`pending`) rather than an ERROR that turns the daily report red for a row this list was
#: never going to send anyway. On a live tenant pool (2026-09-27) these two lanes carried
#: 310 of 331 `verdict-inadmissible` findings plus most of the `signal-*` record errors.
_LANE_SKIPPED = "excluded"

_LANE_PENDING = "hold"
