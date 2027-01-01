"""PreflightReport aggregation and the run_preflight driver.

Split from preflight_report.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import csv
import datetime
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..finding_budget import (
    WARN_BUDGET,
    BudgetVerdict,
    budget_verdict,
    group_by_rule,
)
from ..paths import resolve_content_root, resolve_profiles_root
from ..prospect_paths import ready_to_load
from ..prospect_readiness import readiness_or_error
from .checks import ROSTER
from .lanes import _lane_groups
from .model import FAIL, OK, SKIP, CheckResult, _Inputs

__all__ = [
    "PreflightReport",
    "_utc_now_iso",
    "_read_rows",
    "run_preflight",
    "_readiness",
]


# --- the report ------------------------------------------------------------


@dataclass
class PreflightReport:
    profile: str
    ran_at: str
    csv_path: str
    rows: int
    checks: list[CheckResult] = field(default_factory=list)
    acked: tuple[str, ...] = ()
    budget: int = WARN_BUDGET
    #: Every send-list row's fate under the enrollment gate's rules (PS15,
    #: :mod:`gtm_core.prospect_readiness`). ``None`` when no list is staged; ``{"error": …}``
    #: when it could not be computed. Observation only — it does not change ``failed``.
    readiness: dict | None = None

    @property
    def errors(self) -> list[str]:
        return [e for c in self.checks for e in c.errors]

    @property
    def warnings(self) -> list[str]:
        return [w for c in self.checks for w in c.warnings]

    @property
    def verdict(self) -> BudgetVerdict:
        """One budget over the whole roster.

        Grading each check separately would let eight individually-legible walls add up
        to one illegible one — the union is what a human actually reads.
        """
        denominators: dict[str, int] = {}
        for c in self.checks:
            denominators.update(c.denominators)
        return budget_verdict(
            self.warnings,
            self.rows,
            denominators=denominators,
            acked=self.acked,
            budget=self.budget,
        )

    @property
    def failed(self) -> bool:
        return bool(self.errors) or self.verdict.blocked

    @property
    def exit_code(self) -> int:
        return 1 if self.failed else 0

    def counts(self) -> dict[str, int]:
        out = {OK: 0, FAIL: 0, SKIP: 0}
        for c in self.checks:
            out[c.status] = out.get(c.status, 0) + 1
        return out

    def to_dict(self) -> dict:
        v = self.verdict
        return {
            "profile": self.profile,
            "ran_at": self.ran_at,
            "csv": self.csv_path,
            "rows": self.rows,
            "verdict": "fail" if self.failed else "pass",
            "counts": self.counts(),
            "error_total": len(self.errors),
            # Classes, so the cockpit can answer "what failed last night" without
            # reading 2000 lines. The full list stays for anything that wants it.
            "error_classes": [
                {"rule": rule, "count": len(details)}
                for rule, details in sorted(
                    group_by_rule(self.errors).items(), key=lambda kv: (-len(kv[1]), kv[0])
                )
            ],
            "errors": self.errors,
            "warn_total": v.total,
            "warn_unacked": v.unacked,
            "warn_blocked": v.blocked,
            "warn_classes": [
                {"rule": c.rule, "count": c.count, "denominator": c.denominator, "acked": c.acked}
                for c in v.classes
            ],
            "acked": list(self.acked),
            "checks": [c.to_dict() for c in self.checks],
            "readiness": self.readiness,
        }


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).replace(microsecond=0).isoformat()


def _read_rows(path: Path) -> tuple[list[dict] | None, list[str]]:
    if not path.is_file():
        return None, []
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        names = list(reader.fieldnames or [])
        return list(reader), names


def run_preflight(
    profile: str,
    *,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
    acked: tuple[str, ...] = (),
    budget: int = WARN_BUDGET,
    as_of: datetime.date | None = None,
    product: str | None = None,
) -> PreflightReport:
    """Run the whole deterministic roster for one profile. Never raises on a check."""
    croot = content_root if content_root is not None else resolve_content_root()
    proot = profiles_root if profiles_root is not None else resolve_profiles_root()
    csv_path = ready_to_load(profile, croot)
    rows, fieldnames = _read_rows(csv_path)
    inputs = _Inputs(
        profile=profile,
        content_root=croot,
        profiles_root=proot,
        as_of=as_of or datetime.date.today(),
        csv_path=csv_path,
        rows=rows,
        fieldnames=fieldnames,
        acked=acked,
        budget=budget,
        product=product,
    )
    results: list[CheckResult] = []
    for check in ROSTER:
        try:
            result = check.run(inputs)
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the rest
            result = CheckResult(
                name=check.name,
                status=FAIL,
                detail=f"check raised {type(exc).__name__}",
                errors=[f"preflight-check-crashed: {check.name} — {exc}"],
            )
        if check.name == "signal_record":
            # Hand the record tier forward so `account_integrity`, which computes it
            # again internally, does not report it a second time. ROSTER order is what
            # makes this work, and `test_signal_record_precedes_account_integrity`
            # is what keeps that order from being reshuffled by accident.
            inputs.record_seen = Counter(result.errors) + Counter(result.warnings)
        results.append(result)
    return PreflightReport(
        profile=profile,
        ran_at=_utc_now_iso(),
        csv_path=str(csv_path),
        rows=len(rows or []),
        checks=results,
        acked=acked,
        budget=budget,
        readiness=_readiness(inputs),
    )


def _readiness(i: _Inputs) -> dict | None:
    """The send list's fates under the gate's rules (PS15), or the recorded reason they could
    not be found. ``None`` only when no list is staged."""
    if i.rows is None:
        return None
    return readiness_or_error(
        i.profile,
        i.rows,
        i.fieldnames,
        _lane_groups(i.rows),
        content_root=i.content_root,
        profiles_root=i.profiles_root,
        acked=i.acked,
        budget=i.budget,
        as_of=i.as_of,
    )
