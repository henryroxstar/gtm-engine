"""Plain-English product onboarding readiness over the six products/<slug>/ files.

PRD-101 PI-R4.1 Batch 6.6: split from the messaging_intake.py monolith; bodies verbatim.
"""

from __future__ import annotations

from pathlib import Path

from .. import run_scope
from ..paths import _safe_segment, resolve_content_root, resolve_profiles_root
from .model import STAGING_DIRNAME
from .staging import _resolve_stage_product

__all__ = [
    "PRODUCT_ONBOARD_FILES",
    "describe_product_readiness",
]


PRODUCT_ONBOARD_FILES: tuple[tuple[str, str, str], ...] = (
    (
        "claims.toml",
        "what your product can do, and what you must never say about it",
        "stage via MESSAGING-INTAKE.md or knowledge_staging --product <slug> --topic claims.toml",
    ),
    (
        "proof.toml",
        "the numbers and customer results that back up what you say",
        "stage via MESSAGING-INTAKE.md or knowledge_staging --product <slug> --topic proof.toml",
    ),
    (
        "premise-vocab.toml",
        "what you would see at a company that needs this product",
        "stage via knowledge_staging --product <slug> --topic premise-vocab.toml",
    ),
    (
        "angles.toml",
        "what to lead with for each kind of buyer, what proves it, and what to offer first",
        "stage via MESSAGING-INTAKE.md or knowledge_staging --product <slug> --topic angles.toml",
    ),
    (
        "web-sweep.toml",
        "the words to search for to find companies that need this product",
        "stage via knowledge_staging --product <slug> --topic web-sweep.toml",
    ),
    (
        "hook-matrix.md",
        "opening lines for each kind of buyer, made from your reasons to get in touch",
        "generate after promoting angles.toml via: uv run python -m gtm_core.messaging matrix --profile <profile> --product <slug>",
    ),
)


def describe_product_readiness(
    profile: str,
    product: str,
    *,
    profiles_root: Path | None = None,
    content_root: Path | None = None,
) -> list[str]:
    """Return plain-English lines stating which of the 6 products/<slug>/ files are live, staged, or missing."""
    p_root = profiles_root or resolve_profiles_root()
    c_root = content_root or resolve_content_root()
    profile_safe = _safe_segment(profile, "profile")
    prod_slug = _resolve_stage_product(profile_safe, product, p_root)
    if not prod_slug:
        raise ValueError("product slug is required for describe_product_readiness")
    stage_dir = c_root / profile_safe / STAGING_DIRNAME / "products" / prod_slug
    prod_dir = p_root / profile_safe / "products" / prod_slug

    live_files: list[str] = []
    staged_only: list[str] = []
    missing_files: list[tuple[str, str, str]] = []
    for fname, desc, how in PRODUCT_ONBOARD_FILES:
        has_live = run_scope._has_content(prod_dir / fname)
        has_staged = (stage_dir / fname).is_file()
        if has_live:
            live_files.append(fname)
        elif has_staged:
            staged_only.append(fname)
            missing_files.append(
                (fname, desc, f"staged in knowledge-staging — approve and promote {fname}")
            )
        else:
            missing_files.append((fname, desc, how))

    lines = [f"Product readiness for {profile_safe} / {prod_slug} (products/{prod_slug}/):"]
    if live_files:
        lines.append(f"  Ready in live corpus ({len(live_files)}/6): {', '.join(live_files)}")
    if staged_only:
        lines.append(f"  Staged awaiting approval ({len(staged_only)}): {', '.join(staged_only)}")
    if missing_files:
        lines.append(f"  Still missing from live products/{prod_slug}/ ({len(missing_files)}):")
        for fname, desc, how in missing_files:
            how_fmt = how.replace("<profile>", profile_safe).replace("<slug>", prod_slug)
            lines.append(f"    - {fname}: {desc} ({how_fmt})")
    else:
        lines.append(
            f"  All 6 product files are live in products/{prod_slug}/. "
            f"Verify with: uv run python -m gtm_core.messaging check --profile {profile_safe} --product {prod_slug}"
        )
    return lines
