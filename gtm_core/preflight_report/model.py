"""Preflight check model: status constants, CheckResult/Check/_Inputs dataclasses.

Split from preflight_report.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import datetime
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "OK",
    "FAIL",
    "SKIP",
    "CheckResult",
    "Check",
    "_Inputs",
    "_skip",
    "_no_list",
]


OK = "ok"

FAIL = "fail"

SKIP = "skip"


@dataclass
class CheckResult:
    """One roster entry's verdict.

    ``status`` is deliberately three-valued. Collapsing ``skip`` into ``pass`` would
    let "the roster is green" mean "the roster ran nothing", which is the exact
    ambiguity that lets an inert gate look healthy for months.
    """

    name: str
    status: str
    detail: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Population this check examined, per rule name, for the budget's rates.
    denominators: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class Check:
    """A roster entry: a name, the module it lives in, and how to run it.

    ``module`` is carried explicitly so the no-network test can walk each roster
    module's own imports. A check that reaches a model one hop away is still a check
    that reaches a model.
    """

    name: str
    module: str
    run: Callable[[_Inputs], CheckResult]


@dataclass
class _Inputs:
    """Everything the roster may read, resolved once and shared.

    ``rows`` is ``None`` when no list is staged — distinct from ``[]``, which is a
    staged list that happens to be empty. Only the first is a skip.
    """

    profile: str
    content_root: Path
    profiles_root: Path
    as_of: datetime.date
    csv_path: Path
    rows: list[dict] | None
    fieldnames: list[str]
    acked: tuple[str, ...]
    budget: int
    #: Findings ``signal_record`` has already reported, as a multiset.
    #: ``account_integrity.audit_rows`` calls ``audit_records`` internally, so without
    #: this the whole record tier is counted twice — the first run of this module against
    #: one live profile reported 972 ``verdict-missing`` errors over 508 rows. Multiset, not a
    #: set: a CSV genuinely carrying the same person twice is a finding, not a duplicate.
    record_seen: Counter = field(default_factory=Counter)
    #: The product this run is for, or ``None``. Once the profile has a second product a check that
    #: reads a product-scoped file refuses without it (``run_scope``); it is never a skip.
    product: str | None = None


def _skip(name: str, why: str) -> CheckResult:
    return CheckResult(name=name, status=SKIP, detail=why)


def _no_list(name: str, i: _Inputs) -> CheckResult:
    return _skip(name, f"nothing staged at {i.csv_path}")
