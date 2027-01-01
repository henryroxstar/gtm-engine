"""Re-exports canonical safe areas and screen_ui dimension lookup tables.

Canonical definitions live in :mod:`gtm_core.safe_areas` (a zero-dependency leaf module so
``captions``, ``screen_ui``, and ``video_lint`` share one nominal ``SafeArea`` without circular
imports).
"""

from __future__ import annotations

from ..safe_areas import (
    _DEFAULT_FACE_BAND as _DEFAULT_FACE_BAND,
)
from ..safe_areas import (
    FACE_BANDS as FACE_BANDS,
)
from ..safe_areas import (
    SAFE_AREAS as SAFE_AREAS,
)
from ..safe_areas import (
    SafeArea as SafeArea,
)
from ..safe_areas import (
    face_band as face_band,
)

_RATIO_DIMS: dict[str, tuple[int, int]] = {k: (v.width, v.height) for k, v in SAFE_AREAS.items()}
_DIMS_TO_RATIO: dict[tuple[int, int], str] = {v: k for k, v in _RATIO_DIMS.items()}

__all__ = ["FACE_BANDS", "SAFE_AREAS", "SafeArea", "face_band", "_RATIO_DIMS", "_DIMS_TO_RATIO"]
