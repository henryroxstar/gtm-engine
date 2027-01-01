"""``python -m gtm_core.prospects_state`` command surface.

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .merge import upsert_latest
from .mutate import mutate_account
from .storage import _snapshot_dir, restore, snapshot

__all__ = ["_cli", "scoped_product", "_dispatch"]


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gtm_core.prospects_state")
    sub = ap.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser(
        "merge", help="merge an items JSON file into latest.json (snapshot + shrink-guard)"
    )
    m.add_argument("--profile", required=True)
    m.add_argument("--items", required=True, help="path to a JSON array of item objects")
    m.add_argument("--source-run", required=True)
    m.add_argument("--generated-at", default=None)
    m.add_argument(
        "--allow-shrink",
        action="store_true",
        help="override the shrink tripwire (only if the merge would legitimately reduce the item count)",
    )
    m.add_argument(
        "--product",
        default=None,
        help="product this run is for; required once the profile has a second product",
    )
    m.add_argument(
        "--identity-only",
        action="store_true",
        help="second product: write identity and contact fields, drop fit fields",
    )

    s = sub.add_parser("snapshot", help="take a manual snapshot of latest.json")
    s.add_argument("--profile", required=True)

    r = sub.add_parser("restore", help="restore latest.json from a snapshot (newest by default)")
    r.add_argument("--profile", required=True)
    r.add_argument("--from", dest="snapshot_file", default=None)
    r.add_argument(
        "--product",
        default=None,
        help="product this run is for; a second product may not restore the shared ledger",
    )

    ls = sub.add_parser("list-snapshots", help="list available snapshots")
    ls.add_argument("--profile", required=True)

    mut = sub.add_parser("mutate", help="mutate arbitrary fields on a specific account")
    mut.add_argument("--profile", required=True)
    mut.add_argument("--account", required=True, help="account slug, id, or domain")
    mut.add_argument(
        "--set", action="append", required=True, help="key=value to set (e.g., verdict=drop)"
    )
    mut.add_argument(
        "--reason", default="", help="reason, sets verdict_reason if verdict is mutated"
    )
    mut.add_argument(
        "--product",
        default=None,
        help="product this run is for; required once the profile has a second product",
    )

    args = ap.parse_args(argv)
    try:
        return _dispatch(args)
    except ValueError as exc:
        # A refused write (bad vocabulary value, shrink tripwire, ...): one line naming the
        # cause, not a traceback — matches prospects_import.py's top-level convention.
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def scoped_product(profile: str, product: str | None) -> str | None:
    """The CLI's product, validated by the run scope.

    On a profile with a second product a missing ``--product`` refuses (``ProductRequired`` is a
    ``ValueError``, so the CLI prints one line and exits 2): each CLI call is its own process, and
    a dropped flag must not become a default-product write. On any other profile it is a no-op.
    """
    from gtm_core import run_scope

    scope = run_scope.require(profile, product)
    return scope.product if product is not None else None


def _dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "merge":
        items = json.loads(Path(args.items).read_text(encoding="utf-8"))
        if not isinstance(items, list):
            print("ERROR: --items must be a JSON array", file=sys.stderr)
            return 2
        summary = upsert_latest(
            args.profile,
            items,
            args.source_run,
            generated_at=args.generated_at,
            allow_shrink=args.allow_shrink,
            product=scoped_product(args.profile, args.product),
            identity_only=args.identity_only,
        )
        # A vocabulary refusal never aborts the merge (R7) — it must still be VISIBLE (R5's
        # error-copy contract), so an interactive operator sees exactly which rows were
        # blanked instead of finding out only when the send list looks short.
        for refusal in summary.get("vocab_refused", []):
            print(refusal["reason"], file=sys.stderr)
        print(json.dumps(summary, indent=2))
        return 0

    if args.cmd == "snapshot":
        snap = snapshot(args.profile)
        print(snap or "(no latest.json to snapshot)")
        return 0

    if args.cmd == "restore":
        src = restore(
            args.profile, args.snapshot_file, product=scoped_product(args.profile, args.product)
        )
        print(f"restored latest.json from {src}")
        return 0

    if args.cmd == "list-snapshots":
        snap_dir = _snapshot_dir(args.profile)
        for s in sorted(snap_dir.glob("latest-*.json")):
            print(s)
        return 0

    if args.cmd == "mutate":
        updates = {}
        for s in args.set:
            if "=" not in s:
                print(f"ERROR: --set must be key=value, got {s}", file=sys.stderr)
                return 2
            k, v = s.split("=", 1)
            updates[k.strip()] = v.strip()
        if args.reason and "verdict" in updates:
            updates["verdict_reason"] = args.reason
        if "verdict" in updates:
            # Research setting a verdict by hand dates it; `prospects_consolidate` lifts a
            # pool row's re-angle to send only on a stamp newer than the row's.
            updates.setdefault("verdict_on", datetime.now().date().isoformat())
        summary = mutate_account(
            args.profile,
            args.account,
            updates,
            product=scoped_product(args.profile, args.product),
        )
        print(json.dumps(summary, indent=2))
        return 0

    return 1
