"""Glyph/palette colour resolution and the pure-pixel contrast measurements (PIL work stays
inside the captions allowlist). Split from captions.py (PRD-101 PI-R4.1 Batch 6.8).
"""

from __future__ import annotations

from typing import cast

from PIL import Image

__all__ = [
    "_GLYPH_LUMA_FLOOR",
    "_GLYPH_COLOR_TOLERANCE",
    "_relative_luminance",
    "contrast_against_backdrop",
    "backdrop_luma",
    "_hex_to_rgba",
    "_resolve_accent_rgba",
    "_emphasis_rgba",
    "_DARK_GLYPH_LUMA_THRESHOLD",
    "SCRIM_ALPHA",
    "_FALLBACK_LIGHT_GLYPH",
    "_FALLBACK_DARK_GLYPH",
    "_LIGHT_POLE_MIN_LUMA",
    "_DARK_POLE_MAX_LUMA",
    "_LIGHT_CANDIDATE_KEYS",
    "_DARK_CANDIDATE_KEYS",
    "_first_pole",
    "_resolve_glyph_rgba",
]


#: Pixels at or above this 0-255 luma inside a caption crop are assumed to BE the glyphs, and are
#: excluded when measuring what sits behind them. Captions render white or brand-accent on
#: transparency; without this the text would measure its own contrast against itself.
_GLYPH_LUMA_FLOOR = 200
#: Manhattan RGB distance within which a pixel counts as glyph rather than backdrop.
_GLYPH_COLOR_TOLERANCE = 150


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    """WCAG 2.x relative luminance from 0-255 sRGB. Linearised — a raw ``mean/255`` is NOT a
    relative luminance and understates contrast badly in the mid-tones (luma 85 reads as 2.7:1
    unlinearised and 7.5:1 correctly), which is exactly the error that produced a false
    "every caption fails AA" report on 2026-08-28."""

    def _lin(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_against_backdrop(
    png_bytes: bytes, *, glyph_rgb: tuple[int, int, int] = (255, 255, 255)
) -> dict | None:
    """WCAG contrast ratio of ``glyph_rgb`` against what sits BEHIND it in a caption-box crop.

    Pure pixel work on bytes — the caller does the seeking and cropping. Glyph-bright pixels are
    dropped before averaging: an average over the whole crop would include the glyphs themselves,
    which are the brightest thing in it, and would report the caption as higher-contrast than it
    is. Failing conservatively in the wrong direction is worse than not measuring.

    Lives here rather than in :mod:`gtm_core.video_lint` because it is pixel work, and pixel work
    lives in the three allowlisted modules — the same reason :func:`overlaps_face_band` is here.
    Returns ``None`` if the bytes are not a decodable image."""
    import io

    try:
        img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    except Exception:  # noqa: BLE001 — a corrupt sample must not sink the caller's whole pass
        return None

    gr, gg, gb = glyph_rgb
    raw = img.tobytes()  # not getdata(): deprecated in Pillow 11, removed in 14
    sums = [0, 0, 0]
    kept = 0
    for off in range(0, len(raw) - 2, 3):
        r, g, b = raw[off], raw[off + 1], raw[off + 2]
        # Is this pixel a GLYPH? Judged by nearness to the caller's own glyph colour, not by
        # brightness. A fixed luma floor assumed glyphs are always the bright thing, which was
        # true only while this module hardcoded white type; once captions flip to DARK glyphs on
        # a light backdrop (see _resolve_glyph_rgba) a brightness test discards the BACKDROP and
        # averages the type, inverting the very measurement V11 exists to make.
        if abs(r - gr) + abs(g - gg) + abs(b - gb) > _GLYPH_COLOR_TOLERANCE:
            sums[0] += r
            sums[1] += g
            sums[2] += b
            kept += 1
    if kept:
        mean = (sums[0] / kept, sums[1] / kept, sums[2] / kept)
    else:
        # Every pixel matched the glyph colour: the backdrop is indistinguishable from the
        # type, which is its own failure.
        n = max(1, len(raw) // 3)
        mean = (sum(raw[0::3]) / n, sum(raw[1::3]) / n, sum(raw[2::3]) / n)

    lo, hi = sorted((_relative_luminance(mean), _relative_luminance(glyph_rgb)))
    return {"ratio": round((hi + 0.05) / (lo + 0.05), 2), "bg_luma": round(sum(mean) / 3, 1)}


def backdrop_luma(png_bytes: bytes) -> float | None:
    """Mean WCAG relative luminance of a caption-box crop. Pure pixel work on bytes — the caller
    does the seeking and cropping, the same split :func:`contrast_against_backdrop` uses and the
    reason both live here rather than in the ffmpeg modules (see
    tests/media/test_captions_module_boundary.py).

    Feeds :func:`render`'s ``backdrop_luma``, which picks glyph colour from it. Returns ``None``
    on undecodable bytes so the caller degrades to the default rather than failing a burn."""
    import io

    try:
        img = Image.open(io.BytesIO(png_bytes)).convert("RGB").resize((32, 32))
    except Exception:  # noqa: BLE001 — advisory measurement, never sinks the caller
        return None
    # An RGB image's getdata() is a sequence of (r, g, b) tuples; Pillow's ImagingCore stub
    # omits __iter__, so the cast names the shape the convert("RGB") above guarantees.
    px = cast("list[tuple[int, int, int]]", img.getdata())
    n = max(1, len(px))
    return _relative_luminance(
        (sum(p[0] for p in px) / n, sum(p[1] for p in px) / n, sum(p[2] for p in px) / n)
    )


def _hex_to_rgba(value: str) -> tuple[int, int, int, int] | None:
    """Parse a '#RRGGBB' (or '#RRGGBBAA') brand color. Returns None for anything else — a
    malformed palette value degrades to no emphasis coloring, never a crash mid-render."""
    if not isinstance(value, str):
        return None
    v = value.strip().lstrip("#")
    if len(v) not in (6, 8):
        return None
    try:
        r, g, b = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
        a = int(v[6:8], 16) if len(v) == 8 else 255
    except ValueError:
        return None
    return (r, g, b, a)


def _resolve_accent_rgba(kit: dict) -> tuple[int, int, int, int] | None:
    """Best-effort brand accent color for keyword emphasis, from ``[palette].accent``. Absent or
    unparseable is not an error here — :func:`render`'s ``emphasis`` degrades to plain white text
    rather than refusing to render, since emphasis is a nice-to-have, not a disclosure-grade fact
    (unlike :func:`load_face`, which never falls back)."""
    palette = kit.get("palette") if isinstance(kit, dict) else None
    accent = (palette or {}).get("accent") if isinstance(palette, dict) else None
    return _hex_to_rgba(accent) if accent else None


def _emphasis_rgba(
    kit: dict, glyph_rgba: tuple[int, int, int, int]
) -> tuple[int, int, int, int] | None:
    """The colour an emphasised word is drawn in: the accent, unless the accent IS the caption
    colour. On a dark-theme kit with no light ``canvas``/``surface``, the light glyph pole falls
    through to ``[palette].accent`` — so emphasis in the accent drew the key word in exactly the
    colour of every other word, and nothing stood out (seen 2026-10-20 on a teal-captioned film).
    Then the emphasis takes the kit's other light pole — ``ink``, ``text`` or ``secondary`` —
    and is ``None`` (no emphasis colouring, never a raise) when the kit has none that differs."""
    accent = _resolve_accent_rgba(kit)
    if accent is not None and accent[:3] != glyph_rgba[:3]:
        return accent
    palette = kit.get("palette") if isinstance(kit, dict) else None
    palette = palette if isinstance(palette, dict) else {}
    for key in ("ink", "text", "secondary"):
        rgba = _hex_to_rgba(palette.get(key) or "")
        if (
            rgba is not None
            and rgba[:3] != glyph_rgba[:3]
            and _relative_luminance(rgba[:3]) >= _LIGHT_POLE_MIN_LUMA
        ):
            return rgba
    return None


#: Backdrop relative luminance at or above which the caption flips to DARK glyphs. 0.40 sits well
#: clear of both clusters actually measured on real assets — a lamplit library interior reads
#: ~0.05-0.13, the app's own near-white UI reads ~0.88 — so the decision is never marginal.
_DARK_GLYPH_LUMA_THRESHOLD = 0.40
#: Scrim opacity. Enough to carry a mid-tone backdrop past WCAG AA, light enough
#: that the picture still reads through it.
SCRIM_ALPHA = 150
_FALLBACK_LIGHT_GLYPH = (255, 255, 255, 255)
_FALLBACK_DARK_GLYPH = (30, 28, 22, 255)  # neutral near-black; overridden by [palette].ink


#: A palette entry is a usable LIGHT glyph only above this relative luminance, and a usable DARK
#: glyph only below the second — poles, not mid-tones, because neither pole is 4.5:1 from the
#: middle (see the scrim comment in :func:`render`).
_LIGHT_POLE_MIN_LUMA = 0.60
_DARK_POLE_MAX_LUMA = 0.20
#: Palette keys tried, in order, for each pole. ``canvas`` appears in BOTH lists on purpose — it
#: is whichever tone the kit's ground is, and only its measured luminance says which.
_LIGHT_CANDIDATE_KEYS = ("canvas", "surface", "primary", "accent")
_DARK_CANDIDATE_KEYS = ("ink", "canvas", "secondary")


def _first_pole(palette: dict, keys: tuple[str, ...], *, light: bool):
    """First palette entry under ``keys`` whose measured luminance sits at the wanted pole."""
    for key in keys:
        rgba = _hex_to_rgba(palette.get(key) or "")
        if rgba is None:
            continue
        luma = _relative_luminance(rgba[:3])
        if (light and luma >= _LIGHT_POLE_MIN_LUMA) or (not light and luma <= _DARK_POLE_MAX_LUMA):
            return rgba
    return None


def _resolve_glyph_rgba(
    kit: dict, backdrop_luma: float | None
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Pick (glyph, stroke) from the tenant's palette and the MEASURED backdrop.

    Until 2026-09-03 this module drew every caption in hardcoded pure white and never consulted
    the kit at all — while the kit advertised a preset named ``bao-lower-cream``. On a dark film
    that is invisible as a defect; on a light one it is invisible as a caption. Measured on a real
    asset: white-on-app-UI came out at **1.10:1** (WCAG AA wants 4.5:1), i.e. burned type that is
    physically present and cannot be read, plus two more captions at 3.97:1.

    The two poles are DERIVED FROM MEASURED LUMINANCE, never from what a palette key is named.
    Until 2026-09-11 ``palette.canvas`` was read as the light glyph and ``palette.ink`` as the
    dark one. That holds for a cream kit (light canvas, dark ink) and fails for a dark-theme kit —
    near-black ``canvas``, near-white ``primary``, no ``ink`` at all — where BOTH branches of the
    backdrop decision then resolve to near-black type, and a captions-only film shipped with
    captions nobody could read on its dark picture. ``canvas`` is whichever tone the kit's ground
    is; only its luminance says which pole it can serve. A kit may also name the pair outright as
    ``[captions].glyph_light`` / ``[captions].glyph_dark``, which wins over the derivation.

    The stroke is the belt-and-braces half and is not decoration: it is the OPPOSITE tone, so even
    if ``backdrop_luma`` is unrepresentative of the pixels actually behind the glyphs — a busy or
    mixed backdrop, a shot that changes brightness under the caption — the type still separates
    from the picture. Contrast then degrades gracefully instead of vanishing."""
    palette = kit.get("palette") if isinstance(kit, dict) else None
    palette = palette if isinstance(palette, dict) else {}
    captions = kit.get("captions") if isinstance(kit, dict) else None
    captions = captions if isinstance(captions, dict) else {}
    light = (
        _hex_to_rgba(captions.get("glyph_light") or "")
        or _first_pole(palette, _LIGHT_CANDIDATE_KEYS, light=True)
        or _FALLBACK_LIGHT_GLYPH
    )
    dark = (
        _hex_to_rgba(captions.get("glyph_dark") or "")
        or _first_pole(palette, _DARK_CANDIDATE_KEYS, light=False)
        or _FALLBACK_DARK_GLYPH
    )
    if backdrop_luma is None:
        # Unmeasured: prior behaviour (light glyphs), but still stroked.
        return light, dark
    if backdrop_luma >= _DARK_GLYPH_LUMA_THRESHOLD:
        return dark, light
    return light, dark
