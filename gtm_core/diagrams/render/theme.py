"""Diagram theme resolution: kit palette loading, safe colors, dark detection.

Split from render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re
import xml.sax.saxutils as saxutils  # nosec B406  # nosemgrep: use-defused-xml
from pathlib import Path

__all__ = [
    "_escape",
    "_DEFAULT_THEME",
    "_is_dark_hex",
    "_load_diagram_kit_dict",
    "_SAFE_CSS_COLOR_RE",
    "_safe_color",
    "_apply_diagram_palette",
    "resolve_diagram_theme",
]


def _escape(text: str) -> str:
    """Safely escape text for XML / SVG attributes and text nodes, stripping invalid XML 1.0 control chars."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text))
    return saxutils.escape(cleaned, {'"': "&quot;", "'": "&apos;"})


_DEFAULT_THEME: dict[str, str] = {
    "paper": "#f5f5f5",
    "surface": "#ffffff",
    "ink": "#2d3142",
    "primary": "#2d3142",
    "accent": "#eb6c36",
    "muted": "#4f5d75",
    "soft": "#7a8399",
    "rule": "#e2e5ea",
    "link": "#2e5aa8",
    "font_display": "'Tenon', 'Inter', -apple-system, sans-serif",
    "font_sans": "'Tenon', 'Inter', -apple-system, sans-serif",
    "font_mono": "'SF Mono', 'JetBrains Mono', ui-monospace, monospace",
}


def _is_dark_hex(sec: str) -> bool:
    if sec.startswith("#") and len(sec) == 7:
        try:
            r = int(sec[1:3], 16)
            g = int(sec[3:5], 16)
            b = int(sec[5:7], 16)
            lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
            return lum < 0.65
        except ValueError:
            return False
    return True


def _load_diagram_kit_dict(
    profiles_root: Path | dict[str, str | object] | None,
    profile: str | None,
    product: str | None,
) -> dict[str, object] | None:
    if isinstance(profiles_root, dict):
        return profiles_root
    if not profile:
        return None
    root = profiles_root if profiles_root is not None else Path("profiles")
    try:
        from gtm_core.brandkit import load_brand_kit

        return load_brand_kit(root, profile, product)
    except Exception:  # nosec B110
        return None


_SAFE_CSS_COLOR_RE = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|(?:rgb|hsl)a?\(\s*[0-9.,%\s/]+\s*\)|[a-zA-Z]{3,20})$"
)


def _safe_color(val: object) -> str | None:
    s = str(val or "").strip()
    return s if _SAFE_CSS_COLOR_RE.match(s) else None


def _apply_diagram_palette(
    theme: dict[str, str], palette: dict[str, object], *, is_dark_first: bool
) -> None:
    key_map: list[tuple[str, tuple[str, ...]]] = (
        [
            ("paper", ("canvas", "background", "canvas_light", "background_light")),
            ("surface", ("surface", "surface_light")),
            ("ink", ("ink", "text", "ink_light", "text_dark")),
            ("primary", ("primary",)),
            ("accent", ("accent", "primary")),
            ("rule", ("rule", "rule_light")),
        ]
        if is_dark_first
        else [
            ("paper", ("canvas_light", "canvas", "background_light", "background")),
            ("surface", ("surface_light", "surface")),
            ("ink", ("ink_light", "ink", "text_dark", "text")),
            ("primary", ("primary",)),
            ("accent", ("accent", "primary")),
            ("rule", ("rule_light", "rule")),
        ]
    )
    for target, sources in key_map:
        for src in sources:
            clean = _safe_color(palette.get(src))
            if clean:
                theme[target] = clean
                break
    if is_dark_first:
        for m_src in ("ink_muted", "muted", "secondary"):
            clean = _safe_color(palette.get(m_src))
            if clean:
                theme["muted"] = clean
                break
    elif "secondary" in palette:
        sec_clean = _safe_color(palette["secondary"])
        if sec_clean and _is_dark_hex(sec_clean):
            theme["muted"] = sec_clean


def resolve_diagram_theme(
    profiles_root: Path | dict[str, str | object] | None = None,
    profile: str | None = None,
    product: str | None = None,
) -> dict[str, str]:
    """Resolve brand tokens from the active profile's brandkit with safe defaults."""
    theme = dict(_DEFAULT_THEME)
    kit = _load_diagram_kit_dict(profiles_root, profile, product)
    if not isinstance(kit, dict):
        return theme

    try:
        ds = kit.get("design_system", {})
        is_dark_first = isinstance(ds, dict) and str(ds.get("archetype") or "") == "mission-control"
        palette = kit.get("palette", {})
        if isinstance(palette, dict):
            _apply_diagram_palette(theme, palette, is_dark_first=is_dark_first)

        typo = kit.get("typography", {})
        if isinstance(typo, dict):
            raw_display = str(typo.get("display") or typo.get("primary") or typo.get("body") or "")
            clean_display = re.sub(r"[^\w\s-]", "", raw_display).strip()
            if clean_display:
                theme["font_display"] = f"'{clean_display}', -apple-system, sans-serif"
                theme["font_sans"] = f"'{clean_display}', -apple-system, sans-serif"
            raw_mono = str(typo.get("mono") or "")
            clean_mono = re.sub(r"[^\w\s-]", "", raw_mono).strip()
            if clean_mono:
                theme["font_mono"] = f"'{clean_mono}', ui-monospace, monospace"
    except Exception:  # nosec B110
        pass

    return theme
