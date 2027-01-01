"""Safe-area geometry, placement resolution and the legibility constants of the caption
pipeline. Split from the captions.py monolith (PRD-101 PI-R4.1 Batch 6.8), bodies verbatim.
"""

from __future__ import annotations

from typing import Protocol

from ..safe_areas import SAFE_AREAS as SAFE_AREAS
from ..safe_areas import SafeArea as SafeArea
from ..safe_areas import face_band as face_band

__all__ = [
    "SAFE_AREAS",
    "SafeArea",
    "face_band",
    "PLACEMENTS",
    "DEFAULT_PLACEMENT",
    "_UPPER_PLACEMENT_PRESETS",
    "resolve_placement",
    "upper_placement_fits",
    "ERROR_FLOOR_PX",
    "BRAND_MAX_PX",
    "CHARS_PER_LINE_MIN",
    "CHARS_PER_LINE_MAX",
    "MAX_CAPTION_LINES",
    "LINE_SPACING",
    "_safe_box_px",
    "_block_top",
    "overlaps_face_band",
    "caption_box_crop",
    "_placement_height_budget",
]


class _SafeAreaLike(Protocol):
    """Structural safe-area shape shared by ``video_lint.model.SafeArea`` and the local
    ImportError fallback below — frozen dataclasses with identical fields, so the geometry
    helpers accept either without importing across the fallback boundary."""

    @property
    def ratio(self) -> str: ...

    @property
    def width(self) -> int: ...

    @property
    def height(self) -> int: ...

    @property
    def left(self) -> float: ...

    @property
    def right(self) -> float: ...

    @property
    def top(self) -> float: ...

    @property
    def bottom(self) -> float: ...


# SafeArea, SAFE_AREAS, and face_band are imported above from ..safe_areas (the single leaf
# canonical definition shared across screen_ui, captions, and video_lint — zero fallback drift).


#: Where the caption block sits INSIDE the safe box. ``upper``/``lower`` hug the reserved margin
#: they are named for; ``center`` is the historical behaviour and is retained only because a
#: face-free asset (a pure screen capture) can legitimately want it.
#:
#: ``center`` is the documented defect (2026-08-18): the safe area reserves EDGES, so centring in
#: it is simultaneously the furthest point from every margin and squarely on the speaker's mouth.
#: For 4:5 that computed to y=595 in a 1350px frame. ``gtm_core.video_lint``'s V3
#: ``caption_over_face`` rule catches the combination of ``center`` and a rendered identity.
PLACEMENTS: tuple[str, ...] = ("upper", "center", "lower")

#: Default placement. ``lower`` is the lower-third convention every talking-head short uses: it
#: keeps text near the face without covering it, and sits above the reserved bottom margin where
#: platform UI chrome lives.
DEFAULT_PLACEMENT = "lower"

#: Reap system caption presets whose own catalogue entry describes UPPER placement. Read live from
#: Reap's ``get_caption_styles`` on 2026-08-19 — not inferred from the id, which says nothing.
#:
#: This exists so a tenant that already declares a preset does not have to declare placement
#: twice. One live tenant kit's ``[captions].preset = "system_indigo"`` was ALREADY an
#: upper-placement choice while the local Pillow path centred the text over the speaker's face —
#: the brand kit had the right answer and the renderer never read it.
_UPPER_PLACEMENT_PRESETS = frozenset(
    {
        "system_crimson",
        "system_ember",
        "system_ember_duo",
        "system_halo",
        "system_indigo",
        "system_lumina",
        "system_prism",
        "system_ticker",
        "system_trophy",
    }
)


def resolve_placement(
    kit: dict, *, default: str = DEFAULT_PLACEMENT, ratio: str | None = None
) -> str:
    """Caption placement for a merged brand kit.

    Precedence: an explicit ``[captions].placement`` wins; otherwise a declared
    ``[captions].preset`` known to be upper-placement implies ``"upper"``; otherwise ``default``.
    An unrecognised explicit value falls back to ``default`` rather than raising — placement is a
    layout preference, and a typo should not block a finish run (unlike the caption FONT, which
    fails loudly because a silent substitute would ship off-brand type).

    ``ratio``, when given, applies the one geometric constraint that outranks preference: on 9:16
    and 16:9 the face band starts above the safe box, so ``upper`` has no room clear of a
    presenter's head and resolves to ``lower`` instead. Without this a kit whose preset implies
    ``upper`` — ``system_indigo`` does — silently produced captions across the forehead on every
    vertical presenter asset, which is the 2026-08-28 three-questions-p1 defect.
    """
    section = kit.get("captions") if isinstance(kit, dict) else None
    if not isinstance(section, dict):
        return default
    explicit = str(section.get("placement") or "").strip().lower()
    if explicit in PLACEMENTS:
        resolved = explicit
    elif str(section.get("preset") or "").strip() in _UPPER_PLACEMENT_PRESETS:
        resolved = "upper"
    else:
        resolved = default
    if resolved == "upper" and ratio and not upper_placement_fits(ratio):
        return "lower"
    return resolved


def upper_placement_fits(ratio: str) -> bool:
    """Whether ``upper`` has any vertical room above the face band at this ratio."""
    area = SAFE_AREAS.get(ratio)
    if area is None:
        return True
    return (_placement_height_budget(area, "upper") or 0.0) >= ERROR_FLOOR_PX


#: Below this, caption text is not legibly readable on a phone screen (~3.1% of a 1080px frame).
ERROR_FLOOR_PX = 34
#: Starting point for the fit-shrink search — the caption max size at 1080 width.
#:
#: Lowered 72 -> 62 on 2026-08-20 (PRD W5) to match Reap's own published caption spec: ~48-62px at
#: 1080 width, 28-36 characters per line, at most two lines. The oversized default is what forced
#: two-line wrapping into the face band, which then forced the placement clamp — the geometry
#: defect and the type-size defect were the same defect, approached from opposite ends. We were
#: hand-rolling captions against a vendor spec we already had and had not read.
BRAND_MAX_PX = 62
#: Reap's published legibility band, used by the fit search and reported by the linter. Not a hard
#: refusal: a short hook line at 62px can legitimately sit under 28 characters.
CHARS_PER_LINE_MIN = 28
CHARS_PER_LINE_MAX = 36
#: A third line means the viewer is reading, not watching. Reap's spec and our own V7 reading
#: budget agree on this one.
MAX_CAPTION_LINES = 2
#: Line spacing multiplier applied to the font's own line height.
LINE_SPACING = 1.2


def _safe_box_px(area: _SafeAreaLike) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the reserved caption box within the frame, in pixels."""
    x = round(area.width * area.left)
    y = round(area.height * area.top)
    w = area.width - round(area.width * area.right) - x
    h = area.height - round(area.height * area.bottom) - y
    return x, y, w, h


def _block_top(box_y: int, box_h: int, block_height: float, placement: str) -> float:
    """Vertical origin of the caption block inside the safe box, per placement.

    ``upper``/``lower`` sit flush against the safe box's own top/bottom edge, so the block stays
    inside the reserved area (V3's existing containment check still holds) while staying clear of
    the face band. ``center`` reproduces the historical centring.
    """
    if placement == "upper":
        return float(box_y)
    if placement == "lower":
        return float(box_y + box_h - block_height)
    return box_y + (box_h - block_height) / 2


def overlaps_face_band(top: float, height: float, frame_height: int, ratio: str) -> bool:
    """Whether a caption block at ``top`` of ``height`` px intrudes on the presenter's face band.

    Shared with :mod:`gtm_core.video_lint` (same table) so the renderer can warn at render time
    and the linter can fail the finished asset on the identical arithmetic. ``ratio`` is required
    because the band is per-ratio: a 9:16 full-bleed presenter's head sits far higher in frame
    than a 4:5 medium-close-up's, and the single global band that predated this missed it.
    """
    band_top, band_bottom = face_band(ratio)
    face_y0 = frame_height * band_top
    face_y1 = frame_height * band_bottom
    return top < face_y1 and (top + height) > face_y0


def caption_box_crop(ratio: str, placement: str) -> tuple[int, int, int, int] | None:
    """(w, h, x, y) of the region a caption will actually cover, for an ffmpeg ``crop=``.

    Half the safe box, not the whole frame: a film that is dark overall but light exactly where
    the type lands is the case a frame-wide average gets wrong."""
    if ratio not in SAFE_AREAS:
        return None
    area = SAFE_AREAS[ratio]
    x = round(area.width * area.left)
    w = round(area.width * (1 - area.left - area.right))
    y = round(area.height * area.top)
    h = round(area.height * (1 - area.top - area.bottom))
    if placement == "lower":
        y, h = y + h // 2, h // 2
    elif placement == "upper":
        h = h // 2
    return w, h, x, y


def _placement_height_budget(area: _SafeAreaLike, placement: str) -> float | None:
    """Vertical room a block actually has at this placement, or ``None`` for the full safe box.

    Only ``upper`` is constrained: it hugs the top margin, so everything below the face band's
    top edge is unavailable to it. ``lower`` hugs the bottom margin and the face band ends well
    above that, so the safe box is already the binding constraint. ``center`` is unconstrained
    because it is *defined* as sitting on the face — it exists only for face-free assets.

    Returns ``0.0`` when ``upper`` has no room at all, which is the honest answer for 9:16 and
    16:9: their face bands start ABOVE the safe box, so no upper block clears a presenter's head.
    The caller decides what to do about it — clamping to 1px and rendering an illegible sliver,
    as this did before 2026-08-28, is the one thing it must not do silently.
    """
    if placement != "upper":
        return None
    _, box_y, _, _ = _safe_box_px(area)
    band_top, _ = face_band(area.ratio)
    return max(0.0, area.height * band_top - box_y)
