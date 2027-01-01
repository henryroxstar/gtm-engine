"""Type-size search: balanced wrapping at the largest font size that fits the safe box.
Split from captions.py (PRD-101 PI-R4.1 Batch 6.8).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .fonts import UnshapeableScript, _unshapeable_char
from .geometry import (
    BRAND_MAX_PX,
    CHARS_PER_LINE_MAX,
    ERROR_FLOOR_PX,
    LINE_SPACING,
    MAX_CAPTION_LINES,
    SafeArea,
    _safe_box_px,
)

__all__ = [
    "DoesNotFit",
    "_wrap_greedy",
    "_wrap_balanced",
    "fit",
]


class DoesNotFit(RuntimeError):
    """No font size down to ERROR_FLOOR_PX lets this text fit the safe area."""


def _wrap_greedy(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width_px: float,
    draw: ImageDraw.ImageDraw,
    *,
    max_chars: int | None = CHARS_PER_LINE_MAX,
) -> list[str]:
    """Greedy wrap under BOTH a pixel width and a character count.

    The character ceiling is Reap's published spec (28-36 chars/line) and it is not redundant
    with the pixel width: a narrow typeface clears the safe box at 40+ characters per line and is
    still a wall of text on a phone. Width protects the frame; character count protects the
    reader.
    """
    words = text.split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word])
        too_wide = draw.textlength(candidate, font=font) > max_width_px
        too_long = max_chars is not None and len(candidate) > max_chars
        if (not too_wide and not too_long) or not current:
            current.append(word)
        else:
            lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def _wrap_balanced(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width_px: float,
    draw: ImageDraw.ImageDraw,
    *,
    max_chars: int | None = CHARS_PER_LINE_MAX,
) -> list[str]:
    """The same break points as :func:`_wrap_greedy`, chosen for RAG instead of for greed.

    Greedy wrapping fills each line to the limit and gives the remainder to the last one, which on
    a two-line caption reliably produces a long line over an orphan: "I build all week. Nobody
    hears" / "about it." Both lines fit; the shape is wrong, and on a burned caption the shape is
    most of what the viewer registers before they read a word.

    This keeps the LINE COUNT greedy chose — the ceiling is a legibility rule and is not traded
    away — and then picks, among every split into that many lines, the one with the least
    raggedness. Breaking after a sentence end is rewarded, because a break that coincides with a
    full stop reads as intended rather than as running out of room: the same caption becomes
    "I build all week." / "Nobody hears about it."
    """
    words = text.split()
    if not words:
        return []
    target = len(_wrap_greedy(text, font, max_width_px, draw, max_chars=max_chars))
    #: The search below enumerates splits, which is exponential in the worst case. A burned caption
    #: is short by construction (`split_screens_segmented` chunks it first), so this is a guard
    #: against a caller passing a paragraph, not a real limit on any caption this renders.
    if target <= 1 or len(words) > 24:
        return _wrap_greedy(text, font, max_width_px, draw, max_chars=max_chars)

    def fits(chunk: list[str]) -> bool:
        line = " ".join(chunk)
        if max_chars is not None and len(line) > max_chars:
            return False
        return draw.textlength(line, font=font) <= max_width_px

    best: tuple[float, list[str]] | None = None

    def walk(start: int, lines: list[list[str]]) -> None:
        nonlocal best
        if len(lines) == target:
            if start != len(words):
                return
            widths = [draw.textlength(" ".join(c), font=font) for c in lines]
            slack = sum((max_width_px - w) ** 2 for w in widths[:-1])
            bonus = sum(
                max_width_px**2 * 0.35
                for c in lines[:-1]
                if c[-1].endswith((".", "?", "!", ":", ";"))
            )
            score = slack - bonus
            if best is None or score < best[0]:
                best = (score, [" ".join(c) for c in lines])
            return
        if start >= len(words):
            return
        for end in range(start + 1, len(words) + 1):
            chunk = words[start:end]
            if not fits(chunk):
                break
            walk(end, [*lines, chunk])

    walk(0, [])
    return best[1] if best else _wrap_greedy(text, font, max_width_px, draw, max_chars=max_chars)


def fit(
    text: str,
    *,
    area: SafeArea,
    face: Path,
    max_px: int = BRAND_MAX_PX,
    min_px: int = ERROR_FLOOR_PX,
    max_height_px: float | None = None,
    max_lines: int = MAX_CAPTION_LINES,
) -> tuple[list[str], int]:
    """Greedy-wrap ``text`` at the largest font size (stepping down by 2px) that fits inside the
    safe area's reserved caption box. Raises DoesNotFit naming the offending token when nothing
    down to ``min_px`` fits.

    ``max_height_px`` tightens the vertical budget below the safe box's own height. Upper
    placement needs this: the safe box starts at 8% of frame height but the face band starts at
    22%, so an upper-placed block has only 14% of the frame to live in — 189px at 4:5, which fits
    one line of brand-size type and not two. Without the tighter budget ``fit`` happily returns a
    two-line block that clears the *safe box* and lands on the presenter's forehead, which is
    exactly what ``video_lint``'s V3 then failed the finished file for."""
    bad = _unshapeable_char(text)
    if bad is not None:
        ch, name = bad
        raise UnshapeableScript(
            f"text contains {name} character {ch!r} — raqm is unavailable in this environment, "
            "so complex-script shaping is not supported"
        )

    _, _, safe_w, safe_h = _safe_box_px(area)
    if max_height_px is not None:
        safe_h = min(safe_h, max_height_px)
    scratch = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    font_px = max_px
    while font_px >= min_px:
        font = ImageFont.truetype(str(face), font_px)
        lines = _wrap_balanced(text, font, safe_w, scratch)
        ascent, descent = font.getmetrics()
        line_height = (ascent + descent) * LINE_SPACING
        block_height = len(lines) * line_height
        widest = max((scratch.textlength(line, font=font) for line in lines), default=0)
        if block_height <= safe_h and widest <= safe_w and len(lines) <= max_lines:
            return lines, font_px
        font_px -= 2

    # Nothing fit even at the floor — name the widest offending token.
    font = ImageFont.truetype(str(face), min_px)
    lines = _wrap_balanced(text, font, safe_w, scratch)
    widest_line = max(lines, key=lambda line: scratch.textlength(line, font=font))
    width = scratch.textlength(widest_line, font=font)
    if len(lines) > max_lines:
        raise DoesNotFit(
            f"caption needs {len(lines)} lines at the {min_px}px floor but the ceiling is "
            f"{max_lines} ({len(text.split())} words: {text!r}). A third line means the viewer is "
            "reading rather than watching — split the text into more screens instead of shrinking "
            "type nobody can read."
        )
    raise DoesNotFit(
        f"{widest_line!r} measures {width:.0f}px at the {min_px}px floor — safe width is "
        f"{safe_w}px. No smaller size is legible; split the text into more screens."
    )
