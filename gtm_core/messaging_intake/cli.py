"""CLI: parse / export / stage / readiness verbs.

PRD-101 PI-R4.1 Batch 6.6: split from the messaging_intake.py monolith; bodies verbatim
except the parser ``prog``, pinned to the pre-split ``-m`` usage line so --help is unchanged.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .. import run_scope
from .export import export_profile_to_markdown
from .parse import parse_intake_markdown, validate_intake_document
from .readiness import describe_product_readiness
from .staging import stage_intake

__all__ = [
    "_cli_stage",
    "_cli_readiness",
    "main",
]


# --- CLI ----------------------------------------------------------------------


def _cli_stage(args: argparse.Namespace) -> None:
    try:
        staged, backup = stage_intake(
            args.profile,
            args.file,
            content_root=args.content_root,
            profiles_root=args.profiles_root,
            auto_backup=not args.no_backup,
            product=args.product,
        )
    except Exception as exc:
        print(f"Error staging intake: {exc}", file=sys.stderr)
        sys.exit(2)

    if backup:
        print(f"✓ Automated backup created: {backup}")
    print(
        f"✓ Staged {len(staged)} candidate file(s) under content/{args.profile}/knowledge-staging/:"
    )
    for topic, path in staged.items():
        print(f"  • {topic} -> {path}")
    prod_flag = f" --product {args.product}" if args.product else ""
    print("\nNext step: review diffs and promote:")
    for topic in staged:
        print(
            f"  uv run python -m gtm_core.knowledge_staging diff --profile {args.profile}{prod_flag} --topic {topic}"
        )
        print(
            f"  uv run python -m gtm_core.knowledge_staging promote --profile {args.profile}{prod_flag} --topic {topic}"
        )
    if args.product:
        print("\nAfter promoting, generate the product hook matrix and verify:")
        print(
            f"  uv run python -m gtm_core.messaging matrix --profile {args.profile} --product {args.product}"
        )
        print(
            f"  uv run python -m gtm_core.messaging check --profile {args.profile} --product {args.product}"
        )
        print()
        for line in describe_product_readiness(
            args.profile,
            args.product,
            profiles_root=args.profiles_root,
            content_root=args.content_root,
        ):
            print(line)


def _cli_readiness(args: argparse.Namespace) -> None:
    try:
        lines = describe_product_readiness(
            args.profile,
            args.product,
            profiles_root=args.profiles_root,
            content_root=args.content_root,
        )
    except Exception as exc:
        print(f"Error checking product readiness: {exc}", file=sys.stderr)
        sys.exit(2)
    for line in lines:
        print(line)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="messaging_intake.py",
        description="Messaging Intake: parse, export, stage, or check readiness for MESSAGING-INTAKE.md",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    p_parse = subparsers.add_parser("parse", help="Parse and validate an intake markdown file")
    p_parse.add_argument("--file", required=True, type=Path, help="Path to markdown intake file")
    p_export = subparsers.add_parser(
        "export", help="Export live profile messaging facts to intake markdown"
    )
    p_export.add_argument("--profile", required=True, help="Active profile slug")
    p_export.add_argument(
        "--product", default=None, help="Product to export; required once the profile has a second"
    )
    p_export.add_argument(
        "--output", type=Path, help="Destination markdown path (defaults to stdout)"
    )
    p_stage = subparsers.add_parser(
        "stage", help="Stage intake changes and create automatic backup"
    )
    p_stage.add_argument("--profile", required=True, help="Active profile slug")
    p_stage.add_argument(
        "--product",
        default=None,
        help="Product this intake is for; stages only under products/<slug>/ and refuses company-wide path",
    )
    p_stage.add_argument("--file", required=True, type=Path, help="Path to markdown intake file")
    p_stage.add_argument(
        "--no-backup", action="store_true", help="Skip creating automated markdown backup"
    )
    p_stage.add_argument("--profiles-root", type=Path, default=None)
    p_stage.add_argument("--content-root", type=Path, default=None)
    p_ready = subparsers.add_parser(
        "readiness",
        help="Report in plain words which products/<slug>/ files are live, staged, or still missing",
    )
    p_ready.add_argument("--profile", required=True, help="Active profile slug")
    p_ready.add_argument("--product", required=True, help="Non-default product slug")
    p_ready.add_argument("--profiles-root", type=Path, default=None)
    p_ready.add_argument("--content-root", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.command == "parse":
        text = args.file.read_text(encoding="utf-8")
        doc = parse_intake_markdown(text)
        errors = validate_intake_document(doc)
        print(
            f"Parsed {len(doc.seats)} seat(s), {len(doc.claims)} claim(s), {len(doc.proofs)} proof point(s), {len(doc.angles)} angle(s)."
        )
        if errors:
            print(f"\nValidation failed with {len(errors)} error(s):", file=sys.stderr)
            for err in errors:
                print(f"  ✗ {err}", file=sys.stderr)
            sys.exit(2)
        print("✓ All intake records validated cleanly.")
    elif args.command == "export":
        try:
            md = export_profile_to_markdown(args.profile, product=args.product)
        except run_scope.ScopeError as exc:
            print(f"Error exporting: {exc}", file=sys.stderr)
            sys.exit(2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(md, encoding="utf-8")
            print(f"✓ Exported {args.profile} live messaging to {args.output}")
        else:
            print(md)
    elif args.command == "stage":
        _cli_stage(args)
    elif args.command == "readiness":
        _cli_readiness(args)
