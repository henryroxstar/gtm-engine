"""PIL-to-PNG caption rendering, the ffmpeg overlay fragment and the captions.json sidecar.
Split from captions.py (PRD-101 PI-R4.1 Batch 6.8).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .color import SCRIM_ALPHA, _emphasis_rgba, _resolve_glyph_rgba
from .fit import fit
from .fonts import load_face
from .geometry import (
    DEFAULT_PLACEMENT,
    LINE_SPACING,
    PLACEMENTS,
    SAFE_AREAS,
    _block_top,
    _placement_height_budget,
    _safe_box_px,
    upper_placement_fits,
)
from .screens import Screen

__all__ = [
    "RenderedScreen",
    "_draw_line_with_emphasis",
    "render",
    "overlay_filtergraph",
    "sidecar_payload",
    "write_sidecar",
]


@dataclass(frozen=True)
class RenderedScreen:
    screen: Screen
    png_path: Path
    font_px: int
    lines: tuple[str, ...]
    box: dict  # {"x": int, "y": int, "w": int, "h": int} — pixel bounds within the frame
    font_path: Path
    #: The colour the type was actually drawn in. Recorded because a contrast measurement can
    #: only judge the glyph it is told about: measured against an assumed white glyph, near-black
    #: type on a dark picture reads as a PASS.
    glyph_rgb: tuple[int, int, int] | None = None


def _draw_line_with_emphasis(
    draw: ImageDraw.ImageDraw,
    line: str,
    x: float,
    y: float,
    *,
    font: ImageFont.FreeTypeFont,
    emphasis_lower: set[str],
    accent_rgba: tuple[int, int, int, int],
    glyph_rgba: tuple[int, int, int, int],
    stroke_rgba: tuple[int, int, int, int],
    stroke_w: int,
) -> None:
    """Draw one wrapped line word-by-word, coloring an emphasized word in the brand accent.
    Space width is measured once and reused (a single space's width is stable within one font/
    size) rather than re-measuring per gap."""
    space_w = draw.textlength(" ", font=font)
    cursor = x
    for word in line.split(" "):
        bare = word.strip(".,!?;:\"'").lower()
        fill = accent_rgba if bare in emphasis_lower else glyph_rgba
        draw.text(
            (cursor, y),
            word,
            font=font,
            fill=fill,
            stroke_width=stroke_w,
            stroke_fill=stroke_rgba,
        )
        cursor += draw.textlength(word, font=font) + space_w


def render(
    screens: list[Screen],
    *,
    ratio: str,
    kit: dict,
    out_dir: Path,
    repo_root: Path | None = None,
    emphasis: frozenset[str] = frozenset(),
    placement: str = DEFAULT_PLACEMENT,
    backdrop_luma: float | None = None,
) -> list[RenderedScreen]:
    """Render each screen to a transparent PNG sized to the frame, positioned inside the safe
    caption box. Raises FontMissing / DoesNotFit / UnshapeableScript per-screen.

    ``emphasis`` is a set of words (case-insensitive, punctuation-stripped match) to draw in the
    brand's ``[palette].accent`` color instead of white — a keyword-emphasis pass over the same
    geometry ``fit()`` already computed, never a second wrap/fit. Absent an accent color, matched
    words still render, just not visually distinguished — never a raise.

    ``placement`` is where the block sits inside the safe box — see :data:`PLACEMENTS`. The
    default is lower-third; ``center`` is accepted for face-free assets but lands on a presenter's
    mouth, which is why ``video_lint``'s V3 fails that combination on the finished file."""
    if ratio not in SAFE_AREAS:
        raise ValueError(f"unknown ratio {ratio!r} — expected one of {sorted(SAFE_AREAS)}")
    if placement not in PLACEMENTS:
        raise ValueError(f"unknown placement {placement!r} — expected one of {list(PLACEMENTS)}")
    if placement == "upper" and not upper_placement_fits(ratio):
        # Before 2026-08-28 this clamped to 1px and rendered anyway. Refusing is the point: the
        # caller has asked for a position that cannot exist at this ratio, and the silent version
        # of that produced 64 caption screens across a presenter's forehead.
        raise ValueError(
            f"placement='upper' has no room at {ratio}: the face band starts above the safe "
            "box, so no upper block clears a presenter's head. Use placement='lower' (or call "
            "resolve_placement(kit, ratio=...), which downgrades automatically)."
        )
    area = SAFE_AREAS[ratio]
    face = load_face(kit, repo_root=repo_root)
    box_x, box_y, box_w, box_h = _safe_box_px(area)
    glyph_rgba, stroke_rgba = _resolve_glyph_rgba(kit, backdrop_luma)
    accent_rgba = _emphasis_rgba(kit, glyph_rgba)
    emphasis_lower = {w.strip(".,!?;:\"'").lower() for w in emphasis}

    out_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[RenderedScreen] = []
    for i, screen in enumerate(screens):
        lines, font_px = fit(
            screen.text,
            area=area,
            face=face,
            max_height_px=_placement_height_budget(area, placement),
        )
        font = ImageFont.truetype(str(face), font_px)
        # Scales with type size so the outline reads the same at any fit — a fixed pixel stroke
        # is heavy on a short line (large font) and invisible on a long one (small font).
        stroke_w = max(2, round(font_px / 26))

        img = Image.new("RGBA", (area.width, area.height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # Scrim layer, composited UNDER the type. Colour choice alone cannot rescue a MID-TONE
        # backdrop: measured on this asset, a lamplit desk at luma ~0.20 gives 3.4:1 with cream
        # glyphs and no better inverted, because neither pole is 4.5:1 from the middle. The scrim
        # manufactures the pole. Drawn in the stroke tone (opposite the glyphs), rounded, blurred
        # so it reads as a soft vignette rather than a hard lower-third bar, and skipped entirely
        # when the caption is empty.
        scrim = Image.new("RGBA", (area.width, area.height), (0, 0, 0, 0))
        ascent, descent = font.getmetrics()
        line_height = (ascent + descent) * LINE_SPACING
        block_height = len(lines) * line_height
        block_top = _block_top(box_y, box_h, block_height, placement)

        widths = [draw.textlength(line, font=font) for line in lines]
        max_width = max(widths, default=0)
        block_left = box_x + (box_w - max_width) / 2  # horizontally centred

        pad_x, pad_y = round(font_px * 0.55), round(font_px * 0.34)
        ImageDraw.Draw(scrim).rounded_rectangle(
            [
                block_left - pad_x,
                block_top - pad_y,
                block_left + max_width + pad_x,
                block_top + block_height + pad_y,
            ],
            radius=round(font_px * 0.4),
            fill=(*stroke_rgba[:3], SCRIM_ALPHA),
        )
        img.alpha_composite(scrim.filter(ImageFilter.GaussianBlur(round(font_px * 0.18))))

        y = block_top
        for line, w in zip(lines, widths, strict=True):
            x = block_left + (max_width - w) / 2
            if emphasis_lower and accent_rgba is not None:
                _draw_line_with_emphasis(
                    draw,
                    line,
                    x,
                    y,
                    font=font,
                    emphasis_lower=emphasis_lower,
                    accent_rgba=accent_rgba,
                    glyph_rgba=glyph_rgba,
                    stroke_rgba=stroke_rgba,
                    stroke_w=stroke_w,
                )
            else:
                draw.text(
                    (x, y),
                    line,
                    font=font,
                    fill=glyph_rgba,
                    stroke_width=stroke_w,
                    stroke_fill=stroke_rgba,
                )
            y += line_height

        png_path = out_dir / f"caption_{i:02d}.png"
        img.save(png_path)

        rendered.append(
            RenderedScreen(
                screen=screen,
                png_path=png_path,
                font_px=font_px,
                lines=tuple(lines),
                box={
                    "x": round(block_left),
                    "y": round(block_top),
                    "w": round(max_width),
                    "h": round(block_height),
                },
                font_path=face,
                glyph_rgb=glyph_rgba[:3],
            )
        )
    return rendered


def overlay_filtergraph(rendered: list[RenderedScreen]) -> str:
    """Build the ffmpeg filter_complex fragment overlaying each caption PNG onto input 0, in
    order. Assumes each PNG is added as a sequential ffmpeg -i input starting at index 1.

    Each caption PNG is a FULL-FRAME-sized transparent canvas (render() draws the text at its
    already-computed absolute position within that canvas) — the overlay itself must therefore
    sit at (0, 0). Overlaying at ``r.box['x']``/``r.box['y']`` would double-apply the offset
    (once baked into the PNG, once again by the overlay filter), pushing the caption further
    right/down each render and, for a wide line, off the right edge of the frame entirely."""
    if not rendered:
        return ""
    label = "0:v"
    parts = []
    for i, r in enumerate(rendered, start=1):
        out_label = f"vcap{i}" if i < len(rendered) else "vout"
        enable = f"between(t,{r.screen.start_s},{r.screen.end_s})"
        parts.append(f"[{label}][{i}:v]overlay=x=0:y=0:enable='{enable}'[{out_label}]")
        label = out_label
    return ";".join(parts)


def sidecar_payload(rendered: list[RenderedScreen], *, ratio: str) -> dict:
    """The captions.json-shaped payload — the geometry contract gtm_core.video_lint's V3 checks
    against. Factored out of :func:`write_sidecar` so :mod:`gtm_core.video_finish` can embed the
    identical payload into finish-<ratio>.json (render_manifest.FinishManifest.captions) without
    a second render pass or a second file read."""
    area = SAFE_AREAS[ratio]
    font_path = None
    font_sha256 = None
    if rendered:
        font_path = str(rendered[0].font_path)
        font_sha256 = hashlib.sha256(rendered[0].font_path.read_bytes()).hexdigest()

    return {
        "frame": [area.width, area.height],
        "safe_area": {
            "left": area.left,
            "right": area.right,
            "top": area.top,
            "bottom": area.bottom,
        },
        "font_path": font_path,
        "font_sha256": font_sha256,
        "screens": [
            {
                "index": i,
                "text": r.screen.text,
                "start_s": r.screen.start_s,
                "end_s": r.screen.end_s,
                "estimated": r.screen.estimated,
                "font_px": r.font_px,
                "lines": list(r.lines),
                "box": r.box,
                "png": str(r.png_path),
                "glyph_rgb": list(r.glyph_rgb) if r.glyph_rgb is not None else None,
            }
            for i, r in enumerate(rendered)
        ],
    }


def write_sidecar(rendered: list[RenderedScreen], *, ratio: str, out_dir: Path) -> Path:
    """Write captions.json — the geometry contract gtm_core.video_lint's V3 checks against."""
    payload = sidecar_payload(rendered, ratio=ratio)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "captions.json"
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return out_path
