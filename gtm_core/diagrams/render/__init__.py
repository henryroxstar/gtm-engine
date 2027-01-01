"""Native editorial SVG and HTML diagram renderer.

Implements the diagram design system:
- Strict XML and HTML escaping for untrusted labels (injection defense)
- Dynamic brand token resolution from BRAND.toml / brandkit
- 4px grid enforcement and r=8 orthogonal connectors
- Accessible SVG contract (role="img", aria-labelledby, prefixed IDs)


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``render.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.diagrams.render import X``
and ``gtm_core.diagrams.render.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import math as math
import re as re

# saxutils.escape() only escapes text for output; it never parses XML, so there is no
# XXE/entity-expansion surface for defusedxml to close.
import xml.sax.saxutils as saxutils  # nosec B406  # nosemgrep: use-defused-xml
from pathlib import Path as Path

from .. import animation_ready as _ar
from ..animation_ready import DiagramValidationError as DiagramValidationError
from ..animation_ready import Paint as Paint
from ..animation_ready import paint as paint
from ..animation_ready import role as role
from ..ir import DiagramEdge as DiagramEdge
from ..ir import DiagramGroup as DiagramGroup
from ..ir import DiagramIR as DiagramIR
from ..ir import DiagramNode as DiagramNode
from .html import render_html as render_html
from .layout import _NODE_KIND_STYLES as _NODE_KIND_STYLES
from .layout import _compute_edge_endpoints as _compute_edge_endpoints
from .layout import _compute_orthogonal_elbow as _compute_orthogonal_elbow
from .layout import _get_node_colors as _get_node_colors
from .layout import _layout_nodes_4px_grid as _layout_nodes_4px_grid
from .svg import _render_svg_edges as _render_svg_edges
from .svg import _render_svg_groups as _render_svg_groups
from .svg import _render_svg_nodes as _render_svg_nodes
from .svg import render_svg as render_svg
from .theme import _DEFAULT_THEME as _DEFAULT_THEME
from .theme import _SAFE_CSS_COLOR_RE as _SAFE_CSS_COLOR_RE
from .theme import _apply_diagram_palette as _apply_diagram_palette
from .theme import _escape as _escape
from .theme import _is_dark_hex as _is_dark_hex
from .theme import _load_diagram_kit_dict as _load_diagram_kit_dict
from .theme import _safe_color as _safe_color
from .theme import resolve_diagram_theme as resolve_diagram_theme

# saxutils.escape() only escapes text for output; it never parses XML, so there is no
# XXE/entity-expansion surface for defusedxml to close.
__all__ = ["DiagramValidationError", "render_html", "render_svg", "resolve_diagram_theme"]
