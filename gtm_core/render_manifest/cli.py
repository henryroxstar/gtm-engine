"""Command-line surface for render-manifest validation.

Split from render_manifest.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .load import validate_render_file
from .model import ManifestError

__all__ = [
    "main",
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gtm_core.render_manifest")
    sub = parser.add_subparsers(dest="cmd", required=True)
    validate = sub.add_parser("validate", help="Re-check an existing render-<ratio>.json")
    validate.add_argument("path", type=Path)
    validate.add_argument("--synthetic", action="store_true")
    validate.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="root a relative asset_path resolves against (default: CWD, matching the writer)",
    )
    args = parser.parse_args(argv)

    if args.cmd == "validate":
        try:
            validate_render_file(args.path, synthetic=args.synthetic, repo_root=args.repo_root)
        except ManifestError as exc:
            print(f"render-manifest: {exc}", file=sys.stderr)
            return 1
        print(f"render-manifest: {args.path} OK")
        return 0
    return 2
