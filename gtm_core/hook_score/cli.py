"""Command-line surface for hook scoring.

Split from hook_score.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..paths import resolve_content_root, resolve_profiles_root
from .scoring import score
from .weights import record_override

__all__ = [
    "main",
]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.hook_score",
        description="Score a hook execution against retention, prior, and pattern signals.",
    )
    parser.add_argument("--profile", required=True)
    parser.add_argument("--hook", required=True)
    parser.add_argument("--format", required=True)
    parser.add_argument("--text", required=True, help="script/storyboard text or path to a file")
    parser.add_argument("--platform", default=None)
    parser.add_argument(
        "--retention-raw", type=int, default=None, help="pre-computed Part A score 0-14"
    )
    parser.add_argument("--content-root", default=None)
    parser.add_argument("--profiles-root", default=None)
    parser.add_argument(
        "--override-reason",
        default=None,
        help=(
            "audited cold-start override: when the band is 'uncertain' purely because "
            "this hook×format has no outcome-history prior (prior_has_data=False), record "
            "this reason and proceed. Refused if blank. Has no effect — and is refused — "
            "when the score has real prior data; it is not a way to silence a genuine "
            "low/uncertain score. The band itself is never changed."
        ),
    )
    args = parser.parse_args(argv)

    content_root = (
        Path(args.content_root).expanduser().resolve()
        if args.content_root
        else resolve_content_root()
    )
    profiles_root = (
        Path(args.profiles_root).expanduser().resolve()
        if args.profiles_root
        else resolve_profiles_root()
    )

    text = args.text
    path = Path(text).expanduser()
    if path.is_file():
        text = path.read_text(encoding="utf-8")

    retention_component = None
    if args.retention_raw is not None:
        retention_component = {"part_a_score": args.retention_raw, "weakest_dims": [], "fix": ""}

    result = score(
        args.hook,
        args.format,
        text,
        args.profile,
        profiles_root=profiles_root,
        content_root=content_root,
        retention_component=retention_component,
        platform=args.platform,
    )

    output: dict[str, Any] = {
        "hook_id": result.hook_id,
        "format": result.format,
        "score": result.score,
        "band": result.band,
        "components": result.components,
        "weakest_dim": result.weakest_dim,
        "fix": result.fix,
        "prior_has_data": result.prior_has_data,
    }

    if args.override_reason is not None:
        try:
            record_override(
                content_root,
                args.profile,
                result,
                args.override_reason,
                platform=args.platform,
            )
        except ValueError as exc:
            output["override"] = {"accepted": False, "error": str(exc)}
        else:
            output["override"] = {"accepted": True, "reason": args.override_reason.strip()}

    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0
