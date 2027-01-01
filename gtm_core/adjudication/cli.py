from __future__ import annotations

import argparse
from pathlib import Path

from ._cli_commands import COMMANDS, _known_from
from .model import DEFAULT_STRATA
from .repair import REPAIR_ATTEMPT_CAP
from .report import REGENERATION_CAP, regeneration_count

__all__ = ["REGENERATION_CAP", "_known_from", "main", "regeneration_count"]


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gtm_core.adjudication",
        description=(
            "The reading pass as a ranker: sample a list so the read covers it, record "
            "a verdict per email, rank the send order, and separate defect classes that "
            "need a NEW rule from ones an existing rule should already have caught. "
            "Never a gate — nothing here blocks a send."
        ),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("sample", help="pick a covering sample to read")
    sp.add_argument("--csv", required=True, type=Path)
    sp.add_argument("-n", type=int, default=30)
    sp.add_argument("--axes", default=",".join(DEFAULT_STRATA))
    sp.add_argument("--out", type=Path, help="write the sample as CSV (default: stdout summary)")

    cp = sub.add_parser("coverage", help="what the read covered, and what it did not")
    cp.add_argument("--csv", required=True, type=Path)
    cp.add_argument("--records", required=True, type=Path)
    cp.add_argument("--axes", default=",".join(DEFAULT_STRATA))

    rp = sub.add_parser("rank", help="send order from the recorded verdicts")
    rp.add_argument("--records", required=True, type=Path)
    rp.add_argument("--top", type=int, default=0, help="print only the first N")

    np_ = sub.add_parser("novel", help="classes that need a new rule vs. an inert one")
    np_.add_argument("--records", required=True, type=Path)
    np_.add_argument("--known", action="append", default=[], metavar="RULE")
    np_.add_argument("--known-file", type=Path, help="one rule name per line")

    drp = sub.add_parser(
        "defect-report", help="per-source defect classes + operator guidance → markdown"
    )
    drp.add_argument("--records", required=True, type=Path, nargs="+")
    drp.add_argument("--known-file", type=Path, help="one linter rule name per line (--list-rules)")
    drp.add_argument("--feedback", type=Path, help="operator-feedback.jsonl from the hold queue")
    drp.add_argument("--out", required=True, type=Path, help="must be under the content root (PII)")
    drp.add_argument("--content-root", type=Path, default=None)

    rgp = sub.add_parser(
        "regen-count", help="how many times a spec was regenerated; refuses at the cap"
    )
    rgp.add_argument("--spec", required=True, type=Path)
    rgp.add_argument("--cap", type=int, default=REGENERATION_CAP)

    rqp = sub.add_parser(
        "require-qa",
        help="refuse staging without a merge-render QA record for the spec's CURRENT bytes",
    )
    rqp.add_argument("--spec", required=True, type=Path)
    rqp.add_argument("--qa-dir", required=True, type=Path)
    # The unit of a merge-render run is (spec x csv). Without this the gate answers a
    # weaker question than the caller is asking — see require_qa's docstring.
    rqp.add_argument("--csv", type=Path, help="the list to be staged; matched by hash too")

    qp = sub.add_parser(
        "repair-queue",
        help="rows needing another repair pass — and the ones that must NOT get one",
    )
    qp.add_argument("--records", required=True, type=Path)
    qp.add_argument("--cap", type=int, default=REPAIR_ATTEMPT_CAP)
    qp.add_argument("--out", type=Path, help="write the eligible rows as JSONL")

    tp = sub.add_parser(
        "tally",
        help="tally independent judging runs of the same pool by (email, touch) — "
        "reports a send-count RANGE, never a single number",
    )
    tp.add_argument("--records", required=True, type=Path, nargs="+", help="one file per run")
    tp.add_argument("--out", required=True, type=Path, help="write per-unit tally rows as JSONL")
    tp.add_argument(
        "--max-contested",
        type=float,
        default=0.10,
        help="exit 1 (file is still written) when this fraction of units have no majority",
    )
    tp.add_argument(
        "--group-by",
        choices=("email", "row_id"),
        default="email",
        help="grouping key; row_id is refused unless every record's row_id is already "
        "stable per (email, touch) — see unstable_row_id()",
    )

    dp = sub.add_parser(
        "disposal",
        help="where the NON-send rows went — fails on stranded re-angles and misfiled drops",
    )
    dp.add_argument("--records", required=True, type=Path, nargs="+")
    dp.add_argument(
        "--accounted-for",
        type=Path,
        help="file of emails (one per line) that were queued, enrolled, or explicitly retired",
    )
    dp.add_argument("--cap", type=int, default=REPAIR_ATTEMPT_CAP)

    cop = sub.add_parser(
        "check-complete",
        help="fail unless there is a record for EVERY row — the partial-batch guard",
    )
    cop.add_argument("--csv", required=True, type=Path)
    cop.add_argument("--records", required=True, type=Path)

    wv = sub.add_parser(
        "write-verdicts",
        help="write recorded verdicts into a CSV's judge_verdict columns (never `verdict`, "
        "which is the researcher's)",
    )
    wv.add_argument("--csv", required=True, type=Path)
    wv.add_argument("--records", required=True, type=Path)
    wv.add_argument("--out", required=True, type=Path)
    wv.add_argument(
        "--profile",
        default="",
        help="stamp judge_calibrated from this profile's NEWEST sealed holdout: true only when "
        "`eval_calibration score` recorded a PASS against it; omitted leaves it blank, which "
        "reads as 'never checked' rather than 'checked and failed'",
    )

    return p


def main(argv: list[str] | None = None) -> int:
    p = _build_parser()
    args = p.parse_args(argv)
    return COMMANDS[args.cmd](args)
