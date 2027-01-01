"""Declare a product on an existing company — append ONE entry to ``PROFILE.md``'s ``products`` list.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
The first line is the pre-split module docstring's: _cli derives the CLI description
from it, so it must not change.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .. import run_scope
from ..product_manifest import PRODUCT_DERIVED, PRODUCT_REQUIRED
from ..run_scope import ScopeError
from .add import add
from .edit import edit
from .remove import remove
from .validate import NEXT_STEP

__all__ = [
    "declared_wording",
    "_Parser",
    "_cli",
]


def declared_wording(slug: str) -> str:
    """The sentence the CLI prints: why a just-declared product is not selectable yet."""
    files = sorted(PRODUCT_REQUIRED - PRODUCT_DERIVED)
    return f"{slug} declared; not selectable until it has: {', '.join(files)}"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # usage errors must not share exit 2 with a refusal
        self.print_usage(sys.stderr)
        self.exit(64, f"{self.prog}: error: {message}\n")


def _cli(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="gtm_core.product_declare", description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    a = sub.add_parser("add", help="declare a product in PROFILE.md")
    a.add_argument("--profile", required=True)
    a.add_argument("--slug", required=True)
    a.add_argument("--name", required=True)
    a.add_argument("--capability", action="append", default=[])
    a.add_argument("--profiles-root", required=True, type=Path)
    a.add_argument("--content-root", required=True, type=Path)
    e = sub.add_parser("edit", help="change a product's name and/or capabilities")
    e.add_argument("--profile", required=True)
    e.add_argument("--slug", required=True)
    e.add_argument("--name", default=None)
    caps = e.add_mutually_exclusive_group()
    caps.add_argument("--capability", action="append", default=None)
    caps.add_argument("--clear-capabilities", action="store_true")
    e.add_argument("--profiles-root", required=True, type=Path)
    e.add_argument("--content-root", required=True, type=Path)
    r = sub.add_parser("remove", help="remove a product: its entry, folder and staged files")
    r.add_argument("--profile", required=True)
    r.add_argument("--slug", required=True)
    r.add_argument("--next-default", default=None)
    r.add_argument("--profiles-root", required=True, type=Path)
    r.add_argument("--content-root", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.verb == "edit":
            edit(
                args.profile,
                args.slug,
                name=args.name,
                capabilities=[] if args.clear_capabilities else args.capability,
                profiles_root=args.profiles_root,
                content_root=args.content_root,
            )
            print(f"{args.slug} edited.")
            return 0
        if args.verb == "remove":
            gone = remove(
                args.profile,
                args.slug,
                args.next_default,
                profiles_root=args.profiles_root,
                content_root=args.content_root,
            )
            print(f"{gone.slug} removed; the default product is {gone.default_product or 'unset'}.")
            return 0
        add(
            args.profile,
            args.slug,
            args.name,
            tuple(args.capability),
            profiles_root=args.profiles_root,
            content_root=args.content_root,
        )
    except ScopeError as exc:
        print(f"[product_declare] code: {exc.code}", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        print(f"Next: {NEXT_STEP.get(exc.code, 'Nothing was changed.')}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(
            f"[product_declare] could not write PROFILE.md ({type(exc).__name__}).", file=sys.stderr
        )
        return 1
    shown = run_scope._clean(args.name)
    print(f"{args.slug} ({shown}) {declared_wording(args.slug)}.")
    print(f"Next: learn --product {args.slug}  (company: {args.profile})")
    return 0
