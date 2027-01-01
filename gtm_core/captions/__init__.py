"""Caption rendering — PIL-to-PNG, never ffmpeg's ``drawtext``/``ass``/``subtitles`` filters.

F1: the operator's local ffmpeg (Homebrew 8.1.1)
is built without libfreetype/libass — ``ffmpeg -filters`` lists none of ``drawtext``, ``ass``,
``subtitles``. Debian's build (the one CI and the Dockerfile use) *does* have them, which means a
drawtext-based design would pass in CI and fail on the one machine every asset is actually made
on. So captions are rendered as transparent PNGs with Pillow, then composited onto the video with
plain ``overlay`` — a filter every ffmpeg build has.

This is the ONLY module in ``gtm_core/`` permitted to import Pillow (enforced by
``tests/media/test_captions_module_boundary.py``); the import is top-level, not lazy, so a
Pillow-less environment fails loudly at import time naming this module, rather than at some
later, harder-to-diagnose call site. :mod:`gtm_core.video_finish` imports this module lazily,
inside its caption stage only, so normalize/cut/grade/encode still work without Pillow installed.

FONT SUPPLY CHAIN (operator decision, this session)
----------------------------------------------------
No font is vendored by this module or bundled with the repo by default. The caption face is
resolved from the tenant's brand kit at ``[typography.font_files].<role>`` (default role
``"caption"``) via :func:`load_face`, which raises :class:`FontMissing` naming the configured
path when the key is absent or the file does not exist — never a bitmap-font fallback, because a
silent substitute would ship on-brand-looking captions that are not on-brand. The recommended
caption face is Inter (already in every profile's ``[typography].fallback_stack``); the operator
supplies the ``.ttf``.

RAQM / COMPLEX SCRIPT LIMITATION
---------------------------------
``PIL.features.check("raqm")`` is False in this environment — no complex text shaping. Latin,
CJK, and emoji measure correctly via real glyph advance widths. RTL scripts (Hebrew, Arabic) and
complex Indic scripts (Devanagari, Bengali, Tamil, …) would render with wrong ordering/shaping, so
:func:`render` scans for characters in those Unicode blocks and raises
:class:`UnshapeableScript` naming the offending text rather than shipping visibly broken captions.

DESIGN
------
Owned by the consolidated Creator Content OS PRD, §5.9 (finishing layer); the original
reasoning is in the archived "Video quality — the master PRD" (2026-08-15).

PRD-101 PI-R4.1 Batch 6.8: the pre-split ``captions.py`` monolith became this package;
every name it exposed is re-exported here, so ``from gtm_core.captions import X`` and
``gtm_core.captions.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import hashlib as hashlib
import json as json
from dataclasses import dataclass as dataclass
from dataclasses import replace as replace
from pathlib import Path as Path

from PIL import Image as Image
from PIL import ImageDraw as ImageDraw
from PIL import ImageFilter as ImageFilter
from PIL import ImageFont as ImageFont

from ..word_timing import WordTiming as WordTiming
from .color import _DARK_CANDIDATE_KEYS as _DARK_CANDIDATE_KEYS
from .color import _DARK_GLYPH_LUMA_THRESHOLD as _DARK_GLYPH_LUMA_THRESHOLD
from .color import _DARK_POLE_MAX_LUMA as _DARK_POLE_MAX_LUMA
from .color import _FALLBACK_DARK_GLYPH as _FALLBACK_DARK_GLYPH
from .color import _FALLBACK_LIGHT_GLYPH as _FALLBACK_LIGHT_GLYPH
from .color import _GLYPH_COLOR_TOLERANCE as _GLYPH_COLOR_TOLERANCE
from .color import _GLYPH_LUMA_FLOOR as _GLYPH_LUMA_FLOOR
from .color import _LIGHT_CANDIDATE_KEYS as _LIGHT_CANDIDATE_KEYS
from .color import _LIGHT_POLE_MIN_LUMA as _LIGHT_POLE_MIN_LUMA
from .color import SCRIM_ALPHA as SCRIM_ALPHA
from .color import _emphasis_rgba as _emphasis_rgba
from .color import _first_pole as _first_pole
from .color import _hex_to_rgba as _hex_to_rgba
from .color import _relative_luminance as _relative_luminance
from .color import _resolve_accent_rgba as _resolve_accent_rgba
from .color import _resolve_glyph_rgba as _resolve_glyph_rgba
from .color import backdrop_luma as backdrop_luma
from .color import contrast_against_backdrop as contrast_against_backdrop
from .fit import DoesNotFit as DoesNotFit
from .fit import _wrap_balanced as _wrap_balanced
from .fit import _wrap_greedy as _wrap_greedy
from .fit import fit as fit
from .fonts import _UNSHAPEABLE_RANGES as _UNSHAPEABLE_RANGES
from .fonts import FaceSet as FaceSet
from .fonts import FontMissing as FontMissing
from .fonts import UnshapeableScript as UnshapeableScript
from .fonts import _unshapeable_char as _unshapeable_char
from .fonts import load_face as load_face
from .fonts import load_faces as load_faces
from .geometry import _UPPER_PLACEMENT_PRESETS as _UPPER_PLACEMENT_PRESETS
from .geometry import BRAND_MAX_PX as BRAND_MAX_PX
from .geometry import CHARS_PER_LINE_MAX as CHARS_PER_LINE_MAX
from .geometry import CHARS_PER_LINE_MIN as CHARS_PER_LINE_MIN
from .geometry import DEFAULT_PLACEMENT as DEFAULT_PLACEMENT
from .geometry import ERROR_FLOOR_PX as ERROR_FLOOR_PX
from .geometry import LINE_SPACING as LINE_SPACING
from .geometry import MAX_CAPTION_LINES as MAX_CAPTION_LINES
from .geometry import PLACEMENTS as PLACEMENTS
from .geometry import SAFE_AREAS as SAFE_AREAS
from .geometry import SafeArea as SafeArea
from .geometry import _block_top as _block_top
from .geometry import _placement_height_budget as _placement_height_budget
from .geometry import _safe_box_px as _safe_box_px
from .geometry import caption_box_crop as caption_box_crop
from .geometry import face_band as face_band
from .geometry import overlaps_face_band as overlaps_face_band
from .geometry import resolve_placement as resolve_placement
from .geometry import upper_placement_fits as upper_placement_fits
from .render import RenderedScreen as RenderedScreen
from .render import _draw_line_with_emphasis as _draw_line_with_emphasis
from .render import overlay_filtergraph as overlay_filtergraph
from .render import render as render
from .render import sidecar_payload as sidecar_payload
from .render import write_sidecar as write_sidecar
from .screens import DEFAULT_DISCLOSURE_HOLD_S as DEFAULT_DISCLOSURE_HOLD_S
from .screens import Screen as Screen
from .screens import split_screens as split_screens
from .screens import split_screens_from_word_timings as split_screens_from_word_timings
from .screens import split_screens_segmented as split_screens_segmented
from .screens import with_disclosure as with_disclosure
