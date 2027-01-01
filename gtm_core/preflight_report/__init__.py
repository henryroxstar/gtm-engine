"""The deterministic preflight — the QC roster as a precondition, not a chore.

Eight gate modules in this repo are pure, stdlib-only and free to run: they open a
CSV, judge it, and return findings. Not one of them was reachable from anything
scheduled. They ran when a human remembered, which — on the evidence this repo has
already written down — is not often enough.

:mod:`gtm_core.preflight` solved exactly this shape for **connector liveness**. Its
docstring records the bill: a 2026-08-11 bulk run spent ~$77 discovering and scoring
500 accounts and delivered **zero contacts**, because two providers were down in ways
knowable in the first ten seconds for nothing. The skill's step 1 said to *note* which
sources were live, and — the sentence this module exists to retire — *"a note is not a
gate, so the run proceeded."*

So the gap was never the concept. It was the roster. ``preflight.py`` gates on
connectors; the content checks gated on nothing. This module is the second half, over
the same idea and deliberately **not** a second parallel "preflight" concept — a rival
notion of the same word would be its own small instance of the defect class the whole
2026-08-27 PRD is about.

Three rules carry it:

**A missing artifact is a skip, not a failure.** A profile with nothing staged is not
broken; it has nothing staged. A daily unit that goes red every morning teaches the
operator to ignore it, and an ignored gate is
:mod:`gtm_core.finding_budget`'s 388-warning failure arriving by a different road.

**ERROR blocks at any count; WARN is graded.** Every warning across every check lands
in one :func:`~gtm_core.finding_budget.budget_verdict`, so the roster as a whole obeys
the readability budget rather than each check obeying it alone and the union being
unreadable anyway. Acknowledgment stays per class (``--ack <rule>``), never a blanket
pass.

**It must stay free.** This module imports no model registry, no ledger, and nothing
that speaks HTTP, and it is the caller's only guarantee that a "precondition" has not
quietly become a paid call. Held open by
``tests/test_preflight_report.py::test_the_preflight_makes_no_network_call_and_resolves_no_model_role``
rather than by this paragraph.

Usage::

    python -m gtm_core.preflight_report --profile <profile>
    python -m gtm_core.preflight_report --profile <profile> --json
    python -m gtm_core.preflight_report --profile <profile> --ack signal-stale

Exit codes: ``0`` clean or nothing staged, ``1`` any ERROR or a blocked WARN tier.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``preflight_report.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.preflight_report import X``
and ``gtm_core.preflight_report.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import csv as csv
import datetime as datetime
import json as json
import sys as sys
from collections import Counter as Counter
from collections.abc import Callable as Callable
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from pathlib import Path as Path

from .. import account_integrity as account_integrity
from .. import email_compliance as email_compliance
from .. import hook_coverage as hook_coverage
from .. import list_fit as list_fit
from .. import merge_hygiene as merge_hygiene
from .. import run_scope as run_scope
from .. import signal_record as signal_record
from .. import suppression as suppression
from ..finding_budget import EXEMPLARS as EXEMPLARS
from ..finding_budget import WARN_BUDGET as WARN_BUDGET
from ..finding_budget import BudgetVerdict as BudgetVerdict
from ..finding_budget import budget_verdict as budget_verdict
from ..finding_budget import group_by_rule as group_by_rule
from ..finding_budget import render_budget as render_budget
from ..paths import resolve_content_root as resolve_content_root
from ..paths import resolve_profiles_root as resolve_profiles_root
from ..prospect_paths import ready_to_load as ready_to_load
from ..prospect_paths import suppression_ledger as suppression_ledger
from ..prospect_readiness import readiness_or_error as readiness_or_error
from ..prospect_readiness import report_path as report_path
from ..refusal_copy import Refusal as Refusal
from ..signal_sources import sources_dir_for as sources_dir_for
from .checks import ROSTER as ROSTER
from .checks import _run_account_integrity as _run_account_integrity
from .checks import _run_email_compliance as _run_email_compliance
from .checks import _run_groundedness as _run_groundedness
from .checks import _run_hook_coverage as _run_hook_coverage
from .checks import _run_list_fit as _run_list_fit
from .checks import _run_merge_hygiene as _run_merge_hygiene
from .checks import _run_signal_record as _run_signal_record
from .checks import _run_suppression as _run_suppression
from .cli import main as main
from .lanes import _LANE_PENDING as _LANE_PENDING
from .lanes import _LANE_SKIPPED as _LANE_SKIPPED
from .lanes import _across_groups as _across_groups
from .lanes import _lane_detail as _lane_detail
from .lanes import _lane_groups as _lane_groups
from .lanes import _minus as _minus
from .model import FAIL as FAIL
from .model import OK as OK
from .model import SKIP as SKIP
from .model import Check as Check
from .model import CheckResult as CheckResult
from .model import _Inputs as _Inputs
from .model import _no_list as _no_list
from .model import _skip as _skip
from .render import ERROR_ENUMERATION_LIMIT as ERROR_ENUMERATION_LIMIT
from .render import preflight_refusal as preflight_refusal
from .render import render as render
from .render import render_errors as render_errors
from .render import write_report as write_report
from .report import PreflightReport as PreflightReport
from .report import _read_rows as _read_rows
from .report import _readiness as _readiness
from .report import _utc_now_iso as _utc_now_iso
from .report import run_preflight as run_preflight

__all__ = [
    "OK",
    "FAIL",
    "SKIP",
    "Check",
    "CheckResult",
    "PreflightReport",
    "ROSTER",
    "run_preflight",
    "render",
    "write_report",
    "main",
]
