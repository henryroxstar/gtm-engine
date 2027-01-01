"""Rendering and persistence of preflight results: error enumeration, refusal copy, report write.

Split from preflight_report.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..finding_budget import (
    EXEMPLARS,
    group_by_rule,
    render_budget,
)
from ..paths import resolve_content_root
from ..prospect_readiness import report_path
from ..refusal_copy import Refusal
from .model import FAIL, OK, SKIP
from .report import PreflightReport

__all__ = [
    "ERROR_ENUMERATION_LIMIT",
    "render_errors",
    "preflight_refusal",
    "render",
    "write_report",
]


#: Errors are never acknowledged away, but past this many they stop being readable and
#: start being scenery. Measured, not guessed: the first real run of this module against
#: one live profile emitted **2283** of them — the WARN tier's 388-warning collapse
#: (:mod:`gtm_core.finding_budget`) reproduced one tier up, by a gate written to prevent
#: exactly that. Blocking is unaffected; only the printing changes.
ERROR_ENUMERATION_LIMIT = 20


def render_errors(errors: list[str], *, limit: int = ERROR_ENUMERATION_LIMIT) -> str:
    """Render the ERROR tier: enumerate while short, class rates plus exemplars past it.

    Deliberately *not* :func:`~gtm_core.finding_budget.budget_verdict`. That grades a
    tier against a budget and lets ``--ack`` buy headroom, which is right for WARN and
    wrong here — an ERROR blocks at any count and cannot be accepted for a run. What
    carries over is only the readability rule, and the rule is about the reader.
    """
    if not errors:
        return ""
    if len(errors) <= limit:
        return "\n".join(
            [f"  ERRORS — {len(errors)}, blocking at any count:", ""] + [f"    {e}" for e in errors]
        )
    grouped = group_by_rule(errors)
    lines = [
        f"  ERRORS — {len(errors)} across {len(grouped)} class(es), blocking at any count.",
        f"  Enumeration suppressed past {limit}; rates and exemplars only. These cannot "
        f"be acknowledged — fix the class or the rows do not send.",
        "",
    ]
    for rule, details in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        lines.append(f"    {rule}: {len(details)}")
        for ex in details[:EXEMPLARS]:
            lines.append(f"        e.g. {ex}")
        if len(details) > EXEMPLARS:
            lines.append(f"        ... +{len(details) - EXEMPLARS} more in this class")
    return "\n".join(lines)


def preflight_refusal(report: PreflightReport) -> Refusal | None:
    counts = report.counts()
    is_blocked = False
    if report.verdict and getattr(report.verdict, "budget", None) is not None:
        try:
            is_blocked = bool(report.verdict.blocked)
        except (TypeError, ValueError):
            is_blocked = False
    if not (report.errors or counts[FAIL] > 0 or is_blocked):
        return None
    err_count = len(report.errors) if report.errors else counts[FAIL]
    return Refusal(
        what="I stopped before sending",
        why=f"{err_count} check(s) need attention",
        next_step="review the findings below to fix them",
        alternative=None,
        cost="Nothing was spent.",
        technical=f"{counts[FAIL]} failing checks, {len(report.errors)} errors across {report.rows} staged row(s)",
    )


def render(report: PreflightReport) -> str:
    counts = report.counts()
    summary: list[str] = []
    refusal = preflight_refusal(report)
    if refusal:
        summary = [refusal.render(), ""]
    lines = [
        *summary,
        f"preflight — {report.profile} — {report.ran_at}",
        f"  {counts[OK]} pass, {counts[FAIL]} fail, {counts[SKIP]} skip "
        f"over {report.rows} staged row(s)",
        "",
    ]
    for c in report.checks:
        mark = {OK: "ok  ", FAIL: "FAIL", SKIP: "skip"}[c.status]
        lines.append(f"  [{mark}] {c.name}: {c.detail}")
    errs = render_errors(report.errors)
    if errs:
        lines += ["", errs]
    warn = render_budget(report.verdict, unit="row")
    if warn:
        lines += ["", warn]
    if not report.errors and not warn:
        lines += ["", "  no findings."]
    return "\n".join(lines)


def write_report(report: PreflightReport, *, content_root: Path | None = None) -> Path:
    """Write the report under the resolved content root, and nowhere else.

    Two files: a dated one for the record, and ``latest.json`` so the cockpit brain can
    answer *"what failed last night"* from state rather than from the operator narrating
    it. Plain writes — this module never touches the cost ledger, by construction.
    """
    croot = content_root if content_root is not None else resolve_content_root()
    # One spelling of the path, shared with the reader (`prospect_readiness.load_readiness`).
    latest = report_path(report.profile, croot)
    out_dir = latest.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report.to_dict(), indent=2) + "\n"
    day = report.ran_at[:10]
    dated = out_dir / f"report-{day}.json"
    dated.write_text(payload, encoding="utf-8")
    latest.write_text(payload, encoding="utf-8")
    return dated
