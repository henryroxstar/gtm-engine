"""main — the gtm-agent operator CLI entrypoint.

Split from agent/__main__.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import asyncio
import os
import sys

from gtm_core import observability
from gtm_core.freeze_marker import WeeklyFrozen, guard_weekly

from .. import profiles
from ..config import Config
from .pack import _pack_gate_decision, _run_pack
from .parser import _build_parser
from .pipeline import _run_pipeline
from .runner import _run_once

__all__ = [
    "_list_profiles",
    "main",
]


def _list_profiles(cfg: Config) -> int:
    names = profiles.list_profiles(cfg.profiles_root)
    if not names:
        print("(no profiles found under profiles/)", file=sys.stderr)
        return 1
    for name in names:
        print(f"{name}{' (default)' if name == cfg.default_profile else ''}")
    return 0


def _refusal(cfg: Config, profile: str, args) -> str | None:
    """The line to print when this invocation must not run, else ``None``.

    Two reasons: the profile name is not a bare, existing profile, or (PRD-104) the profile's weekly
    pipeline moved to the backend. The journey pipeline is the ONE carve-out from the second, and it is
    this literal condition, not a property of the marker: ``--pipeline --source journey`` with no pack
    or gate verb. Every other mode (the weekly ``--pipeline``, ``--pack``, ``--gate-decision`` and a
    prompt) is refused while the marker stands, before anything is written."""
    try:
        profiles.profile_dir(cfg.profiles_root, profile)
    except ValueError as exc:
        return f"[agent] {exc}"
    journey = args.pipeline and args.source == "journey"
    if journey and not (args.pack or args.variant or args.gate_decision):
        return None
    try:
        guard_weekly(cfg.content_root, profile)
    except WeeklyFrozen as exc:
        return f"[agent] refused: {exc}"
    return None


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint. Returns a process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if os.environ.get("GTM_WORKSPACE_ID") or os.environ.get("WORKSPACE_ID"):
        print(
            "[agent] refused in tenant workspace (GTM_WORKSPACE_ID is set; TI-R12)", file=sys.stderr
        )
        return 1

    cfg = Config.from_env(repo_root=args.repo_root)
    if args.list_profiles:
        return _list_profiles(cfg)

    observability.configure_logging()
    observability.init_sentry(service="agent")

    try:
        profile = args.profile or cfg.default_profile
        refusal = _refusal(cfg, profile, args)
        if refusal is not None:
            print(refusal, file=sys.stderr)
            return 1

        if args.gate_decision:
            if not (args.pack and args.variant and args.run_id):
                parser.error("--gate-decision requires --pack, --variant, and --run-id")
            from ..protected_state import verify_person_gate_token

            if not verify_person_gate_token():
                print(
                    "[pack-gate] refused: --gate-decision needs a person token. "
                    "Run the same command as: doppler run -- uv run python -m gtm_core.person_token run -- <this command>",
                    file=sys.stderr,
                )
                return 1
            edited_content = (
                args.edited_content_file.read_text(encoding="utf-8")
                if args.edited_content_file is not None
                else None
            )
            return asyncio.run(
                _pack_gate_decision(
                    cfg,
                    profile,
                    args.pack,
                    args.variant,
                    args.run_id,
                    args.gate_decision,
                    edited_content=edited_content,
                    product=args.product,
                )
            )

        if args.pack or args.variant:
            if not (args.pack and args.variant):
                parser.error("--pack and --variant must be given together")
            if args.from_node and not args.run_id:
                parser.error("--from-node re-enters an existing run, so it requires --run-id")
            return asyncio.run(
                _run_pack(
                    cfg,
                    profile,
                    args.pack,
                    args.variant,
                    from_node=args.from_node,
                    run_id=args.run_id,
                    product=args.product,
                )
            )

        if args.product:
            parser.error("--product only applies to a pack run (--pack/--variant)")

        if args.edited_content_file:
            parser.error("--edited-content-file only applies to --gate-decision approve")

        if args.from_node:
            parser.error("--from-node only applies to a pack run (--pack/--variant)")

        if args.pipeline:
            return asyncio.run(
                _run_pipeline(
                    cfg, profile, source=args.source, backfill=args.backfill, rerun=args.rerun
                )
            )

        if not args.prompt:
            parser.error("a prompt is required (or pass --list-profiles / --pipeline)")

        return asyncio.run(_run_once(cfg, profile, args.prompt))
    finally:
        observability.flush_sentry(timeout=2.0)
