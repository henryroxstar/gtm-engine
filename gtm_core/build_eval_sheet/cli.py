"""The eval-sheet CLI: build the set, report coverage, write the blind sheet.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/build_eval_sheet.py (CLI).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import run_scope
from ..adjudication import collapsed_axes
from ..paths import _safe_segment
from .build import build_golden_set
from .outputs import add_duplicates, choose_blank, write_golden_set
from .sources import all_live_rows

__all__ = ["main"]


# --------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gtm_core.build_eval_sheet")
    ap.add_argument("--profile", required=True)
    ap.add_argument(
        "--campaign",
        help="only sample sequences whose cells.toml row carries this campaign. During a "
        "re-cut both generations sit in cells.toml at once; without this the sheet mixes "
        "copy that is being retired into the calibration set.",
    )
    ap.add_argument(
        "--seed",
        default="",
        help="varies WHICH exemplar each stratum contributes. Same seed reproduces a sheet "
        "exactly; a new seed draws different rows from the same strata, so consecutive evals "
        "stop re-reading the same rows. Default (empty) reproduces the historical draw.",
    )
    ap.add_argument(
        "--include-drafts",
        action="store_true",
        help="also sample drafted-but-unstaged cells from evals/drafts/<cell>/. This is how "
        "an eval widens hook-matrix coverage without enrolling anybody: copy scoped per "
        "staged sequence collapses the messaging axis to however many campaigns happen to "
        "be live. Drafted rows are marked DRAFT in the coverage report and carry no "
        "outcomes, so nothing about them may be read as evidence about a live campaign.",
    )
    ap.add_argument(
        "--product",
        default=None,
        help="product this run is for; required once the profile has a second product",
    )
    ap.add_argument(
        "--overlay",
        default=None,
        help="resolve hook-matrix.md through this experiment overlay "
        "(profiles/<t>/experiments/<slug>/) instead of the live one. Explicit and never "
        "ambient, exactly like --product: an eval sheet built against an experimental grid "
        "must say so, or its conclusions are attributed to copy nobody ran.",
    )
    ap.add_argument("--n-real", type=int, default=80)
    ap.add_argument("--n-injected", type=int, default=20)
    ap.add_argument(
        "--duplicate",
        type=int,
        default=0,
        help="repeat N rows unmarked, to measure the labeler's agreement with THEMSELVES "
        "(the ceiling on the whole program — see eval_calibration.intra_rater_agreement)",
    )
    ap.add_argument(
        "--prefill",
        help="JSONL of model suggestions (row_id + send_it + sub-checks + note) to "
        "pre-populate the sheet with, for the operator to CORRECT rather than author",
    )
    ap.add_argument(
        "--blank",
        type=int,
        default=35,
        help="with --prefill, how many rows stay UNFILLED. These are the only rows that can "
        "cleanly validate the judge that pre-filled the rest, and are what seal_holdout uses "
        "(default 35, stratified across injected/real)",
    )
    args = ap.parse_args(argv)
    _safe_segment(args.profile, "profile")
    try:
        run_scope.require(args.profile, args.product)
    except run_scope.ScopeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    rows, unusable = build_golden_set(
        args.profile,
        n_real=args.n_real,
        n_injected=args.n_injected,
        campaign=args.campaign,
        seed=args.seed,
        include_drafts=args.include_drafts,
        overlay=args.overlay,
        product=args.product,
    )
    if args.duplicate:
        rows = add_duplicates(rows, args.duplicate)

    prefill = None
    if args.prefill:
        suggestions = {}
        for line in Path(args.prefill).read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                suggestions[d["row_id"]] = d
        blank = choose_blank(rows, args.blank)
        prefill = {rid: s for rid, s in suggestions.items() if rid not in blank}
        missing = {r.row_id for r in rows} - set(suggestions) - blank
        if missing:
            print(f"warning: {len(missing)} row(s) have no suggestion and will render blank")

    # Coverage, printed every run. The 2026-08-21 sheet drew 30 rows across 4 seats and 2
    # segments and reported itself as a stratified sample — while every row carried one of
    # TWO hook-matrix cells out of 74, because copy is scoped per list and the sampler had no
    # messaging axis. Every conclusion from that sheet was about two arguments, and nothing in
    # its output said so. An eval that cannot state what it did NOT cover is not an eval.
    pool_all, _ = all_live_rows(
        args.profile,
        campaign=args.campaign,
        include_drafts=args.include_drafts,
        overlay=args.overlay,
        product=args.product,
    )
    drawn_specs = {r.spec for r in rows}
    drawn = [row for row in pool_all if row["__spec"] in drawn_specs]
    cells_drawn = sorted({row["cell"] for row in drawn})
    # Which of the drawn cells came from unstaged drafts. Printed per cell rather than as a
    # total, because "9 cells" reads as nine live arguments unless the sheet says otherwise.
    draft_cells = {row["cell"] for row in drawn if not row.get("__staged", True)}
    collapsed = collapsed_axes(pool_all)
    print(f"\ncoverage: {len(cells_drawn)} hook-matrix cell(s) across {len(drawn_specs)} spec(s)")
    for c in cells_drawn:
        print(f"    {'[DRAFT] ' if c in draft_cells else '        '}{c}")
    if draft_cells:
        print(
            f"  {len(draft_cells)} of {len(cells_drawn)} cell(s) are DRAFT — copy written for "
            f"this eval and never staged to a sequencer. Judge the writing; do not read them "
            f"as evidence about a live campaign, and do not enroll them."
        )
    if collapsed:
        print(
            f"  COLLAPSED AXES (did not vary, so this sample says nothing about them): "
            f"{', '.join(collapsed)}"
        )
    if len(cells_drawn) < 4:
        print(
            f"  ⚠ only {len(cells_drawn)} argument(s) under test. Findings generalise to these "
            f"cells and no further — `hook_coverage` targets >= 4 distinct arguments. Draft "
            f"across more cells before reading any result as a fact about 'the copy'."
        )

    real_n = sum(1 for r in rows if not r.injected)
    injected_n = sum(1 for r in rows if r.injected)
    result = write_golden_set(args.profile, rows, prefill=prefill)
    dup_note = f", {args.duplicate} duplicated" if args.duplicate else ""
    if prefill is not None:
        print(
            f"{result['rows']} rows ({real_n} real, {injected_n} injected{dup_note}) — "
            f"{len(prefill)} pre-filled, {result['rows'] - len(prefill)} blank"
        )
    else:
        print(f"{result['rows']} rows ({real_n} real, {injected_n} injected{dup_note})")
    print(f"sheet    -> {result['sheet']}")
    print(f"internal -> {result['internal']}  (NEVER show this to the labeler)")
    if unusable:
        print(
            f"\nNOT injectable on this sheet ({len(unusable)}): {', '.join(unusable)}\n"
            "  Either their defect never changes a rendered touch 1 — the field isn't in the\n"
            "  copy, the sheet withholds it as PII, or it lives in the spec's front block —\n"
            "  or the mutation ran and the rule did not fire, which means the recipe's label\n"
            "  is wrong. A human labeler cannot penalise what they cannot see, so these rules\n"
            "  get NO human evidence from this sheet and must be excluded from the P2\n"
            "  keep/delete audit rather than read as 'nobody cared'.\n"
            "  Their negative control lives in tests/linter/test_merge_render_mutation_suite.py."
        )
    return 0
