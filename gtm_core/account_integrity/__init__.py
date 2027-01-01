"""Pre-load account-integrity gate — the checks that sit between "does this row
render" (:mod:`gtm_core.linters.outreach`) and "would sending it embarrass us."

None of the existing gates ask whether the ACCOUNT behind a row is safe to write to.
:func:`gtm_core.merge_hygiene.check_row` already computes a mismatched email domain,
but only as an advisory ``warn`` that nothing downstream re-surfaces before a batch
loads — on 2026-08-12 that let a run ship live with four contacts whose mail domain was
a university's or a non-profit's rather than their employer's on file,
caught only by a human spot-check after the fact. The same run staged 439 of 496
contacts with zero account research behind their opener, reached at least one account
whose CEO had died nine days earlier, and pitched roughly a dozen direct competitors —
none of it flagged anywhere in the pipeline.

Seven check families, all account- or row-level, none of which exists elsewhere:

* ``no-dossier`` (ERROR) — no research behind the Why Now clause in the account's one
  folder (:func:`gtm_core.prospects_consolidate.dossier_folder`); an ambiguous one is named.
* ``domain-mismatch`` (ERROR) — escalates ``check_row``'s advisory
  ``email-domain-mismatch`` finding into a load-time block. This module does not
  re-derive the domain logic; it re-grades the SAME finding at a different moment in
  the pipeline (load time, not consolidation time) so it is never silently generated
  and never read.
* ``stale-artifact-string`` (ERROR) — a disambiguation suffix ("Northwind Parent") that
  leaked from research notes into the live ``company`` merge field.
* ``competitor-direct`` (ERROR) / ``competitor-flag`` (WARN) — the account ships a
  competing/adjacent product, per the profile's own maintained
  ``knowledge/competitors.toml``. Graded **by the tier the profile already recorded**:
  a ``direct`` competitor is a hard stop, everything else stays a WARN a human frames.
  This was one flat WARN until 2026-08-19, when a measurement showed the gate had named
  four direct competitors outright inside a 388-warning block that was acknowledged
  wholesale. The finding was never missed; it was never *read*.
* ``leadership-freshness`` (WARN) — the account's only dossier is the
  ``prospecting-brief`` variant, which by design skips the fresh leadership re-check
  the full dossier runs (see ``account-dossier/SKILL.md`` §"Prospecting brief
  variant"). Not a leadership-change detector; a flag that the check was never
  attempted, so a human knows the blind spot exists.
* ``verdict-*`` / ``signal-*`` / ``relation-*`` (mixed) — the row's **research record**
  (:mod:`gtm_core.signal_record`): source URL, observed date, verbatim evidence, the
  fact's real subject, the agent-homonym classification, and the send/re-angle/drop
  verdict. Owned entirely by that module; this gate owns the *moment* it runs, the same
  arrangement it already has with ``check_row``. A list predating the record columns
  produces one file-level finding, never one per row.

Fail-closed like the rest of the gate family: an account with no dossier, an
unverifiable domain claim, or no competitor list to check against is a finding or a
skipped check, never assumed-fine.

**Output is budgeted** (:mod:`gtm_core.finding_budget`). Past ~15 unacknowledged
warnings the WARN tier stops enumerating, reports each class as a rate with exemplars,
and blocks. "Needs one explicit operator acknowledgment" is a real instruction at ten
findings and a fiction at 388; a gate whose output cannot be read has the same effect
as a gate that never ran, which is what happened here.

Deliberately NOT here: copy/voice quality (``outreach_pack_linter``), merge-tag
mechanics (``merge_render_linter``), list-level targeting (``gtm_core.list_fit``),
or legal/compliance (``gtm_core.email_compliance``). Those have owners. This module
owns *is the account itself safe to write to*.

PRD-101 PI-R4.1 Batch 6.5: the pre-split ``account_integrity.py`` monolith became this
package; every name it exposed is re-exported here, so
``from gtm_core.account_integrity import X`` and ``python -m gtm_core.account_integrity``
are unchanged.
"""

from __future__ import annotations

from ..account_relation_gate import check_row_relation as check_row_relation
from ..account_relation_gate import parse_relation_ack as parse_relation_ack
from ..account_relation_load import load_index as load_relation_index
from ..account_relation_record import record_relation_overrides as record_relation_overrides

# The competitor index and the registrable-stem helper live in `competitor_index` (moved
# 2026-09-21, when matching grew to every identity an entry declares); re-exported here so
# `from gtm_core.account_integrity import load_competitors` keeps working.
from ..competitor_index import DIRECT_TIER as DIRECT_TIER
from ..competitor_index import CompetitorHit as CompetitorHit
from ..competitor_index import _registrable_stem as _registrable_stem
from ..competitor_index import competitor_match as competitor_match
from ..competitor_index import load_competitors as load_competitors
from ..enrollment_gate import _refuse_ambiguous_lane as _refuse_ambiguous_lane
from ..enrollment_gate import _refuse_lane_state_mismatch as _refuse_lane_state_mismatch
from ..enrollment_gate import check_account_status as check_account_status
from ..enrollment_gate import check_enrollment_lanes as check_enrollment_lanes
from ..finding_budget import WARN_BUDGET as WARN_BUDGET
from ..finding_budget import budget_verdict as budget_verdict
from ..finding_budget import render_budget as render_budget
from ..merge_hygiene import check_row as check_row
from ..merge_hygiene.signal_dates import signal_recency_score as signal_recency_score
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_content_root as resolve_content_root
from ..paths import resolve_profiles_root as resolve_profiles_root
from ..prospects_consolidate import DOSSIER_GLOB_BRIEF as DOSSIER_GLOB_BRIEF
from ..prospects_consolidate import DOSSIER_GLOB_FULL as DOSSIER_GLOB_FULL
from ..prospects_consolidate import DOSSIER_GLOB_ONEPAGER as DOSSIER_GLOB_ONEPAGER
from ..prospects_consolidate import dossier_folder as dossier_folder
from ..signal_quality import derive_signal_quality_tier as derive_signal_quality_tier
from ..signal_quality import is_cxo as is_cxo
from ..signal_quality import load_signal_quality_config as load_signal_quality_config
from ..signal_record import audit_records as audit_records
from ..signal_sources import sources_dir_for as sources_dir_for
from ..suppression import load_suppression_index as load_suppression_index
from ..verdict_refusals import flag_refusal as flag_refusal
from ..verdict_refusals import inadmissible_findings as inadmissible_findings
from ..verdict_refusals import pass_line as pass_line
from ..verdict_refusals import read_list as read_list
from ..verdict_refusals import refused_lines as refused_lines
from ..verdict_refusals import write_kept as write_kept
from ..verdict_refusals import write_refused as write_refused
from .audit import _audit_row_issues as _audit_row_issues
from .audit import _competitor_finding as _competitor_finding
from .audit import audit_rows as audit_rows
from .cli import SIGNAL_AGE_DAYS_MAX as SIGNAL_AGE_DAYS_MAX
from .cli import _signal_age_days as _signal_age_days
from .cli import main as main
from .cli import render as render
from .copy_checks import stale_artifact_string as stale_artifact_string
from .copy_checks import why_now_not_a_signal as why_now_not_a_signal
from .domains import DomainIssue as DomainIssue
from .domains import _domains_aliased as _domains_aliased
from .domains import domain_issue as domain_issue
from .domains import load_domain_aliases as load_domain_aliases
from .dossier import DossierDepth as DossierDepth
from .dossier import classify_dossier_folder as classify_dossier_folder
from .dossier import dossier_depth as dossier_depth
from .model import _JUDGE_MAY_REMOVE_LANES as _JUDGE_MAY_REMOVE_LANES
from .model import _ROW_LEVEL_RULES as _ROW_LEVEL_RULES
from .model import GENERIC_LANE_ADVISORY as GENERIC_LANE_ADVISORY
from .model import GENERIC_LANE_STAYS_ERROR as GENERIC_LANE_STAYS_ERROR
from .model import LANE_VERDICTS as LANE_VERDICTS
from .model import AccountAudit as AccountAudit
from .model import VerdictFilterStats as VerdictFilterStats
from .verdicts import _demote_generic_lane_findings as _demote_generic_lane_findings
from .verdicts import _is_generic_advisory as _is_generic_advisory
from .verdicts import _triage_signal_row as _triage_signal_row
from .verdicts import demote_generic_advisory as demote_generic_advisory
from .verdicts import filter_by_verdict as filter_by_verdict

__all__ = [
    "DossierDepth",
    "DomainIssue",
    "CompetitorHit",
    "DIRECT_TIER",
    "AccountAudit",
    "VerdictFilterStats",
    "_refuse_ambiguous_lane",
    "dossier_depth",
    "domain_issue",
    "stale_artifact_string",
    "load_competitors",
    "competitor_match",
    "filter_by_verdict",
    "audit_rows",
    "render",
    "main",
]
