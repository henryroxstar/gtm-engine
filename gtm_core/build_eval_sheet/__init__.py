"""Build the operator's blind labeling sheet from real, currently-staged sequences —
the render step ``gtm_core/eval_calibration.py``'s own docstring names as not-yet-built
(PRD 2026-08-19-email-eval-calibration.md, P0).

**Why this is not inside ``eval_calibration.py``.** That module stays render-agnostic on
purpose, mirroring :mod:`gtm_core.adjudication`'s precedent — operating on already-rendered
dicts, never importing template machinery. This module makes a DIFFERENT, also-precedented
choice: :mod:`gtm_core.cells` already imports ``seat_of`` from
:mod:`gtm_core.linters.outreach`, specifically so the dashboard's seat
resolution can never drift from the persona-lead gate's. This module extends that exact
reasoning to rendering: the golden set must show the labeler PRECISELY what
``lint_merge_render`` would send, so it imports ``parse_spec``/``render`` from
:mod:`gtm_core.linters.outreach` the same way, rather than re-implementing ``{{Tag}}``
substitution as a second, driftable copy.

**What it does:**

1. Resolves every live sequence for a profile via ``gtm_core.cells.load_cell_map`` +
   ``cells.toml`` (the same join the campaign dashboard reads — never guessed from
   filenames).
2. Loads every live (non-suppressed) row from each sequence's CSV, tags each with a
   derived ``seat`` (:func:`outreach_pack_linter.seat_of` on the title — matching
   :mod:`gtm_core.cells`'s own enrichment, not a CSV column) so the stratified sampler
   in :mod:`gtm_core.eval_calibration` actually varies across the axis that matters.
3. Draws ``n_real`` rows via :func:`gtm_core.eval_calibration.sample_golden_set` and
   renders touch 1 of each against its own spec.
4. Draws ``n_injected`` DIFFERENT rows (excluded from step 3's pool, so no row_id ever
   carries two different rendered contents) and applies one crafted mutation each, from
   :data:`INJECTION_RECIPES` — the real-data analogue of
   ``tests/linter/test_merge_render_mutation_suite.py``'s synthetic fixtures: a real
   recipient's real row, with exactly one defect deliberately introduced.
5. Writes the blind sheet (``sheet-<date>.md``) and the internal record binding each
   sheet row to its true rule/injection status (``internal-<date>.jsonl`` — never shown
   to the operator, consumed later by :func:`gtm_core.eval_calibration.rule_lifecycle_report`
   once real labels exist) under ``content/<profile>/prospects/evals/`` (§R9).

CLI::

    python -m gtm_core.build_eval_sheet --profile acme --n-real 80 --n-injected 20

PRD-101 PI-R4.1 Batch 6.5: the pre-split ``build_eval_sheet.py`` monolith became this
package; every name it exposed is re-exported here, so
``from gtm_core.build_eval_sheet import X`` and ``python -m gtm_core.build_eval_sheet``
are unchanged.
"""

from __future__ import annotations

from gtm_core.linters.outreach import Touch as Touch
from gtm_core.linters.outreach import lint_merge_render as lint_merge_render
from gtm_core.linters.outreach import parse_spec as parse_spec
from gtm_core.linters.outreach import render as render
from gtm_core.linters.outreach import seat_of as seat_of
from gtm_core.linters.outreach.rules_derivation import _figures as _figures

from .. import run_scope as run_scope
from ..adjudication import collapsed_axes as collapsed_axes
from ..cells import load_cell_map as load_cell_map
from ..eval_calibration import GoldenRow as GoldenRow
from ..eval_calibration import build_golden_row as build_golden_row
from ..eval_calibration import draft_cell_dirs as draft_cell_dirs
from ..eval_calibration import evals_dir as evals_dir
from ..eval_calibration import render_labeling_sheet as render_labeling_sheet
from ..eval_calibration import sample_golden_set as sample_golden_set
from ..hook_coverage import Matrix as Matrix
from ..hook_coverage import declared_cell as declared_cell
from ..hook_coverage import derive_row_cell as derive_row_cell
from ..hook_coverage import parse_matrix as parse_matrix
from ..messaging import card as card
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_knowledge_file as resolve_knowledge_file
from ..paths import resolve_profiles_root as resolve_profiles_root
from ..prospects_consolidate import _prospects_dir as _prospects_dir
from ..signal_record import HOOK_CELL_COLUMN as HOOK_CELL_COLUMN
from ..signal_record import SIGNAL_COLUMN as SIGNAL_COLUMN
from ..signal_record import check_record as check_record
from ..suppression import LedgerIndex as LedgerIndex
from ..suppression import load_suppression_index as load_suppression_index
from .build import _load_premise_vocab as _load_premise_vocab
from .build import _load_registry as _load_registry
from .build import _Probe as _Probe
from .build import build_golden_set as build_golden_set
from .build import build_injected_golden_rows as build_injected_golden_rows
from .build import build_real_golden_rows as build_real_golden_rows
from .cli import main as main
from .outputs import SHEET_FIELDS as SHEET_FIELDS
from .outputs import _duplicated_ids as _duplicated_ids
from .outputs import add_duplicates as add_duplicates
from .outputs import choose_blank as choose_blank
from .outputs import write_golden_set as write_golden_set
from .recipes import INJECTION_RECIPES as INJECTION_RECIPES
from .recipes import RESEARCH_RECORD_RULES as RESEARCH_RECORD_RULES
from .recipes import STRUCTURALLY_INVISIBLE_RULES as STRUCTURALLY_INVISIBLE_RULES
from .recipes import _insert_sentence as _insert_sentence
from .recipes import _mutate_row as _mutate_row
from .recipes import _mutate_text as _mutate_text
from .recipes import _prose_lines as _prose_lines
from .recipes import _replace_offer as _replace_offer
from .recipes import _row_key as _row_key
from .recipes import registry_recipes as registry_recipes
from .sources import SourcedTouches as SourcedTouches
from .sources import _load_matrix_if_present as _load_matrix_if_present
from .sources import _row_cell as _row_cell
from .sources import all_live_rows as all_live_rows
from .sources import load_draft_sources as load_draft_sources
from .sources import load_live_rows as load_live_rows
from .sources import load_sources as load_sources

__all__ = [
    "INJECTION_RECIPES",
    "RESEARCH_RECORD_RULES",
    "SHEET_FIELDS",
    "STRUCTURALLY_INVISIBLE_RULES",
    "GoldenRow",
    "HOOK_CELL_COLUMN",
    "LedgerIndex",
    "Matrix",
    "SIGNAL_COLUMN",
    "SourcedTouches",
    "Touch",
    "_Probe",
    "_duplicated_ids",
    "_figures",
    "_insert_sentence",
    "_load_matrix_if_present",
    "_load_premise_vocab",
    "_load_registry",
    "_mutate_row",
    "_mutate_text",
    "_prose_lines",
    "_replace_offer",
    "_row_cell",
    "_row_key",
    "_safe_segment",
    "add_duplicates",
    "all_live_rows",
    "build_golden_row",
    "build_golden_set",
    "build_injected_golden_rows",
    "build_real_golden_rows",
    "card",
    "check_record",
    "choose_blank",
    "collapsed_axes",
    "declared_cell",
    "derive_row_cell",
    "draft_cell_dirs",
    "evals_dir",
    "lint_merge_render",
    "load_cell_map",
    "load_draft_sources",
    "load_live_rows",
    "load_sources",
    "load_suppression_index",
    "main",
    "parse_matrix",
    "parse_spec",
    "registry_recipes",
    "render",
    "render_labeling_sheet",
    "resolve_knowledge_file",
    "resolve_profiles_root",
    "run_scope",
    "sample_golden_set",
    "seat_of",
    "write_golden_set",
]
