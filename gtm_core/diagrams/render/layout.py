"""Diagram layout: 4px grid snapping, orthogonal elbows, node colors, edge endpoints.

Split from render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from ..ir import DiagramEdge, DiagramNode
from .theme import _is_dark_hex

__all__ = [
    "_layout_nodes_4px_grid",
    "_compute_orthogonal_elbow",
    "_NODE_KIND_STYLES",
    "_get_node_colors",
    "_compute_edge_endpoints",
]


def _layout_nodes_4px_grid(
    nodes: list[DiagramNode], edges: list[DiagramEdge], direction: str
) -> None:
    """Ensure all nodes have positions and dimensions aligned to the 4px grid."""
    has_pos = any(n.x != 0.0 or n.y != 0.0 for n in nodes)
    if not has_pos:
        # Topological / sequential layer layout
        is_horizontal = direction.upper() in ("LR", "RL")
        start_x = 40.0
        start_y = 60.0
        gap_x = 64.0
        gap_y = 48.0
        w = 140.0
        h = 80.0

        for i, node in enumerate(nodes):
            node.width = w
            node.height = h
            if is_horizontal:
                node.x = start_x + i * (w + gap_x)
                node.y = start_y + ((i % 2) * 80.0)
            else:
                node.x = start_x + ((i % 2) * 100.0)
                node.y = start_y + i * (h + gap_y)

    for n in nodes:
        n.x = float(int(round(n.x / 4.0)) * 4)
        n.y = float(int(round(n.y / 4.0)) * 4)
        n.width = float(max(80, int(round(n.width / 4.0)) * 4))
        n.height = float(max(48, int(round(n.height / 4.0)) * 4))


def _compute_orthogonal_elbow(x1: float, y1: float, x2: float, y2: float, r: float = 8.0) -> str:
    """Compute an orthogonal right-angle elbow path with quarter-arc corners (radius r)."""
    if abs(x1 - x2) < 1.0 or abs(y1 - y2) < 1.0:
        return f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"

    mid_x = float(int(round(((x1 + x2) / 2.0) / 4.0)) * 4)
    dy = y2 - y1
    dx1 = mid_x - x1
    dx2 = x2 - mid_x

    sign_x1 = 1.0 if dx1 > 0 else -1.0
    sign_x2 = 1.0 if dx2 > 0 else -1.0
    sign_y = 1.0 if dy > 0 else -1.0

    actual_r = min(r, abs(dx1) / 2.0, abs(dx2) / 2.0, abs(dy) / 2.0)
    if actual_r < 1.0:
        return (
            f"M {x1:.1f} {y1:.1f} L {mid_x:.1f} {y1:.1f} L {mid_x:.1f} {y2:.1f} L {x2:.1f} {y2:.1f}"
        )
    r_str = "8" if abs(actual_r - 8.0) < 0.01 else f"{actual_r:.1f}"

    # First turn at (mid_x, y1), turn towards y2
    turn1_x = mid_x - (sign_x1 * actual_r)
    sweep1 = 1 if (sign_x1 * sign_y > 0) else 0

    # Second turn at (mid_x, y2), turn towards x2
    turn2_y = y2 - (sign_y * actual_r)
    sweep2 = 0 if (sign_x2 * sign_y > 0) else 1

    return (
        f"M {x1:.1f} {y1:.1f} "
        f"L {turn1_x:.1f} {y1:.1f} "
        f"A {r_str} {r_str} 0 0 {sweep1} {mid_x:.1f} {(y1 + sign_y * actual_r):.1f} "
        f"L {mid_x:.1f} {turn2_y:.1f} "
        f"A {r_str} {r_str} 0 0 {sweep2} {(mid_x + sign_x2 * actual_r):.1f} {y2:.1f} "
        f"L {x2:.1f} {y2:.1f}"
    )


_NODE_KIND_STYLES: dict[str, tuple[str, str, str, str, str, str]] = {
    "external": ("#F0F9FF", "#0284C7", "rgba(2, 132, 199, 0.12)", "#0284C7", "#0369A1", "#0C4A6E"),
    "client": ("#F0F9FF", "#0284C7", "rgba(2, 132, 199, 0.12)", "#0284C7", "#0369A1", "#0C4A6E"),
    "stream": ("#F5F3FF", "#7C3AED", "rgba(124, 58, 237, 0.12)", "#7C3AED", "#6D28D9", "#4C1D95"),
    "security": ("#F5F3FF", "#7C3AED", "rgba(124, 58, 237, 0.12)", "#7C3AED", "#6D28D9", "#4C1D95"),
    "datastore": ("#FFFBEB", "#D97706", "rgba(217, 119, 6, 0.12)", "#D97706", "#B45309", "#78350F"),
    "store": ("#FFFBEB", "#D97706", "rgba(217, 119, 6, 0.12)", "#D97706", "#B45309", "#78350F"),
    "target": ("#FFFBEB", "#D97706", "rgba(217, 119, 6, 0.12)", "#D97706", "#B45309", "#78350F"),
    "model": ("#ECFDF5", "#059669", "rgba(5, 150, 105, 0.12)", "#059669", "#047857", "#064E3B"),
    "ai": ("#ECFDF5", "#059669", "rgba(5, 150, 105, 0.12)", "#059669", "#047857", "#064E3B"),
    "gateway": ("#EFF6FF", "#2563EB", "rgba(37, 99, 235, 0.12)", "#2563EB", "#1D4ED8", "#1E3A8A"),
    "surface": ("#EFF6FF", "#2563EB", "rgba(37, 99, 235, 0.12)", "#2563EB", "#1D4ED8", "#1E3A8A"),
    "step": ("#EFF6FF", "#2563EB", "rgba(37, 99, 235, 0.12)", "#2563EB", "#1D4ED8", "#1E3A8A"),
}


def _get_node_colors(
    node: DiagramNode, theme: dict[str, str]
) -> tuple[str, str, str, str, str, str]:
    is_dark = _is_dark_hex(theme.get("paper", "#f5f5f5"))
    primary = theme.get("primary", "#3464FD")
    accent = theme.get("accent", "#72F5FA")
    ink = theme.get("ink", "#F4F6FB" if is_dark else "#0F172A")
    surface = theme.get("surface", "#0A182A" if is_dark else "#FFFFFF")

    if is_dark:
        if node.kind == "focal":
            return (
                "#0E223B",
                primary,
                "rgba(52, 100, 253, 0.18)",
                accent,
                accent,
                ink,
            )
        dark_styles: dict[str, tuple[str, str, str, str, str, str]] = {
            "external": (surface, "#38BDF8", "rgba(56, 189, 248, 0.14)", "#38BDF8", accent, ink),
            "client": (surface, "#38BDF8", "rgba(56, 189, 248, 0.14)", "#38BDF8", accent, ink),
            "stream": (surface, "#AE44D5", "rgba(174, 68, 213, 0.16)", "#AE44D5", "#E9D5FF", ink),
            "security": (surface, "#AE44D5", "rgba(174, 68, 213, 0.16)", "#AE44D5", "#E9D5FF", ink),
            "datastore": (surface, "#FF9C09", "rgba(255, 156, 9, 0.15)", "#FF9C09", "#FDE68A", ink),
            "store": (surface, "#FF9C09", "rgba(255, 156, 9, 0.15)", "#FF9C09", "#FDE68A", ink),
            "target": (surface, "#FF9C09", "rgba(255, 156, 9, 0.15)", "#FF9C09", "#FDE68A", ink),
            "model": (surface, "#1FD8A4", "rgba(31, 216, 164, 0.15)", "#1FD8A4", "#6EE7B7", ink),
            "ai": (surface, "#1FD8A4", "rgba(31, 216, 164, 0.15)", "#1FD8A4", "#6EE7B7", ink),
            "gateway": (surface, primary, "rgba(52, 100, 253, 0.16)", primary, accent, ink),
            "surface": (surface, primary, "rgba(52, 100, 253, 0.16)", primary, accent, ink),
            "step": (surface, primary, "rgba(52, 100, 253, 0.16)", primary, accent, ink),
        }
        if node.kind in dark_styles:
            return dark_styles[node.kind]
        return (surface, theme.get("rule", "#1B2A3E"), "transparent", ink, ink, ink)

    if node.kind == "focal":
        return (
            "rgba(52, 100, 253, 0.05)",
            primary,
            "rgba(52, 100, 253, 0.12)",
            primary,
            primary,
            ink,
        )
    if node.kind in _NODE_KIND_STYLES:
        return _NODE_KIND_STYLES[node.kind]
    return (surface, ink, "transparent", ink, ink, ink)


def _compute_edge_endpoints(
    src: DiagramNode, tgt: DiagramNode, edge: DiagramEdge
) -> tuple[float, float, float, float]:
    src_port = getattr(edge, "attach_source", "right") or "right"
    tgt_port = getattr(edge, "attach_target", "left") or "left"

    if src_port == "bottom":
        x1, y1 = src.x + (src.width / 2.0), src.y + src.height
    elif src_port == "top":
        x1, y1 = src.x + (src.width / 2.0), src.y
    elif src_port == "left":
        x1, y1 = src.x, src.y + (src.height / 2.0)
    else:
        x1, y1 = src.x + src.width, src.y + (src.height / 2.0)

    if tgt_port == "top":
        x2, y2 = tgt.x + (tgt.width / 2.0), tgt.y
    elif tgt_port == "bottom":
        x2, y2 = tgt.x + (tgt.width / 2.0), tgt.y + tgt.height
    elif tgt_port == "right":
        x2, y2 = tgt.x + tgt.width, tgt.y + (tgt.height / 2.0)
    else:
        x2, y2 = tgt.x, tgt.y + (tgt.height / 2.0)

    return x1, y1, x2, y2
