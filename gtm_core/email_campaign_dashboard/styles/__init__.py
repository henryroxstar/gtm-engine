"""Dashboard stylesheet — tenant palette tokens over the static CSS body.

PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``styles.py`` monolith became this package;
every name it exposed is re-exported here, so ``from ...styles import X`` and
``styles.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

from .render import _STATIC_STYLESHEET_BODY as _STATIC_STYLESHEET_BODY
from .render import STYLESHEET as STYLESHEET
from .render import render_stylesheet as render_stylesheet
