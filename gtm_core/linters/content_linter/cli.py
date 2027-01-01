"""Content linter — dispatch, selftest and the command line (spec §13).

Asset contract (dict):
  platform:   "linkedin" | "x" | "facebook" | "instagram"
  format:     "carousel" | "text" | "infographic" | "infographic-handwritten" | "thread" | "single" | "reel"
  hook:       str   (LinkedIn first line / cover hook)
  body:       str   (LinkedIn post body / caption text / infographic narrative)
  key_points: [str] (infographic only — data points or insights)
  tone:       str   (infographic only — style note)
  tweets:     [str] (X thread/single)
  slides:     [str] (carousel slides)
  caption:    str   (Instagram caption)
  duration_s: number (Instagram reel)
  hashtags:   [str] (optional; else parsed from body/caption)

ERROR = blocks review (CLI exits 1). WARN = advisory.
"""

from __future__ import annotations

import argparse
import json
import sys

from .common import Violation
from .platforms import (
    _asset_text,
    lint_facebook,
    lint_instagram,
    lint_linkedin,
    lint_x,
)
from .prose import lint_prose_quality
from .safe_share import lint_safe_to_share

_DISPATCH = {
    "linkedin": lint_linkedin,
    "x": lint_x,
    "facebook": lint_facebook,
    "instagram": lint_instagram,
}


def lint(asset: dict, extra_bans: tuple[str, ...] = ()) -> list[Violation]:
    platform = asset.get("platform")
    # A non-str platform never matches the str-keyed dispatch table; "" keeps that result typed.
    fn = _DISPATCH.get(platform if isinstance(platform, str) else "")
    if fn is None:
        return [Violation("error", "platform", f"unknown platform {asset.get('platform')!r}")]
    violations = fn(asset)
    violations.extend(lint_prose_quality(_asset_text(asset), extra_bans))
    return violations


def passes(asset: dict) -> bool:
    """True if the asset has no ERROR-severity violations (it may still have warnings)."""
    return not any(x.severity == "error" for x in lint(asset))


def _load_bans(path: str | None) -> tuple[str, ...]:
    """Read a newline-delimited ban list (voice-bans.txt); skip blanks and #-comments."""
    if not path:
        return ()
    out: list[str] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                out.append(s)
    return tuple(out)


def _selftest() -> int:
    cases = [
        # (asset, expect_pass)
        (
            {
                "platform": "linkedin",
                "format": "carousel",
                "hook": "x" * 120,
                "body": "y" * 1500,
                "slides": ["s"] * 10,
                "hashtags": ["#ai", "#trust"],
            },
            True,
        ),
        (
            {
                "platform": "linkedin",
                "format": "carousel",
                "hook": "x" * 200,  # hook too long
                "body": "y" * 1500,
                "slides": ["s"] * 10,
            },
            False,
        ),
        (
            {
                "platform": "linkedin",
                "format": "text",
                "hook": "ok",
                "body": "see https://example.com",
            },
            False,
        ),  # body url
        (
            {
                "platform": "linkedin",
                "format": "carousel",
                "hook": "ok",
                "body": "y" * 1500,
                "slides": ["s"] * 5,
            },
            False,
        ),  # too few slides
        (
            {
                "platform": "linkedin",
                "format": "text",
                "hook": "ok",
                "body": "y" * 1500,
                "hashtags": ["#a", "#b", "#c"],
            },
            False,
        ),  # too many hashtags
        (
            {"platform": "x", "format": "thread", "tweets": ["hook stands alone", "more", "cta"]},
            True,
        ),
        (
            {"platform": "x", "format": "thread", "tweets": ["see https://x.com now", "b"]},
            False,
        ),  # link in 1/
        ({"platform": "instagram", "format": "reel", "caption": "c", "duration_s": 45}, True),
        (
            {"platform": "instagram", "format": "reel", "caption": "c", "duration_s": 120},
            False,
        ),  # too long
        (
            {"platform": "instagram", "format": "carousel", "caption": "", "slides": ["s"] * 8},
            False,
        ),  # no caption
        (
            {
                "platform": "facebook",
                "format": "text",
                "body": "shipped the thing. it earns a share.",
            },
            True,
        ),
        (
            {"platform": "facebook", "format": "text", "body": "read more https://x.com"},
            False,
        ),  # body url → link in first comment
        ({"platform": "facebook", "format": "text", "body": ""}, False),  # no body
        (
            # prose-quality is advisory: em dash + AI-tell word warn but never flip pass/fail
            {
                "platform": "linkedin",
                "format": "text",
                "hook": "ok",
                "body": "y" * 1490 + " we leverage this — now.",
            },
            True,
        ),
    ]
    failures = 0
    for i, (asset, expect) in enumerate(cases):
        got = passes(asset)
        if got != expect:
            failures += 1
            print(
                f"  ✗ case {i}: expected pass={expect}, got {got}; violations={[str(x) for x in lint(asset)]}"
            )
    if failures:
        print(f"SELFTEST FAILED: {failures}/{len(cases)} cases")
        return 1
    print(f"✓ content linter selftest: {len(cases)}/{len(cases)} cases pass")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Content linter (spec §13)")
    ap.add_argument("asset", nargs="?", help="path to a JSON asset file to lint")
    ap.add_argument("--selftest", action="store_true", help="run built-in cases")
    ap.add_argument(
        "--safe-to-share",
        metavar="TEXT",
        help="check free text for tenant names and credential patterns",
    )
    ap.add_argument(
        "--safe-to-share-file",
        metavar="PATH",
        help=(
            "check a plain-text/markdown FILE (e.g. an article or podcast script) for tenant "
            "names and credential patterns — the file form of --safe-to-share, so skills can run "
            "the linter via an approved command instead of inline `python -c`"
        ),
    )
    ap.add_argument(
        "--allow-tenant",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "downgrade this tenant name from ERROR to WARNING in the safe-to-share checks. "
            "Only for the ACTIVE profile's own brand appearing by design (founder-byline "
            "posts); never use it for another tenant's name. Repeatable."
        ),
    )
    ap.add_argument(
        "--ban-file",
        metavar="PATH",
        help=(
            "newline-delimited profile ban list (knowledge/voice-bans.txt) added to the advisory "
            "prose-quality checks; resolve it with `python -m gtm_core.resolve_knowledge voice-bans.txt`"
        ),
    )
    ap.add_argument(
        "--prose-file",
        metavar="PATH",
        help=(
            "run only the advisory prose-quality (human-voice) checks on a plain-text/markdown FILE "
            "(article, podcast script). Warnings only — never fails the build."
        ),
    )
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    safe_text: str | None = args.safe_to_share
    if args.safe_to_share_file:
        with open(args.safe_to_share_file, encoding="utf-8") as f:
            safe_text = f.read()
    if safe_text is not None:
        violations = lint_safe_to_share(safe_text, allow_tenants=tuple(args.allow_tenant))
        for x in violations:
            print(str(x))
        errors = [x for x in violations if x.severity == "error"]
        if errors:
            print(f"FAIL: {len(errors)} error(s)")
            return 1
        print("PASS")
        return 0
    bans = _load_bans(args.ban_file)
    if args.prose_file:
        with open(args.prose_file, encoding="utf-8") as f:
            prose_text = f.read()
        violations = lint_prose_quality(prose_text, bans)
        for x in violations:
            print(str(x))
        # Prose-quality is advisory — warnings only, never a build failure.
        print("PASS" + (f" ({len(violations)} prose warning(s))" if violations else ""))
        return 0
    if not args.asset:
        ap.error(
            "provide an asset JSON file, --selftest, --safe-to-share TEXT, "
            "--safe-to-share-file PATH, or --prose-file PATH"
        )
    with open(args.asset) as f:
        asset = json.load(f)
    violations = lint(asset, bans)
    for x in violations:
        print(str(x))
    errors = [x for x in violations if x.severity == "error"]
    if errors:
        print(f"FAIL: {len(errors)} error(s)")
        return 1
    print("PASS" + (f" ({len(violations)} warning(s))" if violations else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
