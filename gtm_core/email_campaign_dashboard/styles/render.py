"""Stylesheet rendering: tenant palette tokens merged into the static dashboard CSS.

Split from email_campaign_dashboard/styles.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from typing import Any

from .css_bottom import _CSS_BODY_BOTTOM
from .css_top import _CSS_BODY_TOP

__all__ = ["render_stylesheet", "_STATIC_STYLESHEET_BODY", "STYLESHEET"]

# The pre-split single CSS literal, carried byte-identically in two halves.
_STATIC_STYLESHEET_BODY = _CSS_BODY_TOP + _CSS_BODY_BOTTOM


def render_stylesheet(palette: dict[str, Any] | None = None) -> str:
    """Build the stylesheet string, merging tenant brandkit palette tokens into :root."""
    pal = palette or {}
    bg = pal.get("canvas") or "#020617"
    panel = pal.get("surface") or "#0F172A"
    line = "rgba(255, 255, 255, 0.06)"
    ink = pal.get("ink") or "#F8FAFC"
    primary = pal.get("primary") or "#3464FD"
    accent = pal.get("accent") or "#72F5FA"

    root_css = f"""
/* PS20 P1.5 / PRD-041 Next Frontier UI: every colour on this page is a token defined here,
   and nowhere else. Deep canvas {bg}, surface {panel}, accents {primary} and {accent}.
   A warn or risk element names why: data-warn / data-risk, from config.WARN_REASONS /
   RISK_REASONS. Everything else is neutral. */
:root {{ --bg:{bg}; --panel:{panel}; --line:{line}; --ink:{ink}; --muted:#94A3B8;
        --accent:{primary}; --ok:#10B94E; --warn:#F5AB0B; --risk:#EF4444;
        --ok-bg:rgba(16,185,78,.15); --ok-line:rgba(16,185,78,.4);
        --warn-bg:rgba(245,171,11,.15); --warn-line:rgba(245,171,11,.5);
        --warn-wash:rgba(245,171,11,.06); --risk-bg:rgba(239,68,68,.15);
        --pill-bg:rgba(148,163,184,.15); --wash:rgba(255,255,255,.05);
        --bar-b:{primary}; --bar-c:{accent}; --teal:{accent};
        --panel-glass:rgba(15,23,42,.75);
        --glow-blue:rgba(52,100,253,.35); --glow-teal:rgba(114,245,250,.35); }}
"""
    return root_css + _STATIC_STYLESHEET_BODY


STYLESHEET: str = render_stylesheet()
