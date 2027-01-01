"""The account-integrity CLI and its report render: parse, precheck, filter, audit, print.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (render + CLI).
"""

from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

from ..account_relation_gate import parse_relation_ack
from ..account_relation_record import record_relation_overrides
from ..enrollment_gate import (
    _refuse_lane_state_mismatch,
    check_account_status,
    check_enrollment_lanes,
)
from ..finding_budget import WARN_BUDGET, render_budget
from ..suppression import load_suppression_index
from ..verdict_refusals import (
    flag_refusal,
    pass_line,
    read_list,
    refused_lines,
    write_kept,
    write_refused,
)
from .audit import audit_rows
from .model import _ROW_LEVEL_RULES, LANE_VERDICTS, AccountAudit, VerdictFilterStats
from .verdicts import filter_by_verdict

__all__ = ["SIGNAL_AGE_DAYS_MAX", "_signal_age_days", "main", "render"]


#: Upper bound for `--signal-age-days`: the source-list cohort's own rule (12 months).
SIGNAL_AGE_DAYS_MAX = 365


def _signal_age_days(value: str) -> int:
    """`--signal-age-days` as a whole number of days from 1 to SIGNAL_AGE_DAYS_MAX, or refused."""
    try:
        days = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of days") from None
    if not 1 <= days <= SIGNAL_AGE_DAYS_MAX:
        raise argparse.ArgumentTypeError(f"must be 1 to {SIGNAL_AGE_DAYS_MAX} days, got {days}")
    return days


def render(a: AccountAudit, *, pass_text: str = "PASS") -> str:
    lines = [f"account-integrity audit — {a.rows} row(s), {a.accounts} account(s)", ""]
    if a.signal_age_days is not None:
        lines[1:1] = [
            f"  signal age limit overridden for this run: {a.signal_age_days} days "
            "(test-scoped; the per-segment limit is not applied)"
        ]
    if a.record_missing_columns:
        # One file-level finding, and the OTHER checks still run and still print. A
        # migration that also blinds the dossier/domain/competitor checks would leave
        # the operator worse off than before the record existed.
        lines.append(
            "  ERROR — this list predates the research record; no per-row provenance "
            "or verdict was checked. Missing column(s): " + ", ".join(a.record_missing_columns)
        )
        lines.append(
            "  Re-run the `prospect` skill's research step to populate them. Not "
            "repairable by editing the CSV — the fields record what research found, "
            "and inventing them is the defect they exist to catch."
        )
        lines.append("")
    lines.append(f"  no-dossier:            {a.no_dossier}")
    lines.append(f"  domain-academic:       {a.domain_academic}")
    lines.append(f"  domain-academic-med:   {a.domain_academic_medical}")
    lines.append(f"  domain-mismatch:       {a.domain_mismatch}")
    lines.append(f"  domain-personal:       {a.domain_personal}")
    lines.append(f"  domain-unverifiable:   {a.domain_unverifiable}  (no company_domain on file)")
    lines.append(f"  why-now-not-a-signal:  {a.why_now_not_signal}")
    lines.append(f"  stale-artifact-string: {a.stale_artifact}")
    lines.append(f"  competitor:            {a.competitor}  ({a.competitor_direct} direct — ERROR)")
    lines.append(f"  leadership-freshness:  {a.leadership_unverified}")
    lines.append("")
    if a.errors:
        lines.append(f"  ERRORS — {len(a.errors)} finding(s). Do not load until resolved:")
        lines.extend(f"    - {e}" for e in a.errors)
        lines.append("")
    v = a.warn_verdict
    if a.warnings:
        lines.append(render_budget(v, unit="account", units=dict.fromkeys(_ROW_LEVEL_RULES, "row")))
        if a.advisory:
            lines.append(
                "  advisory in the GENERIC lane, not budgeted (no --ack needed): "
                + ", ".join(a.advisory)
            )
        if v.enumerable:
            lines.extend(f"    - {w}" for w in a.warnings)
        lines.append("")
    if not a.errors and not a.warnings:
        lines.append("  PASS — no account-integrity findings.")
    lines.append("FAIL" if a.failed else pass_text)
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gtm_core.account_integrity",
        description=(
            "Pre-load account gate: dossier coverage, domain integrity, stale research "
            "artifacts, competitor conflicts, leadership-freshness, and the row's "
            "research record (source/date/evidence/subject/agent-kind/relation/verdict). "
            "Warning output is budgeted: past --budget unacknowledged findings it reports "
            "rates instead of a list, and blocks."
        ),
    )
    p.add_argument("--csv", required=True, type=Path, help="the prospect list about to be loaded")
    p.add_argument(
        "--profile", required=True, help="active profile (reads its accounts/ + knowledge/)"
    )
    p.add_argument(
        "--include-suppressed",
        action="store_true",
        help="lint suppressed rows too (default: skip them — they will never be sent)",
    )
    p.add_argument(
        "--skip-suppressed",
        action="store_true",
        help="deprecated, now the default; accepted so existing invocations keep working",
    )
    p.add_argument("--warn-only", action="store_true", help="report findings but exit 0")
    p.add_argument(
        "--ack",
        action="append",
        default=[],
        metavar="RULE",
        help=(
            "accept one WARN class for this run, by rule name (repeatable). Per class "
            "on purpose: a blanket acknowledgment of 388 findings is not a decision "
            "anyone made."
        ),
    )
    p.add_argument(
        "--budget",
        type=int,
        default=WARN_BUDGET,
        help=(
            f"how many unacknowledged warnings may be enumerated before the gate "
            f"reports rates and blocks (default {WARN_BUDGET})"
        ),
    )
    p.add_argument(
        "--as-of",
        type=datetime.date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="pin today's date for the signal-freshness check (tests, replays)",
    )
    p.add_argument(
        "--signal-age-days",
        type=_signal_age_days,
        default=None,
        metavar="DAYS",
        help=(
            "TEST-SCOPED: replace the per-segment signal age limit with DAYS for this run only "
            "(a source-list cohort, operator-approved 2026-10-01: 365). Never a default."
        ),
    )
    p.add_argument(
        "--require-verdict",
        default="",
        metavar="VERDICT",
        help=(
            "keep only rows carrying this verdict (normally `send`). Use at enrollment: "
            "a re-angle or drop row reaching the sequencer is the defect the verdict exists "
            "to prevent."
        ),
    )
    p.add_argument(
        "--lane",
        required=True,
        choices=sorted(k for k in LANE_VERDICTS if k),
        help=(
            "REQUIRED. Which lane this list is being enrolled into (gtm_core.lane_router). "
            "Selects which rule set applies, so there is no safe default. Widens "
            "--require-verdict to the lane's admissible verdicts; WITHOUT --require-verdict "
            "a row whose verdict the lane does not admit is a `verdict-inadmissible` ERROR. "
            "For `generic`, an ABSENT research record (no-dossier, verdict-missing, "
            "relation-unresolved, signal-*-missing, agent-kind-unresolved) is one advisory "
            "line per class that does not count toward --budget; a WRONG one (signal-stale, "
            "signal-observed-future, "
            "signal-source-is-search, ...) stays an ERROR in every lane. A CSV whose own "
            "`lane` column disagrees is refused: a list routed into one lane must not be "
            "enrolled into another."
        ),
    )
    p.add_argument(
        "--write-kept",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "with --require-verdict: write the rows that survived suppression and the "
            "verdict filter to PATH (same columns, atomic) when the gate passes — the file "
            "to load. Never the input path: PASS is a verdict on the kept rows, and the "
            "input still contains the refused ones."
        ),
    )
    p.add_argument(
        "--write-refused",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "with --require-verdict: write the rows triaged by the verdict and CxO quality "
            "filters to PATH (with refusal_reason column, atomic) beside the input list."
        ),
    )
    p.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="exit with code 2 if any CxO recipient is triaged from enrollment",
    )
    return p


def _precheck_enrollment_lanes(
    args: argparse.Namespace,
    rows: list[dict],
    fieldnames: list[str],
    lane: str,
) -> tuple[str, int]:
    """Check lane and account status consistency. Returns (lane, exit_code)."""
    if args.require_verdict:
        want = args.require_verdict.strip().lower()
        refusal, lane = check_enrollment_lanes(rows, args.profile, lane, fieldnames, want=want)
        if refusal:
            print(refusal, file=sys.stderr)
            return lane, 2
        refusal = check_account_status(rows, args.profile)
        if refusal:
            print(refusal, file=sys.stderr)
            return lane, 2
    else:
        if lane and "lane" in fieldnames:
            foreign = sorted({(r.get("lane") or "").strip().lower() for r in rows} - {lane, ""})
            if foreign:
                print(
                    f"REFUSED: --lane {lane!r} but the CSV's own lane column carries {foreign} — "
                    f"a list routed into one lane must not be enrolled into another",
                    file=sys.stderr,
                )
                return lane, 2
        if "lane" in fieldnames:
            refusal = _refuse_lane_state_mismatch(rows, args.profile)
            if refusal:
                print(refusal, file=sys.stderr)
                return lane, 2
    return lane, 0


def _apply_verdict_filter(
    args: argparse.Namespace,
    rows: list[dict],
    fieldnames: list[str],
    lane: str,
) -> tuple[list[dict], VerdictFilterStats, int]:
    want = args.require_verdict.strip().lower()
    unfiltered = rows
    rows, vstats = filter_by_verdict(
        rows,
        want,
        lane=lane,
        profile=args.profile,
        as_of=args.as_of,
        signal_age_days=args.signal_age_days,
    )
    admitted = "/".join(sorted(v or "(empty)" for v in LANE_VERDICTS[lane]))
    print(
        f"verdict filter: kept {vstats.kept}/{vstats.total} row(s) with verdict in "
        f"{admitted!r} (lane {lane})"
    )
    if vstats.judge_dropped:
        print(f"  judge (calibrated) additionally removed {vstats.judge_dropped} row(s)")
    if vstats.judge_advisory:
        print(
            f"  judge flagged {vstats.judge_advisory} row(s) `drop` but is NOT calibrated — "
            f"kept, and reported below. Seal a holdout to make these binding."
        )
    triaged_cxos = vstats.cxo_dropped + vstats.cxo_unverified
    if triaged_cxos > 0 or vstats.tier4_dropped > 0:
        kept_dest = str(args.write_kept) if args.write_kept else f"{vstats.kept} leads"
        if triaged_cxos > 0 and vstats.tier4_dropped > 0:
            print(
                f"GATE 2 AUDIT: {triaged_cxos} CxO recipient(s) (Tier 3/4) and "
                f"{vstats.tier4_dropped} non-CxO recipient(s) (Tier 4) triaged from enrollment.\n"
                f"Surviving {vstats.kept} leads kept in {kept_dest}."
            )
        elif triaged_cxos > 0:
            print(
                f"GATE 2 AUDIT: {triaged_cxos} CxO recipient(s) triaged from enrollment (Tier 3/4).\n"
                f"Surviving {vstats.kept} leads kept in {kept_dest}."
            )
        else:
            print(
                f"GATE 2 AUDIT: {vstats.tier4_dropped} recipient(s) triaged from enrollment (Tier 4 prohibited signal).\n"
                f"Surviving {vstats.kept} leads kept in {kept_dest}."
            )
        if vstats.refused_rows:
            print("Top exemplars blocked:")
            for rf in vstats.refused_rows[:5]:
                who = rf.get("email") or rf.get("company") or "?"
                comp = rf.get("company", "")
                reason = rf.get("refusal_reason", "")
                comp_str = f" ({comp})" if comp else ""
                print(f"  - {who}{comp_str} — {reason}")
            print("Next actions:")
            if args.write_kept:
                print(f"  - To enroll surviving leads: stage {args.write_kept} into email-sequence")
            if vstats.cxo_unverified > 0:
                print(
                    f"  - If triaged as unverified: uv run python -m gtm_core.signal_quality backfill --csv {args.csv} --profile {args.profile}"
                )
            refused_target = args.write_refused if args.write_refused else f"{args.csv}-refused.csv"
            print(
                f'  - To re-angle accounts: uv run python -m gtm_core.prospect reangle --csv {refused_target} --target-roles "VP, Head of"'
            )
    wanted = LANE_VERDICTS[lane]
    for line in refused_lines(unfiltered, rows, wanted):
        print(line)
    print()

    if len(rows) == 0:
        if args.write_refused and vstats:
            if vstats.refused_rows:
                write_refused(args.write_refused, fieldnames, vstats.refused_rows)
            elif args.write_refused.exists():
                args.write_refused.unlink()
        print("REFUSED: 0 rows survived verdict and quality filters", file=sys.stderr)
        return rows, vstats, 2

    return rows, vstats, 0


def _collect_acked_domains(args) -> tuple[set[str], int]:
    acked_domains: set[str] = set()
    for ack in args.ack:
        try:
            res = parse_relation_ack(ack)
            if res:
                acked_domains.add(res[1])
        except ValueError as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            return set(), 2
    return acked_domains, 0


def _write_outputs(args, a, rows, fieldnames, vstats) -> None:
    if args.write_refused and vstats:
        if vstats.refused_rows:
            write_refused(args.write_refused, fieldnames, vstats.refused_rows)
        elif args.write_refused.exists():
            args.write_refused.unlink()
    # PASS is a verdict on the rows that were KEPT. The input still holds the refused
    # ones, so the kept rows are written only beside a pass, and the line says so.
    if args.write_kept and a.failed:
        print("kept file NOT written — the gate failed; a kept file beside a FAIL gets loaded\n")
    elif args.write_kept:
        write_kept(args.write_kept, fieldnames, rows)


def main(argv: list[str] | None = None) -> int:
    p = _build_parser()
    args = p.parse_args(argv)
    lane = args.lane.strip().lower()
    refusal = flag_refusal(args)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2

    fieldnames, rows, empty = read_list(args.csv, bool(args.require_verdict))
    in_file = len(rows)
    if empty:  # PASS over zero rows reads as "this list may be enrolled"
        print(empty)
        return 0 if args.warn_only else 1

    lane, code = _precheck_enrollment_lanes(args, rows, fieldnames, lane)
    if code != 0:
        return code

    if not args.include_suppressed:
        before = len(rows)
        index = load_suppression_index(args.profile)
        rows = [r for r in rows if not (r.get("suppression") or "").strip() and not index.match(r)]
        if before != len(rows):
            print(f"suppressed: skipped {before - len(rows)} row(s) (ledger + column)\n")
    vstats = None
    if args.require_verdict:
        rows, vstats, code = _apply_verdict_filter(args, rows, fieldnames, lane)
        if code != 0:
            return code

    acked_domains, code = _collect_acked_domains(args)
    if code != 0:
        return code

    recorded_overrides: list[dict] = []
    a = audit_rows(
        rows,
        args.profile,
        fieldnames=fieldnames,
        acked=tuple(args.ack),
        budget=args.budget,
        as_of=args.as_of,
        lane=lane,
        signal_age_days=args.signal_age_days,
        acked_domains=acked_domains,
        recorded_overrides=recorded_overrides,
    )
    if not a.failed and recorded_overrides:
        record_relation_overrides(args.profile, recorded_overrides)
    _write_outputs(args, a, rows, fieldnames, vstats)
    final = pass_line(len(rows), in_file, args.write_kept) if args.require_verdict else "PASS"
    print(render(a, pass_text=final))
    if a.failed and not args.warn_only:
        return 1
    if args.strict and vstats and (vstats.cxo_dropped > 0 or vstats.cxo_unverified > 0):
        print(
            f"REFUSED (--strict): {vstats.cxo_dropped + vstats.cxo_unverified} CxO recipient(s) triaged from enrollment",
            file=sys.stderr,
        )
        return 2
    return 0
