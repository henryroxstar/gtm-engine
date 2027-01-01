"""Text sanitization helpers for the CVE HTML artboard (split from render_html.py, verbatim)."""

from __future__ import annotations

import html
import re

__all__ = [
    "sanitize_text",
    "_format_editorial_text",
]


def sanitize_text(text: str) -> str:
    """Strip XML 1.0 disallowed control characters and escape HTML entities."""
    if not text:
        return ""
    # Strip XML 1.0 disallowed control characters
    cleaned = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", text)
    return html.escape(cleaned, quote=True)


def _format_editorial_text(text: str) -> str:
    """Sanitize text and normalize ASCII arrow/comparison sequences into editorial glyphs."""
    escaped = sanitize_text(text)
    if not escaped:
        return ""
    escaped = re.sub(r"(?<!<!)-&gt;", "→", escaped)
    escaped = re.sub(r"&gt;=(?=\d)", "≥", escaped)
    escaped = re.sub(r"&lt;=(?=\d)", "≤", escaped)
    escaped = escaped.replace("!=", "≠")
    escaped = re.sub(r"\[([^\]\n]+)\]", r'<span class="cve-accent-gradient">\1</span>', escaped)
    return escaped
