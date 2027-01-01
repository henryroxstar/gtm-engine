"""Safe areas, aspect ratios, and presenter face bands shared by screen_ui, captions, and video_lint.

Leaf module (stdlib ``dataclasses`` only, zero ``gtm_core`` imports) serving as the single
canonical home for ``SafeArea``, ``SAFE_AREAS``, ``FACE_BANDS``, and ``face_band`` so the
shipped OSS cut and the private ``video_lint`` tier share one nominal type with zero ImportError
fallbacks, zero drift, and zero circular imports (PRD-110 OC-R5).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SafeArea:
    ratio: str
    width: int
    height: int
    left: float  # reserved fraction of width, each edge
    right: float
    top: float  # reserved fraction of height
    bottom: float


#: Target frame dims + reserved caption margins per platform ratio. ``left``/``right`` at 0.06
#: matches the observed defect (a caption box touching both edges); ``bottom`` is wider than
#: ``top`` on every ratio — that is where a caption block actually sits.
SAFE_AREAS: dict[str, SafeArea] = {
    "9:16": SafeArea("9:16", 1080, 1920, 0.06, 0.06, 0.08, 0.14),
    "4:5": SafeArea("4:5", 1080, 1350, 0.06, 0.06, 0.08, 0.12),
    "1:1": SafeArea("1:1", 1080, 1080, 0.06, 0.06, 0.08, 0.12),
    "16:9": SafeArea("16:9", 1920, 1080, 0.05, 0.05, 0.08, 0.12),
}

#: Vertical band of the frame, as fractions of height, where a presenter's face sits.
FACE_BANDS: dict[str, tuple[float, float]] = {
    "9:16": (0.06, 0.62),
    "16:9": (0.06, 0.72),
    "4:5": (0.22, 0.62),
    "1:1": (0.22, 0.62),
}

_DEFAULT_FACE_BAND = (0.22, 0.62)


def face_band(ratio: str) -> tuple[float, float]:
    """The (top, bottom) face band for a ratio, as fractions of frame height."""
    return FACE_BANDS.get(ratio, _DEFAULT_FACE_BAND)


__all__ = ["FACE_BANDS", "SAFE_AREAS", "SafeArea", "face_band", "_DEFAULT_FACE_BAND"]
