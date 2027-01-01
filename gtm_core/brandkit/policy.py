"""Design-system policy — schema validation, denied-token scanning, product-kit policy.

Split from brandkit.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from .kit import merge_kits

__all__ = [
    "_VALID_ARCHETYPES",
    "_VALID_OVERRIDE_POLICIES",
    "_VALID_PANEL_STYLES",
    "_VALID_VFX_TIERS",
    "_SUITE_ONLY_ALLOWED_ASSETS",
    "validate_design_system_policy",
    "design_system_denied",
    "scan_denied",
    "_scan_text_for_denied_tokens",
    "_check_product_kit_policy",
]


_VALID_ARCHETYPES: frozenset[str] = frozenset(
    {"mission-control", "sumi-e-editorial", "editorial-light", "custom"}
)

_VALID_OVERRIDE_POLICIES: frozenset[str] = frozenset(
    {"suite_gradient_and_logo_only", "full_subbrand", "none"}
)

_VALID_PANEL_STYLES: frozenset[str] = frozenset(
    {"glass-hairline", "elevated-card", "flat-editorial"}
)

#: How loud a `production.vfx` effect the brand allows (PRD-077 R8); omitted means "editorial".
_VALID_VFX_TIERS: frozenset[str] = frozenset({"subtle", "editorial", "full"})

_SUITE_ONLY_ALLOWED_ASSETS: frozenset[str] = frozenset(
    {
        "logo_horizontal_dark",
        "logo_horizontal_blue",
        "logo_horizontal_light",
        "product_logo_dark",
    }
)


def validate_design_system_policy(kit: dict[str, Any]) -> tuple[bool, list[str]]:
    """Fail-closed validator for ``[design_system]`` in a company ``BRAND.toml``.

    Returns ``(is_valid, errors)``. Absence of ``[design_system]`` or any required key is
    refused with ``DS-SCHEMA-01``.
    """
    if not isinstance(kit, dict) or not kit:
        return False, ["DS-SCHEMA-01: BRAND.toml kit is empty or missing [design_system] table."]

    ds = kit.get("design_system")
    if not isinstance(ds, dict) or not ds:
        return False, [
            "DS-SCHEMA-01: [design_system] table is missing or empty in BRAND.toml. "
            "Add [design_system] with archetype, product_override_policy, panel_style, "
            "background_plates_in_ui, require_2d_telemetry, forbid_gradient_fill_buttons, "
            "denied_fonts, and denied_hexes."
        ]

    errors: list[str] = []
    archetype = ds.get("archetype")
    if not isinstance(archetype, str) or archetype not in _VALID_ARCHETYPES:
        errors.append(
            f"DS-SCHEMA-01: design_system.archetype={archetype!r} must be one of "
            f"{sorted(_VALID_ARCHETYPES)}."
        )

    policy = ds.get("product_override_policy")
    if not isinstance(policy, str) or policy not in _VALID_OVERRIDE_POLICIES:
        errors.append(
            f"DS-SCHEMA-01: design_system.product_override_policy={policy!r} must be one of "
            f"{sorted(_VALID_OVERRIDE_POLICIES)}."
        )

    panel_style = ds.get("panel_style")
    if not isinstance(panel_style, str) or panel_style not in _VALID_PANEL_STYLES:
        errors.append(
            f"DS-SCHEMA-01: design_system.panel_style={panel_style!r} must be one of "
            f"{sorted(_VALID_PANEL_STYLES)}."
        )

    for bool_key in (
        "background_plates_in_ui",
        "require_2d_telemetry",
        "forbid_gradient_fill_buttons",
    ):
        val = ds.get(bool_key)
        if not isinstance(val, bool):
            errors.append(
                f"DS-SCHEMA-01: design_system.{bool_key}={val!r} must be a boolean (true/false)."
            )

    # Optional policy booleans (design-system PRD R1.2): absent is valid; present must be a bool.
    for opt_bool_key in ("accent_as_fill", "allow_3d_canvas_in_video"):
        if opt_bool_key in ds and not isinstance(ds[opt_bool_key], bool):
            errors.append(
                f"DS-SCHEMA-01: design_system.{opt_bool_key}={ds[opt_bool_key]!r} "
                "must be a boolean (true/false)."
            )

    # Optional VFX ceiling (PRD-077 R8): absent means "editorial"; present must be a known tier.
    if "vfx_tier" in ds and not (
        isinstance(ds["vfx_tier"], str) and ds["vfx_tier"] in _VALID_VFX_TIERS
    ):
        errors.append(
            f"DS-SCHEMA-01: design_system.vfx_tier={ds['vfx_tier']!r} must be one of "
            f"{sorted(_VALID_VFX_TIERS)}."
        )

    for list_key in ("denied_fonts", "denied_hexes"):
        val = ds.get(list_key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            errors.append(f"DS-SCHEMA-01: design_system.{list_key} must be a list of strings.")

    return len(errors) == 0, errors


def design_system_denied(kit: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(denied_fonts, denied_hexes)`` from ``kit['design_system']``; hexes upper-cased.

    Blank entries are dropped; an absent table or a non-list value yields empty tuples.
    """
    ds = kit.get("design_system") if isinstance(kit, dict) else None
    if not isinstance(ds, dict):
        return (), ()
    fonts_raw = ds.get("denied_fonts")
    hexes_raw = ds.get("denied_hexes")
    fonts = tuple(
        str(f).strip() for f in (fonts_raw if isinstance(fonts_raw, list) else []) if str(f).strip()
    )
    hexes = tuple(
        str(h).strip().upper()
        for h in (hexes_raw if isinstance(hexes_raw, list) else [])
        if str(h).strip()
    )
    return fonts, hexes


def scan_denied(text: str, fonts: Iterable[str], hexes: Iterable[str]) -> list[tuple[str, str]]:
    """Return ``(kind, token)`` hits (kind ``"font"`` | ``"hex"``) for denied tokens in ``text``.

    Fonts match as whole words, case-insensitively. A denied hex matches case-insensitively when
    it is followed by a non-hex character or end of text, OR by exactly two hex digits and then a
    non-hex character: ``#RRGGBBAA`` is the denied colour with an alpha channel, and the visible
    colour is still the denied one, so it is a hit. A longer hex run (``#1D58FC0``,
    ``#1D58FCFF0``) is not a colour token at all and is not a hit. Each denied token is reported
    at most once per call, in the order given.
    """
    hits: list[tuple[str, str]] = []
    for font in fonts:
        if font and re.search(rf"\b{re.escape(font)}\b", text, re.IGNORECASE):
            hits.append(("font", font))
    for hex_val in hexes:
        if hex_val and re.search(
            rf"{re.escape(hex_val)}(?:[0-9A-Fa-f]{{2}})?(?![0-9A-Fa-f])", text, re.IGNORECASE
        ):
            hits.append(("hex", hex_val))
    return hits


def _scan_text_for_denied_tokens(
    text: str,
    rel_label: str,
    denied_fonts: list[str],
    denied_hexes: list[str],
    *,
    skip_design_system_table: bool = False,
) -> list[str]:
    errors: list[str] = []
    in_ds_table = False
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if skip_design_system_table and stripped.startswith("[") and stripped.endswith("]"):
            table_name = stripped[1:-1].strip()
            in_ds_table = table_name == "design_system" or table_name.startswith("design_system.")
        if skip_design_system_table and in_ds_table:
            continue

        for kind, token in scan_denied(raw_line, denied_fonts, denied_hexes):
            if kind == "font":
                errors.append(
                    f"DS-DRIFT-03: {rel_label}:{line_no} contains denied font {token!r}. "
                    "Remove retired font name and use the active [typography] families."
                )
            else:
                errors.append(
                    f"DS-DRIFT-03: {rel_label}:{line_no} contains denied hex {token!r}. "
                    "Remove retired hex and use the active [palette] tokens in BRAND.toml."
                )
    return errors


def _check_product_kit_policy(
    prod_slug: str,
    prod_kit: dict[str, Any],
    company_kit: dict[str, Any],
    policy: str,
) -> list[str]:
    errors: list[str] = []
    if policy == "none":
        errors.append(
            f"DS-POLICY-01: products/{prod_slug}/BRAND.toml is forbidden when "
            "design_system.product_override_policy = 'none'. Delete the product BRAND.toml "
            "or update product_override_policy."
        )
    elif policy == "suite_gradient_and_logo_only":
        allowed_sections = {"meta", "palette", "assets"}
        for sec, sec_val in prod_kit.items():
            if sec not in allowed_sections:
                errors.append(
                    f"DS-POLICY-01: products/{prod_slug}/BRAND.toml overrides [{sec}], "
                    "which violates design_system.product_override_policy = "
                    f"'suite_gradient_and_logo_only'. Remove [{sec}] from "
                    f"products/{prod_slug}/BRAND.toml."
                )
            elif sec == "palette" and isinstance(sec_val, dict):
                for pk in sec_val:
                    if pk != "gradient":
                        errors.append(
                            f"DS-POLICY-01: products/{prod_slug}/BRAND.toml overrides "
                            f"palette.{pk}, which violates design_system.product_override_policy "
                            f"= 'suite_gradient_and_logo_only'. Remove `{pk}` from "
                            f"products/{prod_slug}/BRAND.toml "
                            "(or change product_override_policy to 'full_subbrand')."
                        )
            elif sec == "assets" and isinstance(sec_val, dict):
                for ak in sec_val:
                    if ak not in _SUITE_ONLY_ALLOWED_ASSETS:
                        errors.append(
                            f"DS-POLICY-01: products/{prod_slug}/BRAND.toml overrides "
                            f"assets.{ak}, which violates design_system.product_override_policy "
                            "= 'suite_gradient_and_logo_only'. Only logo lockup keys are permitted."
                        )
    elif policy == "full_subbrand":
        merged = merge_kits(company_kit, prod_kit)
        mpal = merged.get("palette", {})
        mtypo = merged.get("typography", {})
        if not mpal.get("canvas") or not mpal.get("primary") or not mtypo.get("display"):
            errors.append(
                f"DS-POLICY-01: products/{prod_slug}/BRAND.toml under 'full_subbrand' "
                "produced an incomplete merged kit (missing canvas, primary, or display)."
            )
    return errors
