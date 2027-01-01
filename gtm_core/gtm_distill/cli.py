"""``python -m gtm_core.gtm_distill`` command surface.

Split from gtm_distill.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from ..paths import resolve_content_root, resolve_profiles_root
from .content import distill_content
from .learnings import distill

__all__ = ["_all_profiles", "main"]


def _all_profiles(profiles_root: Path) -> list[str]:
    if not profiles_root.is_dir():
        return []
    return sorted(
        c.name for c in profiles_root.iterdir() if c.is_dir() and (c / "PROFILE.md").is_file()
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.gtm_distill",
        description="Distill the outcomes ledger into per-profile learnings and content models.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    dist_p = sub.add_parser(
        "distill", help="write outreach learnings note (content/<profile>/learnings/<period>.md)"
    )
    dist_p.add_argument("--profile", default=None)
    dist_p.add_argument("--all", action="store_true")
    dist_p.add_argument("--period", default=None, help="note label (default current YYYY-MM)")
    dist_p.add_argument(
        "--stage", action="store_true", help="also stage a learnings knowledge candidate"
    )
    dist_p.add_argument("--content-root", default=None)

    content_p = sub.add_parser(
        "distill-content",
        help="write content-performance model files (content/<profile>/models/*.json)",
    )
    content_p.add_argument("--profile", default=None)
    content_p.add_argument("--all", action="store_true")
    content_p.add_argument("--period", default=None, help="model label (default current YYYY-MM)")
    content_p.add_argument(
        "--since-month", default=None, help="filter outcomes to a YYYY-MM window"
    )
    content_p.add_argument(
        "--min-impressions", type=float, default=500, help="promote threshold (default 500)"
    )
    content_p.add_argument(
        "--lift", type=float, default=1.3, help="promote/demote lift factor (default 1.3)"
    )
    content_p.add_argument("--content-root", default=None)

    args = parser.parse_args(argv)

    content_root = (
        Path(args.content_root).expanduser().resolve()
        if args.content_root
        else resolve_content_root()
    )

    if args.command == "distill":
        if args.all:
            profiles = _all_profiles(resolve_profiles_root())
        elif args.profile:
            profiles = [args.profile]
        else:
            raise SystemExit("[gtm-distill] pass --profile <slug> or --all")
        for profile in profiles:
            path = distill(content_root, profile, period=args.period, stage=args.stage)
            print(f"wrote {path}")
        return 0

    # distill-content
    if args.all:
        profiles = _all_profiles(resolve_profiles_root())
    elif args.profile:
        profiles = [args.profile]
    else:
        raise SystemExit("[gtm-distill] pass --profile <slug> or --all")
    for profile in profiles:
        paths = distill_content(
            content_root,
            profile,
            period=args.period,
            since_month=args.since_month,
            min_impressions=args.min_impressions,
            lift=args.lift,
        )
        for name, path in paths.items():
            print(f"wrote {name}: {path}")
    return 0
