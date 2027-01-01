"""Command-line entrypoint for the preflight report.

Split from preflight_report.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

from ..finding_budget import (
    WARN_BUDGET,
)
from .render import render, write_report
from .report import run_preflight

__all__ = [
    "main",
]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m gtm_core.preflight_report",
        description="Run every deterministic content gate as a precondition. Costs nothing.",
    )
    p.add_argument("--profile", required=True)
    p.add_argument(
        "--product",
        default=None,
        help="product this run is for; required once the profile has a second product",
    )
    p.add_argument("--content-root", default=None, type=Path)
    p.add_argument("--profiles-root", default=None, type=Path)
    p.add_argument(
        "--ack",
        action="append",
        default=[],
        metavar="RULE",
        help="accept one warning class for this run (repeatable, never a blanket pass)",
    )
    p.add_argument(
        "--budget",
        type=int,
        default=WARN_BUDGET,
        help=f"unacknowledged warnings enumerable before the gate blocks (default {WARN_BUDGET})",
    )
    p.add_argument(
        "--as-of",
        type=datetime.date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="pin today's date for freshness checks (tests, replays)",
    )
    p.add_argument("--json", action="store_true", help="emit the report as JSON on stdout")
    p.add_argument("--no-write", action="store_true", help="do not write the report to disk")
    p.add_argument(
        "--warn-only", action="store_true", help="always exit 0 (observation, not a gate)"
    )
    args = p.parse_args(argv)

    report = run_preflight(
        args.profile,
        content_root=args.content_root,
        profiles_root=args.profiles_root,
        acked=tuple(args.ack),
        product=args.product,
        budget=args.budget,
        as_of=args.as_of,
    )
    if not args.no_write:
        path = write_report(report, content_root=args.content_root)
        if not args.json:
            print(f"report: {path}", file=sys.stderr)
    if args.json:
        json.dump(report.to_dict(), sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        print(render(report))
    return 0 if args.warn_only else report.exit_code
