"""CLI argument parser, retired-flag notices and registry/ban loading.

Split from cli.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import sys

from gtm_core.finding_budget import WARN_BUDGET

from ..model import RULES_VERSION

__all__ = [
    "_RETIRED_FLAGS",
    "_notice_retired_flags",
    "_scoped",
    "_source_ctx",
    "_load_registry",
    "_add_ban_flags",
    "build_parser",
]


#: Flags whose rule retired on 2026-09-24. Accepted so a skill command string that still
#: carries one does not die at argparse mid-migration, and NEVER silently: a flag that is
#: quietly ignored is indistinguishable from a check that ran and passed, which is the exact
#: reachability failure `cta-unstaged-artifact` spent months in.
_RETIRED_FLAGS = {
    "artifact_file": "--artifact-file (cta-unstaged-artifact retired 2026-09-24)",
    "hook_matrix": "--hook-matrix (hook-cell-* / signal-cell-* retired 2026-09-24)",
}


def _notice_retired_flags(args: argparse.Namespace) -> None:
    for attr, label in _RETIRED_FLAGS.items():
        if getattr(args, attr, None):
            print(f"note: {label} — ignored, nothing reads it", file=sys.stderr)


def _scoped(profile: str | None, product: str | None) -> str | None:
    """The run's product, validated. A refusal stops the lint with one plain line: linting a
    second product's copy against the default product's registry is a wrong answer, not a
    degraded one."""
    if not profile:
        return None
    from gtm_core import run_scope

    try:
        return run_scope.require(profile, product).product
    except run_scope.ScopeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc


def _source_ctx(profile: str | None, product: str | None):
    """The run's source lists when both switches are open, else ``None`` (R2.5)."""
    if not profile:
        return None
    from gtm_core.signal_view import routing_context

    return routing_context(profile, _scoped(profile, product))


def _load_registry(profile: str | None, product: str | None = None):
    """The tenant's fact registry, or ``None`` with a loud reason.

    A malformed or absent registry turns the three derivation rules OFF rather than refusing
    to lint at all: this gate's job is the copy, and a tenant that has not yet written
    `claims.toml` still needs `word-count` and `em-dash`. The registry has its OWN gate —
    ``python -m gtm_core.messaging check`` — and the notice names it, so "off" is never
    mistaken for "clean".
    """
    if not profile:
        return None
    from gtm_core.messaging.registry import RegistryError, load

    product = _scoped(profile, product)
    try:
        return load(profile, product=product)
    except RegistryError as exc:
        first = str(exc).splitlines()[0] if str(exc) else "unreadable"
        print(
            f"note: derivation rules OFF for {profile!r} — registry did not load ({first}). "
            f"Run `uv run python -m gtm_core.messaging check --profile {profile}`.",
            file=sys.stderr,
        )
        return None


def _add_ban_flags(ap: argparse.ArgumentParser) -> None:
    """The four profile word-list flags, identical on both modes before the merge."""
    ap.add_argument("--ban-file", help="profile voice-bans.txt for extra banned words")
    ap.add_argument(
        "--case-study-file", help="profile file of case-study company names to flag (one per line)"
    )
    ap.add_argument("--stem-file", help="profile file of banned mail-merge stems (one per line)")
    ap.add_argument(
        "--artifact-file",
        help="RETIRED 2026-09-24 with `cta-unstaged-artifact`. Still accepted, and ignored "
        "with a printed notice, so the skills that pass it do not hard-fail at argparse "
        "before Task 3.7 rewrites them. Delete the flag when they stop passing it.",
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=f"Outreach linter (rules {RULES_VERSION})")
    ap.add_argument("--selftest", action="store_true", help="run both positive controls and exit")
    ap.add_argument(
        "--list-rules",
        nargs="?",
        const="-",
        metavar="PATH",
        help="every rule id this linter can raise, one per line, to PATH or stdout. The "
        "inventory `gtm_core.adjudication novel` reads; a PATH is accepted because a shell "
        "redirect is denied at runtime. See `model.ALL_RULE_IDS`.",
    )
    sub = ap.add_subparsers(dest="mode")

    p = sub.add_parser(
        "pack", help="lint an outreach pack (.md), a batch of them, or a tracker CSV"
    )
    p.add_argument("pack", nargs="?", help="path to the pack .md to lint")
    p.add_argument("--csv", help="tracker CSV to staleness-check (rules_version column)")
    _add_ban_flags(p)
    p.add_argument(
        "--shared-phrase-file",
        help="phrases exempt from body-template-share; the pitch is meant to be consistent",
    )
    p.add_argument(
        "--signoff", default="Alex", help="expected bare sign-off line (pass your real name)"
    )
    p.add_argument(
        "--ack",
        action="append",
        default=[],
        metavar="RULE",
        help="acknowledge a WARN class by rule name; repeatable. It stops counting.",
    )
    p.add_argument(
        "--budget",
        type=int,
        default=WARN_BUDGET,
        help=f"unacknowledged WARN classes tolerated before this blocks (default {WARN_BUDGET})",
    )
    p.add_argument(
        "--format",
        default="auto",
        choices=["auto", "tier-a-manual", "draft-outreach", "prospect-pack"],
        help="pack shape (auto-detected by default)",
    )
    p.add_argument(
        "--batch",
        nargs="+",
        metavar="PATH_OR_GLOB",
        help="packs to lint together (adds the cross-file template checks); globs or paths",
    )
    p.add_argument(
        "--profile",
        help="active profile; loads the fact registry (claims/proof/angles). Without it the "
        "derivation rules are OFF. Added 2026-09-24: `pack` had no such flag, so a 1:1 pack — "
        "the shape a human actually reviews and sends — reached none of the registry rules "
        "while the quality card recorded `claim-status` as authoritative on it.",
    )
    p.add_argument(
        "--product",
        default=None,
        help="product this run is for; required with --profile once the profile has a second "
        "product (its registry and premises are the product's own)",
    )

    r = sub.add_parser("render", help="lint a sequence spec against the CSV it will render over")
    r.add_argument("spec", nargs="?", help="sequence spec .md containing the touches")
    r.add_argument("--csv", help="prospect CSV to render against (e.g. ready-to-load.csv)")
    _add_ban_flags(r)
    r.add_argument(
        "--signoff",
        default=None,
        help="expected bare sign-off; defaults to the spec header's `Sign-off:` field. A "
        "placeholder default made every CTA rule inspect the signature line, not the offer.",
    )
    r.add_argument(
        "--hook-matrix",
        help="RETIRED 2026-09-24 with `hook-cell-*`, `signal-cell-mismatch` and "
        "`signal-column-*`. The cell a spec implements is now DERIVED from its declared "
        "`angle:` rather than declared beside it. Still accepted, and ignored with a printed "
        "notice, for the reason --artifact-file is.",
    )
    r.add_argument(
        "--fields", help="newline-delimited provider field labels (defaults to the standard set)"
    )
    r.add_argument("--show", type=int, default=3, help="examples to print per rule")
    r.add_argument(
        "--daily-cap",
        type=int,
        default=0,
        help="combined daily send limit; prints how long the list takes to work through",
    )
    r.add_argument(
        "--require-dated-opener",
        action="store_true",
        help="turn on `opener-undated` (WARN); off by default — see lint_opener_dated",
    )
    r.add_argument(
        "--json",
        dest="json_out",
        help="also write a structured QA record here, so it survives the run",
    )
    r.add_argument(
        "--sequence-id", help="sequence this spec+csv pair was staged as; recorded in --json output"
    )
    r.add_argument(
        "--profile",
        help="active profile; loads knowledge/premise-vocab.toml AND the fact registry "
        "(claims/proof/angles). Without it `premise-unsupported` and all three derivation "
        "rules are OFF — an opt-in check nobody opts into is an inert check, so pass it.",
    )
    r.add_argument(
        "--product",
        default=None,
        help="product this run is for; required with --profile once the profile has a second "
        "product (its registry and premises are the product's own)",
    )
    r.add_argument(
        "--craft-report",
        action="store_true",
        help="per-touch reading grade and person counts on the TEMPLATE, then exit 0 "
        "without linting. None of it is gated — see `_craft_report`.",
    )
    return ap
