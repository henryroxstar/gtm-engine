"""The five deterministic design-system consistency checks (DS-SCHEMA-01 .. DS-RENDER-04).

Split from brandkit.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from ..brandkit_css import render_tokens_css
from ..paths import PathConfig, _safe_segment
from .policy import (
    _check_product_kit_policy,
    _scan_text_for_denied_tokens,
    validate_design_system_policy,
)

__all__ = ["_check_cross_renderer_agreement", "check_brand_consistency"]


def _check_cross_renderer_agreement(
    profiles_root: Path,
    profile: str,
    company_kit: dict[str, Any],
    ds: dict[str, Any],
    expected_css: str,
    *,
    check_embedder: bool,
) -> list[str]:
    errors: list[str] = []
    pal = company_kit.get("palette", {})
    typo = company_kit.get("typography", {})
    want_canvas = str(pal.get("canvas") or "").strip().lower()
    want_surface = str(pal.get("surface") or "").strip().lower()
    want_primary = str(pal.get("primary") or "").strip().lower()
    want_accent = str(pal.get("accent") or want_primary).strip().lower()
    want_display = str(typo.get("display") or "").strip()

    if want_canvas and f"--surface-canvas: {want_canvas};" not in expected_css:
        errors.append(
            f"DS-RENDER-04: render_tokens_css --surface-canvas does not match {want_canvas}."
        )
    if want_surface and f"--surface-elevated: {want_surface};" not in expected_css:
        errors.append(
            f"DS-RENDER-04: render_tokens_css --surface-elevated does not match {want_surface}."
        )

    from gtm_core.diagrams.render import resolve_diagram_theme
    from gtm_core.screen_ui.palette import _load_palette

    diag_theme = resolve_diagram_theme(company_kit)
    if (
        str(ds.get("archetype") or "") == "mission-control"
        and want_canvas
        and diag_theme.get("paper", "").lower() != want_canvas
    ):
        errors.append(
            f"DS-RENDER-04: resolve_diagram_theme paper={diag_theme.get('paper')} "
            f"disagrees with Mission Control palette.canvas={want_canvas}."
        )
    if want_primary and diag_theme.get("primary", "").lower() != want_primary:
        errors.append(
            f"DS-RENDER-04: resolve_diagram_theme primary={diag_theme.get('primary')} "
            f"disagrees with palette.primary={want_primary}."
        )
    if want_accent and diag_theme.get("accent", "").lower() != want_accent:
        errors.append(
            f"DS-RENDER-04: resolve_diagram_theme accent={diag_theme.get('accent')} "
            f"disagrees with resolved accent={want_accent}."
        )

    su_pal = _load_palette(company_kit)
    for field_name, su_val, want_val in (
        ("canvas", su_pal.canvas, want_canvas),
        ("surface", su_pal.surface, want_surface),
        ("accent", su_pal.accent, want_accent),
    ):
        if want_val and su_val.lower() != want_val:
            errors.append(f"DS-RENDER-04: screen_ui.palette {field_name}={su_val} != {want_val}.")

    if check_embedder:
        from gtm_core.visuals.brand_embed import BrandEmbedder

        embedder = BrandEmbedder(profile, profiles_root=profiles_root)
        if want_canvas and embedder.get_color("canvas").lower() != want_canvas:
            errors.append(
                f"DS-RENDER-04: BrandEmbedder canvas={embedder.get_color('canvas')} "
                f"!= {want_canvas}."
            )
        if want_primary and embedder.get_color("primary").lower() != want_primary:
            errors.append(
                f"DS-RENDER-04: BrandEmbedder primary={embedder.get_color('primary')} "
                f"!= {want_primary}."
            )
        if want_display and embedder.get_font_family("display") != want_display:
            errors.append(
                f"DS-RENDER-04: BrandEmbedder display font={embedder.get_font_family('display')} "
                f"!= {want_display}."
            )
        if (
            ds.get("background_plates_in_ui") is False
            and embedder.resolve_bg_plate_uri() is not None
        ):
            errors.append(
                "DS-RENDER-04: BrandEmbedder.resolve_bg_plate_uri() returned a plate despite "
                "design_system.background_plates_in_ui = false."
            )
    return errors


def _collect_product_slugs(
    live_root: Path, staged_root: Path, ks_root: Path, staged: bool
) -> set[str]:
    product_slugs: set[str] = set()
    for root_cand in [live_root, staged_root, ks_root] if staged else [live_root]:
        prod_dir = root_cand / "products"
        if prod_dir.is_dir():
            for child in sorted(prod_dir.iterdir()):
                if (
                    child.is_dir()
                    and not child.name.startswith(".")
                    and (child / "BRAND.toml").is_file()
                ):
                    product_slugs.add(child.name)
    return product_slugs


def _check_denied_tokens(
    ds: dict,
    company_raw_text: str,
    profile: str,
    live_root: Path,
    staged_root: Path,
    ks_root: Path,
    staged: bool,
    product_slugs: set[str],
    resolve_rel,
    errors: list[str],
) -> None:
    denied_fonts_raw = ds.get("denied_fonts")
    denied_fonts = [
        str(f).strip()
        for f in (denied_fonts_raw if isinstance(denied_fonts_raw, list) else [])
        if str(f).strip()
    ]
    denied_hexes_raw = ds.get("denied_hexes")
    denied_hexes = [
        str(h).strip()
        for h in (denied_hexes_raw if isinstance(denied_hexes_raw, list) else [])
        if str(h).strip()
    ]
    if denied_fonts or denied_hexes:
        md_rels: set[str] = set()
        bdirs = [
            r / "knowledge" / "brand" for r in ([live_root, staged_root] if staged else [live_root])
        ]
        if staged:
            bdirs.append(ks_root / "brand")
        for bdir in bdirs:
            if bdir.is_dir():
                for md_file in sorted(bdir.glob("*.md")):
                    if md_file.is_file():
                        md_rels.add(f"knowledge/brand/{md_file.name}")
                for svg_file in sorted(bdir.rglob("*.svg")):
                    if svg_file.is_file() and "logos" not in svg_file.relative_to(bdir).parts:
                        rel_svg = svg_file.relative_to(bdir).as_posix()
                        md_rels.add(f"knowledge/brand/{rel_svg}")

        scan_rels = [
            *(f"products/{s}/BRAND.toml" for s in sorted(product_slugs)),
            "knowledge/brand-notes.md",
            *sorted(md_rels),
        ]
        errors.extend(
            _scan_text_for_denied_tokens(
                company_raw_text,
                f"profiles/{profile}/knowledge/BRAND.toml",
                denied_fonts,
                denied_hexes,
                skip_design_system_table=True,
            )
        )
        for rel_target in scan_rels:
            t_path = resolve_rel(rel_target)
            if t_path.is_file():
                errors.extend(
                    _scan_text_for_denied_tokens(
                        t_path.read_text(encoding="utf-8"),
                        f"profiles/{profile}/{rel_target}",
                        denied_fonts,
                        denied_hexes,
                    )
                )


def _check_background_plates(refs: dict, profile: str, resolve_rel, errors: list[str]) -> None:
    bg_plates = (
        refs.get("background_plates") if isinstance(refs.get("background_plates"), list) else []
    )
    if bg_plates:
        images_rel = str(
            refs.get("images") or f"profiles/{profile}/knowledge/brand/reference-images"
        )
        prefix = f"profiles/{profile}/"
        images_sub = images_rel[len(prefix) :] if images_rel.startswith(prefix) else images_rel
        for plate in bg_plates:
            plate_name = str(plate).strip()
            if not plate_name:
                continue
            plate_path = resolve_rel(f"{images_sub}/{plate_name}")
            if not plate_path.is_file():
                errors.append(
                    f"DS-DRIFT-03: [references].background_plates lists {plate_name!r}, "
                    f"which does not exist at profiles/{profile}/{images_sub}/{plate_name}."
                )


def check_brand_consistency(
    profiles_root: Path,
    profile: str,
    *,
    staged: bool = False,
    content_root: Path | None = None,
) -> tuple[bool, list[str]]:
    """Run all 5 deterministic design-system consistency checks (DS-SCHEMA-01 .. DS-RENDER-04).

    Read-only: inspects ``profiles/<profile>/`` (and overlays ``content/<profile>/knowledge-staging/``
    plus ``profiles/.staging/<profile>/`` when ``staged=True``). Returns ``(ok, errors)``.
    """
    _safe_segment(profile, "profile")
    live_root = profiles_root / profile
    staged_root = profiles_root / ".staging" / profile
    ks_root = (content_root or PathConfig.from_env().content_root) / profile / "knowledge-staging"

    def resolve_rel(rel: str) -> Path:
        if staged:
            ks_rel = rel[len("knowledge/") :] if rel.startswith("knowledge/") else rel
            if (ks_root / ks_rel).is_file():
                return ks_root / ks_rel
            if (staged_root / rel).is_file():
                return staged_root / rel
        return live_root / rel

    brand_toml_path = resolve_rel("knowledge/BRAND.toml")
    if not brand_toml_path.is_file():
        return False, [f"DS-SCHEMA-01: missing knowledge/BRAND.toml for profile {profile!r}."]

    try:
        company_raw_text = brand_toml_path.read_text(encoding="utf-8")
        company_kit = tomllib.loads(company_raw_text)
    except tomllib.TOMLDecodeError as exc:
        return False, [f"DS-SCHEMA-01: malformed knowledge/BRAND.toml for {profile!r}: {exc}"]

    _, errors = validate_design_system_policy(company_kit)
    design_system = company_kit.get("design_system")
    ds = design_system if isinstance(design_system, dict) else {}
    policy = str(ds.get("product_override_policy") or "")

    product_slugs = _collect_product_slugs(live_root, staged_root, ks_root, staged)

    for prod_slug in sorted(product_slugs):
        prod_path = resolve_rel(f"products/{prod_slug}/BRAND.toml")
        if not prod_path.is_file():
            continue
        try:
            prod_kit = tomllib.loads(prod_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            errors.append(f"DS-POLICY-01: malformed products/{prod_slug}/BRAND.toml: {exc}")
            continue
        errors.extend(_check_product_kit_policy(prod_slug, prod_kit, company_kit, policy))

    tokens_path = resolve_rel("knowledge/brand/tokens.css")
    expected_css = render_tokens_css(company_kit)
    if not tokens_path.is_file():
        errors.append(
            f"DS-TOKENS-02: profiles/{profile}/knowledge/brand/tokens.css is missing. "
            f"Compile it via `python -m gtm_core.brandkit --profile {profile} --compile-css`."
        )
    elif tokens_path.read_text(encoding="utf-8") != expected_css:
        errors.append(
            f"DS-TOKENS-02: profiles/{profile}/knowledge/brand/tokens.css drifted from "
            "render_tokens_css(BRAND.toml). Recompile tokens.css via brand_intake stage "
            f"or `python -m gtm_core.brandkit --profile {profile} --compile-css`."
        )

    _check_denied_tokens(
        ds,
        company_raw_text,
        profile,
        live_root,
        staged_root,
        ks_root,
        staged,
        product_slugs,
        resolve_rel,
        errors,
    )

    references = company_kit.get("references")
    refs = references if isinstance(references, dict) else {}
    _check_background_plates(refs, profile, resolve_rel, errors)

    has_live_brand = not staged and (live_root / "knowledge" / "BRAND.toml").is_file()
    errors.extend(
        _check_cross_renderer_agreement(
            profiles_root,
            profile,
            company_kit,
            ds,
            expected_css,
            check_embedder=has_live_brand,
        )
    )
    return len(errors) == 0, errors
