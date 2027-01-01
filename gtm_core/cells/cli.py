"""Command-line surface for the cell map.

Split from cells.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .build import build_cells

__all__ = [
    "_cli",
]


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Learning cells for a profile's sequences.")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--content-root", default=None)
    ap.add_argument("--format", choices=("json", "text"), default="json")
    ap.add_argument(
        "--baseline",
        type=float,
        default=0.059,
        help="reply-rate baseline the detectable-lift column is read against",
    )
    args = ap.parse_args(argv)
    root = Path(args.content_root) if args.content_root else None

    from gtm_core.outcomes import read_outcomes
    from gtm_core.paths import resolve_content_root

    rows = read_outcomes(root or resolve_content_root(), args.profile)
    model = build_cells(args.profile, root, outcome_rows=rows, baseline=args.baseline)

    if args.format == "json":
        print(json.dumps(model, indent=2))
        return 0

    if not model["cells"]:
        print("no cells — is sequences/cells.toml present?")
        return 1
    print(f"{'cell':52} {'enrol':>6} {'send':>6} {'sent':>6} {'repl':>5} {'rate':>7}  lift")
    for c in model["cells"]:
        rate = "—" if c["reply_rate"] is None else f"{c['reply_rate']:.1%}"
        lift = "—" if c["detectable_lift"] is None else f"{c['detectable_lift']}x"
        print(
            f"{c['cell_id']:52} {c['enrolled']:>6} {c['sendable']:>6} "
            f"{int(c['sent']):>6} {int(c['replied']):>5} {rate:>7}  {lift}"
        )
    if model["confounded"]:
        print("\n⚠️  no two cells differ in exactly one dimension — nothing here is comparable")
    if model["by_lane"]:
        print(f"\n{'lane':14} {'enrol':>6} {'sent':>6} {'repl':>5} {'rate':>7}  ci95")
        for b in model["by_lane"].values():
            rate = "—" if b["reply_rate"] is None else f"{b['reply_rate']:.1%}"
            ci = "—" if not b["ci95"] else f"{b['ci95'][0]:.1%}–{b['ci95'][1]:.1%}"
            print(
                f"{b['lane']:14} {b['enrolled']:>6} {int(b['sent']):>6} {int(b['replied']):>5} {rate:>7}  {ci}"
            )
        if all(b["sent"] == 0 for b in model["by_lane"].values()):
            print(
                "  no `sent` rows on file — run `python -m gtm_core.sequencer_sends` before reading rates"
            )
    for o in model["overlaps"]:
        print(
            f"\n⚠️  {o['emails']} address(es) enrolled in both {o['first']} and {o['also_in']} — replies attribute to the first"
        )
    return 0
