"""CLI: list / generate / apply verbs.

PRD-101 PI-R4.1 Batch 6.6: split from the send_cards.py monolith; bodies verbatim.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..prospect_paths import sequences_dir
from ..send_cards_review_gate import render_apply_summary
from .apply import send_cards_apply
from .cards import generate_cards_page
from .gate import list_send_cards_accounts

__all__ = [
    "main",
]


# ── CLI ───────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gtm_core.send_cards",
        description="Outreach campaign review surface for Gate 2.",
    )
    sub = parser.add_subparsers(dest="cmd")

    # list subcommand
    list_p = sub.add_parser("list", help="list accounts in the approval queue")
    list_p.add_argument("--profile", required=True)

    # generate subcommand
    gen_p = sub.add_parser("generate", help="generate outreach campaign HTML review page")
    gen_p.add_argument("--profile", required=True)
    gen_p.add_argument("--wave", required=True)
    gen_p.add_argument("--out", type=Path, default=None)

    # apply subcommand
    apply_p = sub.add_parser("apply", help="apply reviewed card decisions and write enroll draft")
    apply_p.add_argument(
        "--export", required=True, type=Path, help="card decisions export JSON file"
    )
    apply_p.add_argument("--profile", default=None, help="active profile")
    apply_p.add_argument("--run-id", default=None, help="run ID for the enroll draft")

    # Allow top-level flags to fall back to generate
    parser.add_argument("--profile", default=None)
    parser.add_argument("--wave", default=None)
    parser.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.cmd == "list":
        for a in list_send_cards_accounts(args.profile):
            print(a)
        return 0

    if args.cmd == "apply":
        profile = args.profile or "default"
        try:
            res = send_cards_apply(args.export, profile=profile, run_id=args.run_id)
            return render_apply_summary(res)
        except Exception as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 2

    # default / generate
    profile = args.profile or "default"
    wave = args.wave or ""
    if not wave:
        print(
            "REFUSED: --wave is required to generate the outreach campaign review page",
            file=sys.stderr,
        )
        return 2

    cells_path = sequences_dir(profile) / f"send-cards-{wave}.json"
    if not cells_path.is_file():
        print(f"REFUSED: cells file not found: {cells_path}", file=sys.stderr)
        return 2

    try:
        cells_data = json.loads(cells_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"REFUSED: invalid cells file {cells_path}: {exc}", file=sys.stderr)
        return 2

    cells = cells_data.get("cards", cells_data) if isinstance(cells_data, dict) else cells_data
    if not isinstance(cells, list):
        print(
            f"REFUSED: invalid cells file {cells_path}: expected a list of cells", file=sys.stderr
        )
        return 2

    page_html = generate_cards_page(cells, stamp=wave, profile=profile)
    out_path = args.out or (sequences_dir(profile) / f"send-cards-{wave}.html")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page_html, encoding="utf-8")
    print(f"outreach-campaign generate: wrote review page for {len(cells)} cell(s) to {out_path}")
    return 0
