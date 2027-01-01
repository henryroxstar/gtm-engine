"""Drawing helpers for the compare-rows scene (split out of compare_rows.py for size)."""

from __future__ import annotations

from PIL import ImageDraw

from ...design_tokens import RADIUS, stroke_px
from ..base import SceneError
from ..draw import _dashed_rect, _lerp_color, _panel, _text_tracked, _text_w
from ..fit import _CITATION_MIN_H_FRAC, _fit_or_refuse


def _draw_compare_row(
    draw,
    probe,
    row,
    face,
    *,
    bx0,
    bx1,
    by0,
    by1,
    row_box_h,
    pad,
    h,
    lit,
    row_font,
    chip_font,
    surface_rgb,
    warn_rgb,
    good_rgb,
    accent_rgb,
    dim_rgb,
    text_rgb,
    canvas_rgb,
) -> None:
    if row.state == "gap":
        _dashed_rect(
            draw,
            (bx0, by0, bx1, by1),
            _lerp_color(surface_rgb, warn_rgb, 0.85 * lit),
            width=stroke_px("emphasis", h),
            dash=round(h * 0.013),
        )
        gf = _fit_or_refuse(
            probe,
            face,
            row.text,
            bx1 - bx0 - pad * 2,
            row_font.size,
            30,
            where="compare rows: gap row",
        )
        draw.text(
            (bx0 + pad, by0 + (row_box_h - gf.size) // 2),
            row.text,
            font=gf,
            fill=_lerp_color(surface_rgb, warn_rgb, lit),
        )
        return

    if row.state == "hot":
        draw.rounded_rectangle(
            (bx0, by0, bx1, by1),
            radius=round(h * RADIUS["xs"]),
            fill=_lerp_color(surface_rgb, accent_rgb, 0.20 * lit),
            outline=_lerp_color(surface_rgb, accent_rgb, 0.90 * lit),
            width=stroke_px("hairline", h),
        )

    tag_w = 0
    if row.tag:
        tw = _text_w(probe, row.tag, chip_font)
        tag_w = round(tw + pad * 1.4)
        tcol = warn_rgb if row.tag_kind == "deny" else good_rgb
        tx1 = bx1 - round(pad * 0.6)
        tx0 = tx1 - tag_w
        tag_h = round(h * 0.042)
        tag_y = by0 + (row_box_h - tag_h) // 2
        draw.rounded_rectangle(
            (tx0, tag_y, tx1, tag_y + tag_h),
            radius=round(h * RADIUS["xs"]),
            fill=(_lerp_color(surface_rgb, tcol, 0.90 * lit) if row.tag_kind == "deny" else None),
            outline=_lerp_color(surface_rgb, tcol, 0.90 * lit),
            width=stroke_px("hairline", h),
        )
        draw.text(
            (tx0 + round(pad * 0.7), tag_y + (tag_h - chip_font.size) // 2),
            row.tag,
            font=chip_font,
            fill=(canvas_rgb if row.tag_kind == "deny" else _lerp_color(surface_rgb, tcol, lit)),
        )

    base = {"dim": dim_rgb, "strike": dim_rgb}.get(row.state, text_rgb)
    avail = (bx1 - bx0) - pad * 2 - tag_w
    rf = _fit_or_refuse(
        probe,
        face,
        row.text,
        avail,
        row_font.size,
        round(h * 0.038),
        where="compare rows: row",
    )
    tx = bx0 + pad
    ty = by0 + (row_box_h - rf.size) // 2
    draw.text((tx, ty), row.text, font=rf, fill=_lerp_color(surface_rgb, base, lit))
    if row.state == "strike":
        sw = _text_w(probe, row.text, rf)
        sy = ty + round(rf.size * 0.56)
        draw.line(
            (tx, sy, tx + round(sw), sy),
            fill=_lerp_color(surface_rgb, dim_rgb, lit),
            width=stroke_px("emphasis", h),
        )


def _draw_compare_footer(
    draw,
    probe,
    spec,
    face,
    *,
    x0,
    inner,
    foot_top,
    foot_line,
    h,
    fa,
    f_dy,
    note_font,
    attr_font,
    canvas_rgb,
    text_rgb,
    dim_rgb,
) -> None:
    fy = foot_top + f_dy
    for note in spec.footnotes:
        nf = _fit_or_refuse(
            probe,
            face,
            note,
            inner,
            note_font.size,
            round(h * _CITATION_MIN_H_FRAC),
            where="compare rows: footnote",
        )
        draw.text((x0, fy), note, font=nf, fill=_lerp_color(canvas_rgb, text_rgb, 0.88 * fa))
        fy += foot_line
    if spec.attribution:
        # Fitted, not drawn raw: the shipped attribution was a fixed size and ran
        # off the right edge of the frame mid-word.
        af = _fit_or_refuse(
            probe,
            face,
            spec.attribution,
            inner,
            attr_font.size,
            # The attribution names the source of the quote above it — same class as
            # the quote, same floor. Truncating a citation to fit is the same defect
            # as editing one.
            round(h * _CITATION_MIN_H_FRAC),
            where="compare rows: attribution",
        )
        draw.text(
            (x0, fy),
            spec.attribution,
            font=af,
            fill=_lerp_color(canvas_rgb, dim_rgb, fa),
        )


def _check_compare_layout(spec, stack, band_h, foot_top, foot_line, h, area) -> None:
    # Two guards, because both of these failed silently on the shipped cut and neither is visible
    # in a probe — only in a frame.
    if stack > band_h:
        raise SceneError(
            f"{spec.prefix}: the panel stack is {stack / h:.3f}h but only {band_h / h:.3f}h is "
            f"clear above the caption band — drop a row or a caption rather than shrinking type"
        )
    foot_lines = len(spec.footnotes) + (1 if spec.attribution else 0)
    foot_bottom = foot_top + foot_line * foot_lines
    if spec.footnotes and foot_bottom > h - round(h * area.bottom):
        raise SceneError(
            f"{spec.prefix}: the citation footer needs {foot_lines} lines ending at "
            f"{foot_bottom / h:.3f}h, past the safe-area floor at "
            f"{1 - area.bottom:.3f}h — quote fewer fragments"
        )


def _draw_panel_header(
    img,
    draw,
    panel,
    *,
    x0,
    x1,
    pad,
    pad_y,
    panel_y,
    ph,
    label_font,
    chip_font,
    probe,
    h,
    arrive,
    palette,
    canvas_rgb,
    dim_rgb,
    accent_rgb,
    pi,
):
    # The BOTTOM panel is the one being argued for on every one of these cards — it
    # is the answer to the top panel's problem. Marking it active (edge + bloom)
    # states that in the design instead of leaving two identical rectangles for the
    # viewer to tell apart by reading them. Two same-weight stacked panels was the
    # "identical card grid" failure, and the reason these read as undesigned.
    _panel(img, (x0, panel_y, x1, panel_y + ph), palette, alpha=arrive, active=(pi == 1))
    draw = ImageDraw.Draw(img)
    _text_tracked(
        draw,
        (x0 + pad, panel_y + pad_y),
        panel.label,
        label_font,
        _lerp_color(canvas_rgb, dim_rgb, arrive),
    )
    if panel.chip:
        cw = _text_w(probe, panel.chip, chip_font)
        cx1 = x1 - pad
        cx0 = round(cx1 - cw - pad)
        draw.rounded_rectangle(
            (cx0, panel_y + pad_y - 4, cx1, panel_y + pad_y + round(h * 0.040)),
            radius=round(h * RADIUS["xs"]),
            fill=_lerp_color(canvas_rgb, accent_rgb, 0.85 * arrive),
        )
        draw.text(
            (cx0 + pad // 2, panel_y + pad_y + 2),
            panel.chip,
            font=chip_font,
            fill=canvas_rgb,
        )
    return draw
