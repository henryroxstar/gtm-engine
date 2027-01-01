"""The eval-calibration CLI: validate / seal-holdout / score / verify-holdout /
self-agreement / intra-rater / rules / reconcile.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (CLI helpers + CLI).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from ..judge_calibration import self_agreement, write_score_record
from ..paths import _safe_segment
from .judge import (
    _load_holdout,
    _predictions_from_records,
    cohens_kappa,
    confusion,
    flip_rate,
    judge_meets_bar,
    seal_holdout,
)
from .labels import intra_rater_agreement, read_labels, write_labels
from .outcomes import reconcile_outcomes
from .paths import evals_dir
from .rules import rule_lifecycle_report

__all__ = ["main"]


def _cli_score(args) -> int:
    try:
        labels = _load_holdout(Path(args.holdout))
    except ValueError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1

    preds, skipped = _predictions_from_records(Path(args.predictions))
    stats = confusion(labels, preds)
    kappa = cohens_kappa(labels, preds)

    # Flip rate: measured only against a genuinely separate reversed-rubric run. Reporting
    # 0.0 for "we never ran it" would read as the strongest result on the page.
    flip: float | None = None
    if args.reversed_predictions:
        rev, _ = _predictions_from_records(Path(args.reversed_predictions))
        pairs = [(preds[rid], rev[rid]) for rid in preds if rid in rev]
        flip = flip_rate(pairs) if pairs else None

    print(f"holdout: {len(labels)} row(s); predictions cover {stats.n}; {skipped} skipped")
    if stats.n < len(labels):
        print(
            f"  NOTE {len(labels) - stats.n} holdout row(s) have NO prediction — the "
            "statistics below describe only the covered subset"
        )
    verdict = judge_meets_bar(stats, kappa, flip if flip is not None else 0.0)
    print(
        f"\nJUDGE   TPR {_pct(stats.tpr)}  TNR {_pct(stats.tnr)}  "
        f"kappa {_num(kappa)}  flip {_pct(flip) if flip is not None else 'NOT MEASURED'}"
    )
    if flip is None:
        print(
            "  the flip bar is UNPROVEN — pass --reversed-predictions from a second run "
            "with reverse_rubric=true. A judge whose verdict moves with rubric order is a "
            "coin however good its agreement score."
        )

    if args.baseline_predictions:
        base = {}
        for line in Path(args.baseline_predictions).read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                base[d["row_id"]] = bool(d["send_it"])
        bstats = confusion(labels, base)
        bkappa = cohens_kappa(labels, base)
        print(
            f"RULES   TPR {_pct(bstats.tpr)}  TNR {_pct(bstats.tnr)}  "
            f"kappa {_num(bkappa)}  (n={bstats.n}) — the 69-rule fleet on the SAME holdout"
        )
        if bkappa is not None and kappa is not None and bkappa >= kappa:
            print(
                "  the deterministic fleet matches or beats the judge here. The honest "
                "reading is that the judge is not earning its cost on this holdout."
            )
    else:
        print(
            "RULES   NOT SUPPLIED — run `python -m gtm_core.rule_baseline` and pass "
            "--baseline-predictions. Without it, 'the judge catches defects' is "
            "unfalsifiable: the rules catch defects too."
        )

    # Persist the verdict beside the holdout: `is_calibrated` reads THIS, not the holdout's
    # existence. A provisional pass (flip bar unmeasured) is recorded as not passed.
    record = write_score_record(
        Path(args.holdout),
        verdict,
        n=stats.n,
        provisional=flip is None and verdict.passed,
        predictions=args.predictions,
        reversed_predictions=args.reversed_predictions,
        baseline_predictions=args.baseline_predictions,
    )
    print(f"score record -> {record}")
    print(f"\n{'PASS' if verdict.passed else 'FAIL'}")
    for reason in verdict.reasons:
        print(f"  - {reason}")
    if flip is None and verdict.passed:
        print("  (a PASS with an unmeasured flip rate is provisional, not validated)")
        return 1
    return 0 if verdict.passed else 1


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _cli_rules(args) -> int:
    qa_dir = Path(args.qa_dir)
    records = []
    read_files = []
    for path in sorted(qa_dir.glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        # Scoping matters: a directory holding two campaigns' records aggregates them into
        # one confident, wrong fire rate. Filter, and SAY which files were read.
        if args.sequence_id and rec.get("sequence_id") != args.sequence_id:
            continue
        records.append(rec)
        read_files.append(path.name)
    labels = read_labels(Path(args.labels))
    # Join the answer key, exactly as `gtm_core.eval_writeback` does and for the same reason
    # it documents there: `lab.injected` is DEAD on any label this program's own tooling
    # produced, because the page must not show the labeler which rows are planted. Reading it
    # straight made P2's `keep` band unreachable from a real round — the first live labeling
    # round (2026-09-22, 53 labels, 21 of them on planted rows covering 18 rules) reported
    # every one of those rules `delete-candidate` for want of this join.
    if args.internal:
        key = {}
        for line in Path(args.internal).read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                key[rec["row_id"]] = (bool(rec.get("injected")), rec.get("injected_rule"))
        joined, hit = [], 0
        for lab in labels:
            inj, rule = key.get(lab.row_id, (False, None))
            if inj and rule:
                hit += 1
                joined.append(replace(lab, injected=True, injected_rule=rule))
            else:
                joined.append(lab)
        labels = joined
        print(f"joined the answer key: {hit} of {len(labels)} label(s) sit on a planted row")
    else:
        print(
            "note: no --internal passed. If these labels came from the HTML labeler they all "
            "carry `injected: false`, so no rule can earn a `keep` — pass the round's "
            "internal-<date>.jsonl."
        )
    invisible = tuple(r.strip() for r in args.not_human_visible.split(",") if r.strip())

    if not records:
        print(
            f"no QA records matched in {qa_dir}"
            + (f" for sequence {args.sequence_id!r}" if args.sequence_id else "")
            + " — every rule will report `no-control`. That is a statement about the "
            "evidence, not about the rules: pass --json on the merge-render gate."
        )
    else:
        print(f"read {len(records)} QA record(s): {', '.join(read_files)}")
    print(f"{len(labels)} label(s), {len(invisible)} rule(s) marked not-human-visible\n")

    report = rule_lifecycle_report(records, labels, not_human_visible=invisible)
    by_verdict: dict[str, list] = defaultdict(list)
    for rv in report:
        by_verdict[rv.verdict].append(rv)
    for verdict in (
        "delete-candidate",
        "recalibrate",
        "keep",
        "insufficient-data",
        "not-human-visible",
        "no-control",
    ):
        items = by_verdict.get(verdict, [])
        if not items:
            continue
        print(f"{verdict.upper()} ({len(items)})")
        for rv in items:
            rate = "n/a" if rv.fire_rate is None else f"{rv.fire_rate:.0%}"
            print(f"  {rv.rule:38} fires {rv.fires:5}/{rv.total:<6} ({rate:>5})  {rv.reason}")
        print()
    # A report recommending the deletion of most of the fleet is nearly always a statement
    # about the evidence, not about the rules — the same "budget the output or nobody reads
    # it" principle gtm_core.finding_budget applies to the gates themselves.
    deletions = len(by_verdict.get("delete-candidate", []))
    if report and deletions / len(report) > 0.5:
        print(
            f"⚠  {deletions} of {len(report)} rules are delete candidates. Read that as a "
            f"finding about the EVIDENCE, not the fleet: {len(records)} QA record(s) from a "
            f"small number of lists cannot exercise a rule guarding a defect those lists do "
            f"not contain. Accumulate records across several campaigns before retiring "
            f"anything, and never retire a rule whose mutation-suite control still passes.\n"
        )
    print(
        "Deletions are PRs, never automatic: the mutation suite pins the catalogue count "
        "and requires one negative-control test per rule."
    )
    return 0


def _cli_reconcile(args) -> int:
    from ..adjudication import read_records

    judged = [
        {
            "email": rec.email,
            "stratum": rec.stratum,
            "judge_send_it": rec.verdict == "send",
        }
        for rec in read_records(Path(args.judged))
        if not rec.unscored
    ]
    outcomes_path = (
        Path(args.outcomes)
        if args.outcomes
        else evals_dir(args.profile).parent.parent / "outcomes.jsonl"
    )
    outcome_rows = []
    if outcomes_path.exists():
        for line in outcomes_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                outcome_rows.append(json.loads(line))
    else:
        print(f"no outcomes file at {outcomes_path} — reporting against zero events")

    results = reconcile_outcomes(judged, outcome_rows, min_events=args.min_events)
    print(f"{len(judged)} judged row(s), {len(outcome_rows)} outcome event(s)\n")
    for r in results:
        print(f"{r.stratum or '(no stratum)'}")
        print(
            f"  events {r.n_events}  judge-pass reply rate {_pct(r.send_rate_judge_pass)}  "
            f"judge-fail {_pct(r.send_rate_judge_fail)}"
        )
        print(f"  authoritative: {r.authoritative} — {r.note}")
    if all(r.authoritative == "labels" for r in results):
        print(
            "\nEvery stratum is below the event floor. Taste stays authoritative — and "
            "that is the correct answer today, not a gap in this report."
        )
    return 0


# --------------------------------------------------------------------------- CLI


def _cli_self_agreement(args) -> int:
    from ..adjudication import read_records

    a = [r for p in args.a for r in read_records(Path(p))]
    b = [r for p in args.b for r in read_records(Path(p))]
    try:
        res = self_agreement(a, b)
    except ValueError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(
        f"joined {res['joined']} row(s) ({res['skipped']} skipped) — 3-way "
        f"{_pct(res['agreement_3way'])} · binary {_pct(res['agreement_binary'])} · "
        f"binary kappa {_num(res['kappa_binary'])}"
    )
    for k, v in res["transitions"].items():
        print(f"  {v:5}  {k}")
    return 0


def _cli_intra_rater(args) -> int:
    labels = [label_ for p in args.file for label_ in read_labels(Path(p))]
    res = intra_rater_agreement(labels)
    print(
        f"{res['n']} byte-identical repeat(s) ({res['fingerprint_mismatch']} repeat(s) excluded: "
        f"bytes changed) — agreement {_pct(res['agreement'])} · kappa {_num(res['kappa'])} · "
        f"yes→no {res['yes_to_no']} · no→yes {res['no_to_yes']}"
    )
    return 0


def _cli_validate(args) -> int:
    try:
        labels = read_labels(Path(args.file))
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(f"{len(labels)} valid label(s) in {args.file}")
    return 0


def _cli_seal_holdout(args) -> int:
    labels = read_labels(Path(args.file))
    train, holdout = seal_holdout(labels, n_per_class=args.n_per_class)
    stem = _safe_segment(args.out_stem, "out-stem")
    out_dir = evals_dir(args.profile)
    train_path = write_labels(train, out_dir / f"{stem}-train.jsonl")
    holdout_path = out_dir / f"{stem}-holdout.json"
    holdout_path.parent.mkdir(parents=True, exist_ok=True)
    holdout_path.write_text(
        json.dumps([label_.to_dict() for label_ in holdout], indent=2) + "\n", encoding="utf-8"
    )
    print(f"train: {len(train)} -> {train_path}")
    print(f"holdout: {len(holdout)} ({args.n_per_class}/class) -> {holdout_path}")
    return 0


def _cli_verify_holdout(args) -> int:
    # The one check that decides whether every judge number downstream means anything.
    # A CLI verb rather than a documented `python -c` one-liner on purpose: the shell
    # policy denies inline -c (§R3), and a probe that only runs when someone pastes it
    # correctly is the same shape as the inert components this whole program is undoing.
    try:
        labels = _load_holdout(Path(args.holdout))
    except ValueError as exc:
        print(f"UNUSABLE HOLDOUT: {exc}", file=sys.stderr)
        return 1
    positives = sum(1 for label_ in labels if label_.send_it)
    negatives = len(labels) - positives
    print(
        f"holdout clean: {len(labels)} row(s) — {positives} positive / {negatives} "
        f"negative, none prefilled, none repaired"
    )
    if not positives or not negatives:
        print(
            "  WARNING one class is empty — TPR or TNR will be undefined, and "
            "`judge_meets_bar` will fail on it rather than report a misleading number",
            file=sys.stderr,
        )
        return 1
    return 0


def _cli_interactive(args) -> int:
    from ..eval_interactive import run_interactive_labeling

    items_path = Path(args.items)
    raw = json.loads(items_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        print(f"INVALID: {items_path} must contain a JSON array", file=sys.stderr)
        return 1
    summary = run_interactive_labeling(raw, out_path=Path(args.out), mode=args.mode)
    print(json.dumps(summary, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--interactive" in argv:
        argv = [a for a in argv if a != "--interactive"]
        if not argv or argv[0].startswith("-"):
            argv = ["interactive", *argv]
    ap = argparse.ArgumentParser(prog="python -m gtm_core.eval_calibration")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_validate = sub.add_parser("validate", help="validate a labels-<date>.jsonl file")
    p_validate.add_argument("--profile", required=True)
    p_validate.add_argument("--file", required=True, help="path to the labels JSONL file")

    p_seal = sub.add_parser("seal-holdout", help="split a label file into train/holdout")
    p_seal.add_argument("--profile", required=True)
    p_seal.add_argument("--file", required=True)
    p_seal.add_argument("--n-per-class", type=int, default=15)
    p_seal.add_argument(
        "--out-stem",
        required=True,
        help="bare filename stem (no path) — writes <stem>-train.jsonl / <stem>-holdout.json "
        "under content/<profile>/prospects/evals/, never elsewhere (§R9)",
    )

    p_score = sub.add_parser(
        "score", help="validate a judge's predictions against the sealed holdout (P1)"
    )
    p_score.add_argument("--profile", required=True)
    p_score.add_argument("--holdout", required=True, help="the sealed <stem>-holdout.json")
    p_score.add_argument(
        "--predictions", required=True, help="adjudication JSONL carrying row_id + verdict"
    )
    p_score.add_argument(
        "--reversed-predictions",
        default="",
        help="a SECOND judging run with the rubric order reversed — PRD §3.2's stability "
        "control. Without it the flip rate is reported as NOT MEASURED rather than 0.0, "
        "because an unmeasured flip rate and a perfect one look identical in a report.",
    )
    p_score.add_argument(
        "--baseline-predictions",
        default="",
        help="JSONL of {row_id, send_it} from `gtm_core.rule_baseline` — the 69-rule fleet "
        "scored on the SAME holdout. Without it the 'is the judge worth its cost' question "
        "is reported unanswered.",
    )

    p_vh = sub.add_parser(
        "verify-holdout",
        help="prove a sealed holdout can actually validate a judge before trusting any score",
    )
    p_vh.add_argument("--profile", required=True)
    p_vh.add_argument("--holdout", required=True)

    p_sa = sub.add_parser(
        "self-agreement",
        help="the judge against ITSELF: two runs joined on row_id (needs no labels, no key)",
    )
    p_sa.add_argument("--profile", required=True)
    p_sa.add_argument("--a", required=True, nargs="+", help="adjudication JSONL file(s), run A")
    p_sa.add_argument("--b", required=True, nargs="+", help="adjudication JSONL file(s), run B")

    p_ir = sub.add_parser(
        "intra-rater",
        help="the operator against THEMSELVES: repeats across label files, bytes-matched",
    )
    p_ir.add_argument("--profile", required=True)
    p_ir.add_argument("--file", required=True, action="append", help="labels JSONL (repeatable)")

    p_rules = sub.add_parser("rules", help="keep / recalibrate / delete verdict per rule (P2)")
    p_rules.add_argument("--profile", required=True)
    p_rules.add_argument(
        "--qa-dir", required=True, help="directory of persisted merge_render_linter --json records"
    )
    p_rules.add_argument("--labels", required=True, help="labels-<date>.jsonl")
    p_rules.add_argument(
        "--sequence-id",
        default="",
        help="only read QA records for this sequence — without it a directory holding two "
        "campaigns' records yields confident, wrong fire rates",
    )
    p_rules.add_argument(
        "--not-human-visible",
        default="",
        help="comma-separated rules whose defect cannot appear on a labeling sheet "
        "(build_eval_sheet's unusable list). These are never delete candidates.",
    )
    p_rules.add_argument(
        "--internal",
        default="",
        help="the internal-<date>.jsonl for this round. REQUIRED IN PRACTICE: a blind "
        "sheet's export writes `injected: false` on every row by design (the labeler must "
        "not see the answer key), so without this join no label carries injected evidence "
        "and the `keep` band is unreachable — every rule reads delete-candidate however "
        "carefully the round was labeled.",
    )

    p_rec = sub.add_parser("reconcile", help="join judge verdicts to reply outcomes (P3)")
    p_rec.add_argument("--profile", required=True)
    p_rec.add_argument("--judged", required=True, help="adjudication JSONL")
    p_rec.add_argument("--outcomes", default="", help="outcomes.jsonl (default: the profile's)")
    p_rec.add_argument("--min-events", type=int, default=5)

    p_int = sub.add_parser("interactive", help="interactive blind keystroke labeling (PRD-102)")
    p_int.add_argument("--profile", required=True)
    p_int.add_argument("--items", required=True, help="JSON array of items/pairs to label")
    p_int.add_argument("--out", required=True, help="JSONL output path (resumable)")
    p_int.add_argument("--mode", choices=("binary", "pairwise"), default="binary")

    args = ap.parse_args(argv)
    _safe_segment(args.profile, "profile")  # fail-closed on a traversal-shaped profile name

    handlers = {
        "validate": _cli_validate,
        "seal-holdout": _cli_seal_holdout,
        "self-agreement": _cli_self_agreement,
        "intra-rater": _cli_intra_rater,
        "verify-holdout": _cli_verify_holdout,
        "score": _cli_score,
        "rules": _cli_rules,
        "reconcile": _cli_reconcile,
        "interactive": _cli_interactive,
    }
    return handlers[args.cmd](args)
