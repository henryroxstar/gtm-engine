"""``python -m gtm_core.hooks`` command surface.

Split from hooks.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..paths import resolve_profiles_root
from .ops import (
    add_candidate,
    demote_hook,
    is_fatigued,
    list_hooks,
    promote_hook,
    promote_hooks_toml,
    revive_hook,
)
from .schema import Hook
from .store import load_hooks, migrate_from_matrix

__all__ = ["main", "_main"]


def main(argv: list[str] | None = None) -> int:
    from .. import run_scope

    try:
        return _main(argv)
    except run_scope.ScopeError as exc:  # a dropped or unusable product: one line, not a traceback
        print(f"[hooks] {exc}", file=sys.stderr)
        return 2


def _build_parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--profile", required=True)
    shared.add_argument("--product", default=None)
    shared.add_argument("--profiles-root", default=None)
    shared.add_argument("--content-root", default=None)

    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.hooks",
        description="Hook Library engine: load, save, migrate, and manage hooks.toml.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("migrate", parents=[shared], help="draft hooks.toml from hook-matrix.md")
    sub.add_parser("promote-hooks-toml", parents=[shared], help="make hooks.toml authoritative")

    list_p = sub.add_parser("list", parents=[shared], help="list hooks")
    list_p.add_argument("--status", default=None)
    list_p.add_argument("--format", default=None)
    list_p.add_argument("--include-candidates", action="store_true")

    add_p = sub.add_parser("add-candidate", parents=[shared], help="append a candidate hook")
    add_p.add_argument("--json", required=True, help="hook JSON payload")

    sub.add_parser("fatigued", parents=[shared], help="list fatigued hooks")

    promote_p = sub.add_parser("promote", parents=[shared], help="promote a hook to proven")
    promote_p.add_argument("--hook", required=True)
    promote_p.add_argument("--evidence", required=True)

    demote_p = sub.add_parser("demote", parents=[shared], help="demote a hook to test")
    demote_p.add_argument("--hook", required=True)
    demote_p.add_argument("--evidence", required=True)

    revive_p = sub.add_parser("revive", parents=[shared], help="revive a fatigued hook")
    revive_p.add_argument("--hook", required=True)
    revive_p.add_argument("--evidence", default="operator revived from cockpit")
    return parser


def _list_fatigued(bank, content_root: Path, profile: str) -> None:
    for h in bank.hooks:
        if h.status == "candidate":
            continue
        if is_fatigued(content_root, profile, h.id, bank):
            print(f"{h.id}\tfatigued")


def _dispatch_bank_cmd(args, bank, profiles_root: Path, content_root: Path | None) -> int:
    if args.cmd == "list":
        hooks = list_hooks(
            bank,
            status=args.status,
            format=args.format,
            include_candidates=args.include_candidates,
        )
        for h in hooks:
            print(f"{h.id}\t{h.status}\t{','.join(h.formats)}\t{h.angle[:80]}")
        return 0

    if args.cmd == "add-candidate":
        if content_root is None:
            raise SystemExit("[hooks] --content-root required for add-candidate")
        payload = json.loads(args.json)
        hook = Hook.from_raw(payload)
        path = add_candidate(
            profiles_root, args.profile, hook, product=args.product, content_root=content_root
        )
        print(f"added candidate {hook.id}: {path}")
        return 0

    if args.cmd == "fatigued":
        if content_root is None:
            raise SystemExit("[hooks] --content-root required for fatigued check")
        _list_fatigued(bank, content_root, args.profile)
        return 0

    if args.cmd == "promote":
        if content_root is None:
            raise SystemExit("[hooks] --content-root required for promote")
        hook = promote_hook(
            profiles_root,
            content_root,
            args.profile,
            args.hook,
            args.evidence,
            product=args.product,
        )
        print(f"{hook.id}\tpromoted to {hook.status}")
        return 0

    if args.cmd == "demote":
        if content_root is None:
            raise SystemExit("[hooks] --content-root required for demote")
        hook = demote_hook(
            profiles_root,
            content_root,
            args.profile,
            args.hook,
            args.evidence,
            product=args.product,
        )
        print(f"{hook.id}\tdemoted to {hook.status}")
        return 0

    if args.cmd == "revive":
        if content_root is None:
            raise SystemExit("[hooks] --content-root required for revive")
        hook = revive_hook(
            profiles_root,
            content_root,
            args.profile,
            args.hook,
            args.evidence,
            product=args.product,
        )
        print(f"{hook.id}\trevived")
        return 0

    return 2


def _main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    profiles_root = (
        Path(args.profiles_root).expanduser().resolve()
        if args.profiles_root
        else resolve_profiles_root()
    )
    content_root = Path(args.content_root).expanduser().resolve() if args.content_root else None

    if args.cmd == "migrate":
        path = migrate_from_matrix(profiles_root, args.profile, product=args.product)
        print(f"wrote draft {path}")
        return 0

    if args.cmd == "promote-hooks-toml":
        path = promote_hooks_toml(profiles_root, args.profile, product=args.product)
        print(f"hooks.toml is now authoritative: {path}")
        return 0

    bank = load_hooks(profiles_root, args.profile, product=args.product)
    return _dispatch_bank_cmd(args, bank, profiles_root, content_root)
