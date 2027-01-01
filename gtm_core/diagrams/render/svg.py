"""SVG rendering of diagram groups, edges and nodes.

Split from render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from .. import animation_ready as _ar
from ..animation_ready import Paint, paint, role
from ..ir import DiagramEdge, DiagramGroup, DiagramIR, DiagramNode
from .layout import (
    _compute_edge_endpoints,
    _compute_orthogonal_elbow,
    _get_node_colors,
    _layout_nodes_4px_grid,
)
from .theme import _escape, resolve_diagram_theme

__all__ = [
    "_render_svg_groups",
    "_render_svg_edges",
    "_render_svg_nodes",
    "render_svg",
]


def _render_svg_groups(
    groups: list[DiagramGroup], theme: dict[str, str], *, ready: bool = False
) -> list[str]:
    out: list[str] = []
    for grp in groups:
        parts: list[str] = []
        gx = float(int(round(grp.x / 4.0)) * 4)
        gy = float(int(round(grp.y / 4.0)) * 4)
        gw = float(max(100, int(round(grp.width / 4.0)) * 4))
        gh = float(max(60, int(round(grp.height / 4.0)) * 4))

        grp_stroke, grp_fill, grp_surface = (
            _ar.group_paints()
            if ready
            else (theme.get("primary", "#3464FD"), "rgba(52, 100, 253, 0.03)", theme["surface"])
        )

        # In animation_ready output the id moves from the rect to the wrapping <g>.
        id_attr = "" if ready else f'data-group-id="{_escape(grp.id)}" '
        parts.append(
            f'  <rect {id_attr}x="{gx:.1f}" y="{gy:.1f}" '
            f'width="{gw:.1f}" height="{gh:.1f}" rx="12" '
            f"{paint(('fill', grp_fill), ('stroke', grp_stroke))} "
            f'stroke-width="1.5" stroke-dasharray="6,4"/>'
        )

        if grp.label:
            escaped_grp_label = _escape(grp.label.upper())
            lbl_w = max(80.0, len(grp.label.strip()) * 6.6 + 24.0)
            lbl_h = 20.0
            lbl_x = gx + 16.0
            lbl_y = gy - 10.0 if gy >= 10 else gy + 6.0

            parts.append(
                f'  <rect x="{lbl_x:.1f}" y="{lbl_y:.1f}" width="{lbl_w:.1f}" height="{lbl_h:.1f}" rx="4" '
                f'{paint(("fill", grp_surface), ("stroke", grp_stroke))} stroke-width="1.2"/>'
            )
            parts.append(
                f'  <text x="{(lbl_x + lbl_w / 2.0):.1f}" y="{(lbl_y + 13.5):.1f}" '
                f"{paint(('fill', grp_stroke))} "
                f'font-size="8.5" font-weight="700" font-family="{theme["font_mono"]}" '
                f'text-anchor="middle" letter-spacing="0.08em">{escaped_grp_label}</text>'
            )
        out.extend(_ar.wrap(parts, "data-group-id", _escape(grp.id), ready))
    return out


def _render_svg_edges(
    edges: list[DiagramEdge],
    node_map: dict[str, DiagramNode],
    theme: dict[str, str],
    *,
    ready: bool = False,
) -> list[str]:
    out: list[str] = []
    for edge in edges:
        parts: list[str] = []
        src = node_map.get(edge.source)
        tgt = node_map.get(edge.target)
        if not src or not tgt:
            continue

        x1, y1, x2, y2 = _compute_edge_endpoints(src, tgt, edge)
        path_d = _compute_orthogonal_elbow(x1, y1, x2, y2, r=8.0)
        marker = (
            "url(#arrow-accent)"
            if edge.kind == "accent"
            else ("url(#arrow-primary)" if edge.kind == "primary" else "url(#arrow)")
        )
        stroke_color: str | Paint = (
            theme["accent"]
            if edge.kind == "accent"
            else (theme.get("primary", "#3464FD") if edge.kind == "primary" else theme["muted"])
        )
        lbl_fill, lbl_stroke, lbl_text = theme["surface"], theme["rule"], theme["ink"]
        if ready:
            stroke_color, lbl_fill, lbl_stroke, lbl_text = _ar.edge_paints(edge.kind)

        # In animation_ready output the edge key moves from the path to the wrapping <g>.
        edge_attr = "" if ready else f'data-edge="{_escape(edge.source)}->{_escape(edge.target)}" '
        parts.append(
            f'  <path d="{path_d}" {edge_attr}'
            f"{paint(('fill', 'none'), ('stroke', stroke_color))} "
            f'stroke-width="1.5" marker-end="{marker}"/>'
        )

        if edge.label:
            mid_x = (x1 + x2) / 2.0
            mid_y = (y1 + y2) / 2.0
            clean_edge_label = edge.label.replace("\r", "").replace("\n", " ")
            escaped_edge_label = _escape(clean_edge_label)
            lbl_w = max(40.0, len(clean_edge_label) * 6.6 + 16.0)
            lbl_h = 16.0
            rect_y = mid_y - (lbl_h / 2.0)
            text_y = mid_y + 3.5

            parts.append(
                f'  <rect x="{mid_x - (lbl_w / 2.0):.1f}" y="{rect_y:.1f}" '
                f'width="{lbl_w:.1f}" height="{lbl_h:.1f}" rx="3" '
                f'{paint(("fill", lbl_fill), ("stroke", lbl_stroke))} stroke-width="0.8"/>'
            )
            parts.append(
                f'  <text x="{mid_x:.1f}" y="{text_y:.1f}" {paint(("fill", lbl_text))} '
                f'font-size="8" font-weight="500" font-family="{theme["font_mono"]}" text-anchor="middle" '
                f'letter-spacing="0.04em">{escaped_edge_label}</text>'
            )
        out.extend(_ar.wrap(parts, "data-edge", _escape(f"{edge.source}->{edge.target}"), ready))
    return out


def _render_svg_nodes(
    nodes: list[DiagramNode], theme: dict[str, str], *, ready: bool = False
) -> list[str]:
    out: list[str] = []
    for node in nodes:
        parts: list[str] = []
        escaped_label = _escape(node.label)
        escaped_sublabel = _escape(node.sublabel)
        colors: tuple[str | Paint, ...] = (
            _ar.node_paints(node) if ready else _get_node_colors(node, theme)
        )
        fill_color, stroke_color, chip_bg, chip_stroke, chip_text, text_color = colors
        sub_color: str | Paint = role("muted") if ready else theme["muted"]

        # 1. Base styled box (in animation_ready output the id moves to the wrapping <g>)
        id_attr = "" if ready else f'data-node-id="{_escape(node.id)}" '
        parts.append(
            f'  <rect {id_attr}x="{node.x:.1f}" y="{node.y:.1f}" '
            f'width="{node.width:.1f}" height="{node.height:.1f}" rx="8" '
            f'{paint(("fill", fill_color), ("stroke", stroke_color))} stroke-width="1.4"/>'
        )

        # 2. Tag chip
        has_chip = node.kind not in ("step", "") and node.height >= 56
        if has_chip:
            tag_text = _escape(node.kind.upper())
            chip_w = max(34.0, len(tag_text) * 5.5 + 10.0)
            parts.append(
                f'  <rect x="{(node.x + 10.0):.1f}" y="{(node.y + 8.0):.1f}" width="{chip_w:.1f}" height="13" rx="3" '
                f'{paint(("fill", chip_bg), ("stroke", chip_stroke))} stroke-width="0.8"/>'
            )
            parts.append(
                f'  <text x="{(node.x + 10.0 + chip_w / 2.0):.1f}" y="{(node.y + 17.5):.1f}" '
                f"{paint(('fill', chip_text))} "
                f'font-size="7" font-weight="600" font-family="{theme["font_mono"]}" text-anchor="middle" '
                f'letter-spacing="0.08em">{tag_text}</text>'
            )

        # 3. Label text
        cx = node.x + (node.width / 2.0)
        cy = node.y + (node.height / 2.0)
        label_y = (
            (cy + 2.0 if not node.sublabel else cy - 1.0)
            if has_chip
            else (cy + 3.0 if not node.sublabel else cy - 4.0)
        )
        sub_y = (cy + 14.0) if has_chip else (cy + 11.0)

        parts.append(
            f'  <text x="{cx:.1f}" y="{label_y:.1f}" {paint(("fill", text_color))} '
            f'font-size="11.5" font-weight="600" font-family="{theme["font_sans"]}" '
            f'text-anchor="middle">{escaped_label}</text>'
        )

        # 4. Sublabel text
        if node.sublabel:
            parts.append(
                f'  <text x="{cx:.1f}" y="{sub_y:.1f}" {paint(("fill", sub_color))} '
                f'font-size="8.5" font-family="{theme["font_mono"]}" '
                f'text-anchor="middle">{escaped_sublabel}</text>'
            )
        out.extend(_ar.wrap(parts, "data-node-id", _escape(node.id), ready))
    return out


def render_svg(
    ir: DiagramIR,
    profiles_root: Path | None = None,
    profile: str | None = None,
    product: str | None = None,
    *,
    animation_ready: bool = False,
) -> str:
    """Render a DiagramIR into an accessible, publication-grade SVG.

    ``animation_ready=True``: see the contract in ``gtm_core.diagrams.animation_ready``.
    """
    ready = animation_ready
    if ready:
        ir = _ar.prepare(ir)
    raw_theme = resolve_diagram_theme(profiles_root, profile, product)
    theme = {k: _escape(v) for k, v in raw_theme.items()}
    safe_slug = re.sub(r"[^a-zA-Z0-9_\-]+", "-", ir.slug or "diagram").strip("-") or "diagram"
    nodes = list(ir.nodes)
    edges = list(ir.edges)

    _layout_nodes_4px_grid(nodes, edges, ir.direction)

    # Calculate bounding box (including groups)
    group_max_x = [g.x + g.width for g in ir.groups] if ir.groups else []
    group_max_y = [g.y + g.height for g in ir.groups] if ir.groups else []
    max_x = max([n.x + n.width for n in nodes] + group_max_x + [800.0])
    max_y = max([n.y + n.height for n in nodes] + group_max_y + [400.0])
    vb_w = int(math.ceil((max_x + 60.0) / 4.0) * 4)
    vb_h = int(math.ceil((max_y + 80.0) / 4.0) * 4)

    node_map = {n.id: n for n in nodes}

    title_id = f"{safe_slug}-title"
    desc_id = f"{safe_slug}-desc"
    escaped_title = _escape(re.sub(r"[\[\]]", "", ir.title))
    escaped_desc = _escape(ir.description)

    if ready:
        root_open = _ar.svg_open(vb_w, vb_h, title_id, desc_id)
        m_muted, m_accent, m_primary, m_link, bg = _ar.header_fills()
    else:
        root_open = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb_w} {vb_h}" '
            f'role="img" aria-labelledby="{title_id} {desc_id}">'
        )
        m_muted = f'fill="{theme["muted"]}"'
        m_accent = f'fill="{theme["accent"]}"'
        m_primary = f'fill="{theme.get("primary", "#3464FD")}"'
        m_link = f'fill="{theme["link"]}"'
        bg = f'fill="{theme["paper"]}"'

    svg_parts: list[str] = [
        root_open,
        f'  <title id="{title_id}">{escaped_title}</title>',
        f'  <desc id="{desc_id}">{escaped_desc}</desc>',
        "  <defs>",
        '    <marker id="arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">',
        f'      <polygon points="0 0, 8 3, 0 6" {m_muted}/>',
        "    </marker>",
        '    <marker id="arrow-accent" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">',
        f'      <polygon points="0 0, 8 3, 0 6" {m_accent}/>',
        "    </marker>",
        '    <marker id="arrow-primary" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">',
        f'      <polygon points="0 0, 8 3, 0 6" {m_primary}/>',
        "    </marker>",
        '    <marker id="arrow-link" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">',
        f'      <polygon points="0 0, 8 3, 0 6" {m_link}/>',
        "    </marker>",
        "  </defs>",
        f'  <rect width="100%" height="100%" {bg}/>',
    ]

    svg_parts.extend(_render_svg_groups(ir.groups, theme, ready=ready))
    svg_parts.extend(_render_svg_edges(edges, node_map, theme, ready=ready))
    svg_parts.extend(_render_svg_nodes(nodes, theme, ready=ready))
    svg_parts.append("</svg>")
    return "\n".join(svg_parts)
