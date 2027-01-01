"""Command-line surface for knowledge staging.

Split from knowledge_staging.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from .. import run_scope
from ..paths import PathConfig, resolve_content_root, resolve_profiles_root
from .deletion import delete
from .paths import resolve_product_topic, staged_path
from .promotion import promote, promote_all
from .snapshot import restore
from .staging import diff, diff_all, list_staged, stage

__all__ = [
    "main",
]


# --- CLI ----------------------------------------------------------------------


def _run_diff(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    profiles_root: Path,
    content_root: Path,
) -> int:
    if bool(args.all_topics) == bool(args.topic):
        parser.error("diff requires exactly one of --topic or --all")
    if args.all_topics:
        diffs = diff_all(profiles_root, content_root, args.profile, product=args.product)
        if not diffs:
            print(f"0 staged candidate(s) for {args.profile}")
            return 0
        for topic_name, body in diffs.items():
            print(f"=== {topic_name} ===")
            print(body if body else "(no change vs live)")
        return 0
    out = diff(profiles_root, content_root, args.profile, args.topic, product=args.product)
    print(out if out else "(no change vs live)")
    return 0


def _run_promote(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    profiles_root: Path,
    content_root: Path,
) -> int:
    if bool(args.all_topics) == bool(args.topic):
        parser.error("promote requires either --all or one or more --topic flags")
    if args.all_topics or len(args.topic) > 1:
        res = promote_all(
            profiles_root,
            content_root,
            args.profile,
            today=date.today(),
            topics=None if args.all_topics else args.topic,
            source=args.source,
            product=args.product,
        )
        if not res.promoted:
            print(f"0 staged candidate(s) for {args.profile}")
            return 0
        for eff_topic, target in res.promoted:
            print(f"promoted {args.profile}/{eff_topic} -> {target}")
        for scope_name, matrix_status in sorted(res.hook_matrix.items()):
            print(f"hook_matrix ({scope_name}): {matrix_status}")
        return 0
    eff_topic = resolve_product_topic(
        args.profile, args.topic[0], args.product, profiles_root=profiles_root
    )
    target = promote(
        profiles_root,
        content_root,
        args.profile,
        eff_topic,
        today=date.today(),
        source=args.source,
    )
    print(f"promoted {args.profile}/{eff_topic} -> {target}")
    return 0


def main(argv: list[str] | None = None) -> int:  # noqa: C901, PLR0911 — one early return per verb
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.knowledge_staging",
        description="Review + promote staged knowledge refreshes (the operator gate).",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("list", "path", "diff", "promote", "restore", "stage", "delete"):
        sp = sub.add_parser(name, allow_abbrev=False)
        sp.add_argument("--profile", required=True)
        sp.add_argument(
            "--product",
            default=None,
            help="Confine staging/promotion to products/<slug>/ (refuses default/company-wide path)",
        )
        if name in ("path", "restore", "stage", "delete"):
            sp.add_argument("--topic", required=True)
        if name == "diff":
            sp.add_argument("--topic", default=None)
            sp.add_argument("--all", dest="all_topics", action="store_true")
        if name == "promote":
            sp.add_argument("--topic", action="append", default=[])
            sp.add_argument("--all", dest="all_topics", action="store_true")
            sp.add_argument("--source", default=None, help="override the source: provenance field")
        if name == "restore":
            sp.add_argument(
                "--snapshot", default=None, help="optional snapshot filename to restore"
            )
        if name == "stage":
            sp.add_argument(
                "--from", dest="from_file", required=True, help="candidate file to stage"
            )
        sp.add_argument("--profiles-root", default=None)
        sp.add_argument("--content-root", default=None)
    args = parser.parse_args(argv)

    profiles_root = (
        Path(args.profiles_root).expanduser().resolve()
        if args.profiles_root
        else resolve_profiles_root()
    )
    content_root = (
        Path(args.content_root).expanduser().resolve()
        if args.content_root
        else resolve_content_root()
    )
    _ = PathConfig  # (kept import parity with sibling CLIs; env override already applied above)

    if args.cmd == "path":
        print(
            staged_path(
                content_root,
                args.profile,
                args.topic,
                product=args.product,
                profiles_root=profiles_root,
            )
        )
        return 0

    if args.cmd == "list":
        staged = list_staged(
            content_root, args.profile, product=args.product, profiles_root=profiles_root
        )
        print(f"{len(staged)} staged candidate(s) for {args.profile}:")
        for t in staged:
            print(f"  - {t}")
        return 0

    if args.cmd == "diff":
        return _run_diff(parser, args, profiles_root, content_root)

    if args.cmd == "stage":
        from_p = Path(args.from_file).expanduser().resolve()
        if not from_p.is_file():
            print(f"Error: file not found: {from_p}", file=sys.stderr)
            return 1
        try:
            staged_p = stage(
                content_root,
                args.profile,
                args.topic,
                from_p.read_text(encoding="utf-8"),
                product=args.product,
                profiles_root=profiles_root,
            )
        except ValueError as exc:  # a candidate the topic's shape gate refuses; fix and re-stage
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        print(staged_p)
        return 0

    if args.cmd == "delete":
        try:
            gone = delete(
                profiles_root,
                content_root,
                args.profile,
                args.topic,
                product=args.product,
            )
        except FileNotFoundError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        except (run_scope.ScopeError, ValueError) as exc:
            print(
                f"[knowledge_staging] code: {getattr(exc, 'code', 'topic-unsafe')}", file=sys.stderr
            )
            print(str(exc), file=sys.stderr)
            return 2
        print(f"deleted {gone}")
        return 0

    if args.cmd == "restore":
        eff_topic = resolve_product_topic(
            args.profile, args.topic, args.product, profiles_root=profiles_root
        )
        src = restore(
            profiles_root,
            content_root,
            args.profile,
            eff_topic,
            snapshot_file=args.snapshot,
        )
        print(f"restored {args.profile}/{eff_topic} from {src.name}")
        return 0

    return _run_promote(parser, args, profiles_root, content_root)
