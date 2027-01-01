"""``python -m gtm_core.brandkit`` command surface — read, compile-css, check, identity write.

Split from brandkit.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

from ..brandkit_css import render_tokens_css
from ..paths import PathConfig
from .consistency import check_brand_consistency
from .identity import (
    _LIST_VALUED_KEYS,
    _WRITABLE_IDENTITY_KEYS,
    identity_write_target,
    set_identity_value,
)
from .kit import load_brand_kit, lookup

__all__ = ["_run_set", "_run_check", "main"]


def _run_set(args: argparse.Namespace, profiles_root: Path) -> int:
    """WRITE-mode dispatch for ``--set``. Exit codes match the read path's convention:
    2 = malformed input (unsafe segment, bad key/value, verify failure); 3 = target file
    absent and ``--create`` wasn't passed."""
    if args.value is None:
        print("[brandkit] --set requires --value", file=sys.stderr)
        return 2

    subkey = args.set_key.removeprefix("identity.")
    if subkey in _LIST_VALUED_KEYS:
        try:
            value: str | list[str] = json.loads(args.value)
        except json.JSONDecodeError as exc:
            print(
                f"[brandkit] --value for {args.set_key} must be a JSON array: {exc}",
                file=sys.stderr,
            )
            return 2
    else:
        value = args.value

    try:
        target = identity_write_target(profiles_root, args.profile, args.product)
    except ValueError as exc:
        print(f"[brandkit] {exc}", file=sys.stderr)
        return 2

    try:
        set_identity_value(target, args.set_key, value, note=args.note, create=args.create)
    except FileNotFoundError as exc:
        print(f"[brandkit] {exc}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"[brandkit] {exc}", file=sys.stderr)
        return 2

    print(f"wrote {args.set_key} to {target}")
    return 0


def _run_check(profiles_root: Path, profile: str, *, staged: bool) -> int:
    try:
        ok, check_errors = check_brand_consistency(profiles_root, profile, staged=staged)
    except ValueError as exc:
        print(f"[brandkit] {exc}", file=sys.stderr)
        return 2
    if not ok:
        for err in check_errors:
            print(f"[brandkit] {err}", file=sys.stderr)
        return 1
    print(f"[brandkit] check passed for profile {profile!r}")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "check":
        raw_argv = ["--check", *raw_argv[1:]]

    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.brandkit",
        description="Resolve a profile's brand kit, merging the product kit over the company kit.",
    )
    parser.add_argument("--profile", required=True, help="active profile slug")
    parser.add_argument(
        "--product", default=None, help="active product slug; omit for company-level only"
    )
    parser.add_argument("--key", default=None, help="dotted key to print raw, e.g. palette.primary")
    parser.add_argument("--compile-css", action="store_true", help="compile :root CSS from kit")
    parser.add_argument(
        "--check",
        action="store_true",
        help="run design-system consistency checks (DS-SCHEMA-01 .. DS-RENDER-04)",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="overlay staged files under profiles/.staging/<profile>/ during --check",
    )
    parser.add_argument("--profiles-root", default=None, help="override profiles root")
    parser.add_argument(
        "--set",
        dest="set_key",
        default=None,
        metavar="identity.<key>",
        # Derived, never restated: the hand-written list here named six keys while the frozenset
        # held nine, so `--help` advertised a surface that had grown past it twice over.
        help="WRITE mode: identity subkey to set — one of "
        + ", ".join(sorted(_WRITABLE_IDENTITY_KEYS))
        + ". Requires --value.",
    )
    parser.add_argument(
        "--value",
        default=None,
        help="value for --set — a plain string, or (for reference_element_ids only) a JSON "
        'array of strings, e.g. \'["el_1","el_2"]\'',
    )
    parser.add_argument("--note", default=None, help="dated audit comment recorded with the write")
    parser.add_argument(
        "--create", action="store_true", help="create the kit file if it does not exist yet"
    )
    args = parser.parse_args(raw_argv)

    profiles_root = (
        Path(args.profiles_root).expanduser().resolve()
        if args.profiles_root
        else PathConfig.from_env().profiles_root
    )

    if args.check:
        return _run_check(profiles_root, args.profile, staged=args.staged)

    if args.set_key is not None:
        return _run_set(args, profiles_root)

    try:
        kit = load_brand_kit(profiles_root, args.profile, args.product)
    except (ValueError, tomllib.TOMLDecodeError) as exc:
        prefix = "malformed BRAND.toml: " if isinstance(exc, tomllib.TOMLDecodeError) else ""
        print(f"[brandkit] {prefix}{exc}", file=sys.stderr)
        return 2

    if not kit:
        print(f"[brandkit] no BRAND.toml for profile {args.profile!r}", file=sys.stderr)
        return 3

    if args.compile_css:
        sys.stdout.write(render_tokens_css(kit))
        return 0

    if args.key is None:
        print(json.dumps(kit, indent=2, ensure_ascii=False))
        return 0

    try:
        value = lookup(kit, args.key)
    except KeyError:
        print(f"[brandkit] key not in kit: {args.key}", file=sys.stderr)
        return 3

    # Scalars print raw so a skill can interpolate directly; tables/lists print as JSON.
    print(json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else value)
    return 0
