"""HTML/CSS Grid & SVG Artboard Generator for the Composable Visual Engine (CVE).

PRD-101 PI-R4.1 Batch 6.7: the pre-split ``render_html.py`` monolith became this package;
every name it defined is re-exported here, so ``from gtm_core.visuals.render_html import X`` is unchanged.
"""

from __future__ import annotations

from .builder import HTMLArtboardBuilder as HTMLArtboardBuilder
from .document_body import _render_body as _render_body
from .document_head import _render_head as _render_head
from .text import _format_editorial_text as _format_editorial_text
from .text import sanitize_text as sanitize_text

__all__ = [
    "HTMLArtboardBuilder",
    "sanitize_text",
    "_format_editorial_text",
    "_render_head",
    "_render_body",
]
