"""Command-line surface for the outcomes ledger.

Split from outcomes.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from ..paths import resolve_content_root
from .attribute import attribute, unattributed
from .ledger import append_outcome, outcomes_path, read_outcomes
from .summarize import summarize

__all__ = [
    "_all_profiles",
    "main",
]


# --- CLI ----------------------------------------------------------------------


def _all_profiles(profiles_root: Path) -> list[str]:
    if not profiles_root.is_dir():
        return []
    return sorted(
        c.name for c in profiles_root.iterdir() if c.is_dir() and (c / "PROFILE.md").is_file()
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.outcomes",
        description="Append/summarize the GTM outcomes ledger (the closed-loop capture tier).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    ap = sub.add_parser("append", help="append one outcome record")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--channel", required=True)
    ap.add_argument("--outcome", required=True)
    ap.add_argument("--ref", default=None)
    ap.add_argument("--account", default=None)
    ap.add_argument("--tag", action="append", default=[], help="repeatable (angle/persona/segment)")
    ap.add_argument("--value", type=float, default=1.0)
    ap.add_argument(
        "--meta",
        default=None,
        help="optional JSON object of extra context, e.g. '{\"virality_index\": 62}' — never a "
        "substitute for --tag: meta is not queryable by the correlator, tags are",
    )
    ap.add_argument("--content-root", default=None)

    sp = sub.add_parser("summary", help="aggregate outcomes by channel + tag")
    sp.add_argument("--profile", default=None)
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--month", default=None, help="filter to a YYYY-MM window")
    sp.add_argument(
        "--since", default=None, metavar="YYYY-MM-DD", help="keep rows on or after this date"
    )
    sp.add_argument(
        "--days",
        type=int,
        default=None,
        help="keep the last N days (a week-to-date read; --since computed from --as-of)",
    )
    sp.add_argument(
        "--as-of",
        default=None,
        metavar="YYYY-MM-DD",
        help="pin today's date for --days (tests, replays)",
    )
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--content-root", default=None)

    at = sub.add_parser("attribute", help="record a finished video asset as published")
    at.add_argument("--profile", required=True)
    at.add_argument("--finish", required=True, type=Path, help="Path to finish-<ratio>.json")
    at.add_argument("--render", default=None, type=Path, help="Path to render-<ratio>.json")
    at.add_argument("--channel", default="linkedin")
    at.add_argument("--ref", default=None, help="Provider post id/permalink")
    at.add_argument(
        "--would-post",
        default=None,
        choices=("true", "false"),
        help="The would-post binary — was this asset actually fit to ship?",
    )
    at.add_argument("--tag", action="append", default=[], help="repeatable")
    at.add_argument("--score", default=None, type=Path, help="Path to score.json (optional)")
    at.add_argument("--content-root", default=None)
    at.add_argument("--repo-root", default=None, help="Base dir for relative manifest paths.")

    un = sub.add_parser("unattributed", help="list finished assets with no published row")
    un.add_argument("--profile", required=True)
    un.add_argument("--days", type=int, default=14, help="Recency window (default 14).")
    un.add_argument("--json", action="store_true")
    un.add_argument("--content-root", default=None)
    un.add_argument("--repo-root", default=None)
    return parser


def _cmd_append(args, content_root: Path) -> int:
    record = {
        "channel": args.channel,
        "outcome": args.outcome,
        "value": args.value,
        "tags": args.tag,
    }
    if args.ref:
        record["ref"] = args.ref
    if args.account:
        record["account"] = args.account
    if args.meta:
        try:
            meta = json.loads(args.meta)
        except json.JSONDecodeError as exc:
            print(f"[outcomes] --meta is not valid JSON: {exc}")
            return 2
        if not isinstance(meta, dict):
            print("[outcomes] --meta must be a JSON object")
            return 2
        record["meta"] = meta
    try:
        append_outcome(content_root, args.profile, record)
    except ValueError as exc:
        print(f"[outcomes] {exc}")
        return 2
    print(f"appended outcome to {outcomes_path(content_root, args.profile)}")
    return 0


def _cmd_attribute(args, content_root: Path) -> int:
    repo_root = Path(args.repo_root).expanduser().resolve() if args.repo_root else None
    would_post = {"true": True, "false": False}.get(args.would_post)
    try:
        record = attribute(
            content_root,
            args.profile,
            finish_path=args.finish,
            render_path=args.render,
            channel=args.channel,
            ref=args.ref,
            would_post=would_post,
            tags=args.tag,
            score_path=args.score,
            repo_root=repo_root,
        )
    except ValueError as exc:
        print(f"[outcomes] {exc}")
        return 2
    print(json.dumps(record, ensure_ascii=False))
    return 0


def _cmd_unattributed(args, content_root: Path) -> int:
    repo_root = Path(args.repo_root).expanduser().resolve() if args.repo_root else None
    gaps = unattributed(content_root, args.profile, days=args.days, repo_root=repo_root)
    if args.json:
        print(json.dumps(gaps, indent=2))
        return 0
    if not gaps:
        print(f"[outcomes] {args.profile}: nothing unattributed in the last {args.days}d")
        return 0
    for g in gaps:
        print(f"{g['slug']}  {g['ratio']}  {g['finish_path']}")
    return 0


def _cmd_summary(args, content_root: Path) -> int:
    if args.all:
        from ..paths import resolve_profiles_root

        profiles = _all_profiles(resolve_profiles_root())
    elif args.profile:
        profiles = [args.profile]
    else:
        raise SystemExit("[outcomes] pass --profile <slug> or --all")

    since = args.since
    if args.days is not None:
        as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
        # Inclusive of today: `--days 7` on a Wednesday is Thu..Wed, the week an AE is
        # actually in the middle of, not the seven days ending yesterday.
        since = (as_of - timedelta(days=args.days - 1)).isoformat()
    payload = {
        p: summarize(read_outcomes(content_root, p, since_month=args.month, since=since))
        for p in profiles
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    for profile, s in payload.items():
        t = s["totals"]
        print(
            f"\nprofile: {profile} — reply_rate={t['reply_rate']} meeting_rate={t['meeting_rate']}"
        )
        for tag, b in s["by_tag"].items():
            print(
                f"  tag {tag:<18} sent={b['sent']:g} replies={b['replies']:g} rate={b['reply_rate']}"
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    content_root = (
        Path(args.content_root).expanduser().resolve()
        if args.content_root
        else resolve_content_root()
    )

    if args.cmd == "append":
        return _cmd_append(args, content_root)
    if args.cmd == "attribute":
        return _cmd_attribute(args, content_root)
    if args.cmd == "unattributed":
        return _cmd_unattributed(args, content_root)
    # summary
    return _cmd_summary(args, content_root)
