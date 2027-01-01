"""The ``--accept`` branch of :func:`gtm_core.spoiler_check.main`.

Moved out of spoiler_check.py (PRD-101 PI-R4.1) so that module's ``main`` stays under the
complexity ceilings and the file under the 500-line cap. The accept logic is moved verbatim;
the helpers it calls are imported lazily from ``spoiler_check`` so a test that monkeypatches
``gtm_core.spoiler_check.record_accepted`` (or its siblings) is still honoured at call time.
"""

from __future__ import annotations

import json
import sys


def accept_spoiler(args, findings) -> int:
    from .spoiler_check import mirror_acceptance, record_accepted, term_slug

    if not all([args.profile, args.slug, args.term, args.by, args.at, args.reason]):
        print(
            "spoiler-check --accept needs --profile --slug --term --by --at --reason",
            file=sys.stderr,
        )
        return 2
    target = next((f for f in findings if f.slug == term_slug(args.term)), None)
    if target is None:
        # An acceptance is only meaningful against a finding — the analogue of
        # record_override's prior_has_data guard.
        print(
            f"spoiler-check: no finding for {args.term!r} on shot {args.shot_n}; there is "
            "nothing to accept. An acceptance recorded against an unchecked or clean shot is "
            "a decision about nothing.",
            file=sys.stderr,
        )
        return 2
    from .paths import resolve_content_root

    root = args.content_root or resolve_content_root()
    try:
        record_accepted(
            root, args.profile, target, args.reason, by=args.by, at=args.at, slug=args.slug
        )
        if args.storyboard is not None:
            mirror_acceptance(args.storyboard, target, args.reason, by=args.by, at=args.at)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"spoiler-check: {exc}", file=sys.stderr)
        return 2
    print(f"spoiler-check: recorded spoiler_accepted for {target.slug} on shot {args.shot_n}")
    if args.storyboard is None:
        print(
            "spoiler-check: NOTE — no --storyboard given, so this acceptance is audited but "
            "does NOT unblock `gtm_core.storyboard approve`, which reads the storyboard "
            "entry. Pass --storyboard, or approve with --allow-spoilers and its own reason.",
            file=sys.stderr,
        )
    return 0
