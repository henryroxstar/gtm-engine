"""Email eval calibration — golden-set sampling, judge validation statistics, rule
lifecycle audit, and outcome reconciliation (PRD 2026-08-19-email-eval-calibration.md).

Four phases, one module, because they are one workflow read at different points in time
rather than four independent concerns:

* **P0** (:func:`sample_golden_set`, :func:`render_labeling_sheet`, label file I/O,
  :func:`seal_holdout`) — build the operator's ~2-hour labeling session: 80 real rendered
  emails (stratified, via the same round-robin sampler :mod:`gtm_core.adjudication` uses)
  plus ~20 fault-injected ones drawn from the mutation-suite catalogue, shown BLIND (no
  linter verdict, no injection flag), labeled binary, sealed into a class-balanced holdout.
* **P1** (:func:`confusion`, :func:`cohens_kappa`, :func:`flip_rate`,
  :func:`judge_meets_bar`) — validate a judge's predictions against the sealed holdout, and
  separately score the deterministic rule fleet as a baseline classifier on the SAME
  holdout, so the question "is the judge worth its cost" has an actual comparison behind it
  rather than being asserted.
* **P2** (:func:`rule_lifecycle_report`) — turn fire-rate (from persisted
  ``merge_render_linter --json`` QA records) and human evidence (from labels on the
  fault-injected stratum) into a keep / recalibrate / delete-candidate / no-control verdict
  per rule — the admission test every future rule 44+ must also pass.
* **P3** (:func:`reconcile_outcomes`) — once sends exist, join judge verdicts to reply
  outcomes and ask whether taste actually predicts reply. Guarded by a minimum-event floor
  per stratum (§3.6): below it, one reply could flip a label, so taste stays authoritative.

**Deliberately render-agnostic**, mirroring :mod:`gtm_core.adjudication`'s own precedent:
this module never renders a spec against a CSV itself, and operates on already-rendered
``{email, subject, body, context}`` dicts a caller supplies. This is a per-module design
choice, not a hard layering rule — :mod:`gtm_core.cells` already imports
``seat_of`` from :mod:`gtm_core.linters.outreach`, so the
dashboard's seat resolution can never drift from the persona-lead gate's. The render step
this module deliberately omits follows that exact precedent instead: see
:mod:`gtm_core.build_eval_sheet`, which imports ``render``/``parse_spec`` from the same package
the same way ``cells.py`` imports ``seat_of``, resolves a profile's live sequences via
:func:`gtm_core.cells.load_cell_map`, draws the fault-injection stratum from its own
real-data mutation catalog, and calls this module's :func:`sample_golden_set` /
:func:`build_golden_row` / :func:`render_labeling_sheet` to produce the operator's actual
sheet.

Stdlib-only, no I/O beyond JSONL/JSON read-write on paths the caller supplies — same
convention as :mod:`gtm_core.outcomes` / :mod:`gtm_core.adjudication` /
:mod:`gtm_core.sequencer_outcomes`. No model call lives here: a judge's predictions and a
groundedness cascade's verdicts (:mod:`gtm_core.groundedness`) are produced upstream (by a
skill, which has Agent SDK access this module deliberately does not) and handed in as
plain dicts, exactly as :mod:`gtm_core.adjudication` takes recorded verdicts rather than
producing them.

PRD-101 PI-R4.1 Batch 6.5: the pre-split ``eval_calibration.py`` monolith became this
package; every name it exposed is re-exported here, so
``from gtm_core.eval_calibration import X`` and ``python -m gtm_core.eval_calibration``
are unchanged.
"""

from __future__ import annotations

from ..adjudication import DEFAULT_STRATA as DEFAULT_STRATA
from ..adjudication import sample as sample
from ..judge_calibration import kappa_from_pairs as kappa_from_pairs
from ..judge_calibration import newest_holdout_passed as newest_holdout_passed
from ..judge_calibration import self_agreement as self_agreement
from ..judge_calibration import write_score_record as write_score_record
from ..messaging import card as card
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_content_root as resolve_content_root
from ..rubric_compile import check_craft_graduation as check_craft_graduation
from .cli import main as main
from .golden import _MERGED_LABEL_FIELDS as _MERGED_LABEL_FIELDS
from .golden import _MERGED_SURVIVORS as _MERGED_SURVIVORS
from .golden import _RETIRED_LABEL_FIELDS as _RETIRED_LABEL_FIELDS
from .golden import HOLISTIC_FIELD as HOLISTIC_FIELD
from .golden import LABEL_FIELDS as LABEL_FIELDS
from .golden import PER_ROW_MARKER as PER_ROW_MARKER
from .golden import BodyGroup as BodyGroup
from .golden import GoldenRow as GoldenRow
from .golden import _dewrap as _dewrap
from .golden import _fmt as _fmt
from .golden import _norm_path as _norm_path
from .golden import _row_id as _row_id
from .golden import build_golden_row as build_golden_row
from .golden import group_rows_by_body as group_rows_by_body
from .golden import render_labeling_sheet as render_labeling_sheet
from .golden import sample_golden_set as sample_golden_set
from .judge import ConfusionStats as ConfusionStats
from .judge import JudgeVerdict as JudgeVerdict
from .judge import _load_holdout as _load_holdout
from .judge import _predictions_from_records as _predictions_from_records
from .judge import cohens_kappa as cohens_kappa
from .judge import confusion as confusion
from .judge import flip_rate as flip_rate
from .judge import judge_meets_bar as judge_meets_bar
from .judge import seal_holdout as seal_holdout
from .labels import Label as Label
from .labels import _parse_bool as _parse_bool
from .labels import intra_rater_agreement as intra_rater_agreement
from .labels import label_from_dict as label_from_dict
from .labels import labels_matching_fingerprint as labels_matching_fingerprint
from .labels import parse_filled_sheet as parse_filled_sheet
from .labels import read_labels as read_labels
from .labels import validate_label_dict as validate_label_dict
from .labels import write_labels as write_labels
from .outcomes import ReconciliationResult as ReconciliationResult
from .outcomes import reconcile_outcomes as reconcile_outcomes
from .paths import DRAFT_CSV_NAME as DRAFT_CSV_NAME
from .paths import DRAFT_SPEC_NAME as DRAFT_SPEC_NAME
from .paths import DRAFTS_DIRNAME as DRAFTS_DIRNAME
from .paths import draft_cell_dirs as draft_cell_dirs
from .paths import evals_dir as evals_dir
from .paths import is_calibrated as is_calibrated
from .paths import sealed_holdouts as sealed_holdouts
from .rules import RuleVerdict as RuleVerdict
from .rules import rule_fire_rates as rule_fire_rates
from .rules import rule_lifecycle_report as rule_lifecycle_report

__all__ = [
    "DEFAULT_STRATA",
    "DRAFTS_DIRNAME",
    "DRAFT_CSV_NAME",
    "DRAFT_SPEC_NAME",
    "HOLISTIC_FIELD",
    "LABEL_FIELDS",
    "PER_ROW_MARKER",
    "BodyGroup",
    "ConfusionStats",
    "GoldenRow",
    "JudgeVerdict",
    "Label",
    "ReconciliationResult",
    "RuleVerdict",
    "_MERGED_LABEL_FIELDS",
    "_MERGED_SURVIVORS",
    "_RETIRED_LABEL_FIELDS",
    "_dewrap",
    "_fmt",
    "_load_holdout",
    "_norm_path",
    "_parse_bool",
    "_predictions_from_records",
    "_row_id",
    "_safe_segment",
    "build_golden_row",
    "card",
    "check_craft_graduation",
    "cohens_kappa",
    "confusion",
    "draft_cell_dirs",
    "evals_dir",
    "flip_rate",
    "group_rows_by_body",
    "intra_rater_agreement",
    "is_calibrated",
    "judge_meets_bar",
    "kappa_from_pairs",
    "label_from_dict",
    "labels_matching_fingerprint",
    "main",
    "newest_holdout_passed",
    "parse_filled_sheet",
    "read_labels",
    "reconcile_outcomes",
    "render_labeling_sheet",
    "resolve_content_root",
    "rule_fire_rates",
    "rule_lifecycle_report",
    "sample",
    "sample_golden_set",
    "seal_holdout",
    "sealed_holdouts",
    "self_agreement",
    "validate_label_dict",
    "write_labels",
    "write_score_record",
]
