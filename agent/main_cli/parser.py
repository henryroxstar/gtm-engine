"""The operator CLI argument parser.

Split from agent/__main__.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
from pathlib import Path

__all__ = [
    "_build_parser",
]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent",
        description="Headless Content OS brain (Claude Code via the Agent SDK).",
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        help="The prompt / skill invocation to run (omit when using --list-profiles or --pipeline).",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Company profile to bind for this run (default: ACTIVE_PROFILE env / 'template').",
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="List available profiles and exit.",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="Run the full radar→plan pipeline (cron mode). Reads pipeline_cron_day from settings.json.",
    )
    parser.add_argument(
        "--source",
        choices=["news", "journey"],
        default="news",
        help="Content source for --pipeline mode: 'news' (default) or 'journey' (reads build history).",
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help=(
            "When used with --pipeline --source journey: ignore the watermark and scan "
            "from the first commit. Sets since_sha=None in builder-radar."
        ),
    )
    parser.add_argument(
        "--rerun",
        action="store_true",
        help=(
            "With --pipeline: start a deliberate SECOND run today (run id gets -2, -3, …). Without it, "
            "re-running the same day resumes today's run — or says it already ran / is awaiting its gate."
        ),
    )
    parser.add_argument(
        "--pack",
        default=None,
        help="Run a pack graph (e.g. 'prospecting') instead of the built-in DEFAULT_GRAPH.",
    )
    parser.add_argument(
        "--variant",
        default=None,
        help="Which variant of --pack to run (e.g. 'prospect-outreach'). Required with --pack.",
    )
    parser.add_argument(
        "--product",
        default=None,
        metavar="SLUG",
        help=(
            "The product a --pack run is for (a slug from PROFILE.md). Required when the pack is "
            "per-product and the company has more than one product to choose between; ignored by a "
            "pack that is not per-product. Never defaulted."
        ),
    )
    parser.add_argument(
        "--from-node",
        default=None,
        metavar="NODE_ID",
        help="Re-enter an existing run at NODE_ID (marks downstream re-runnable; requires --run-id).",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Reuse an existing run id (required by --from-node; otherwise auto-generated).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Override the repo root (defaults to the parent of the agent/ package).",
    )
    parser.add_argument(
        "--gate-decision",
        choices=["approve", "reject"],
        default=None,
        help="Resolve a paused --pack run's gate (requires --pack/--variant/--run-id and GTM_PERSON_TOKEN).",
    )
    parser.add_argument(
        "--edited-content-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="With --gate-decision approve: replace the drafted content with this file's bytes.",
    )
    return parser
