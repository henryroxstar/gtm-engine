"""Drawing helpers for the caller-record scene (split out of caller_record.py for size).

Pure motion: same pixels, same phase windows — the render loop delegates the field, the
systems row, the header badge, and the identity line to these helpers.
"""

from __future__ import annotations

from PIL import ImageDraw

from ...design_tokens import RADIUS, stroke_px
from ..draw import (
    _arrive,
    _ease_in_out,
    _entrance,
    _glow,
    _lerp_color,
    _text_tracked,
    _text_w,
    _window,
)

# Phase windows over the shot's global progress t in [0, 1].
READ_START, READ_SPAN = 0.03, 0.28  # systems light in sequence across this band
STRIKE_START, STRIKE_END = 0.30, 0.44
TYPE_START, TYPE_END = 0.40, 0.76
WROTE_START, WROTE_END = 0.54, 0.66
ASK_START, ASK_END = 0.68, 0.90


def _draw_record_field(
    draw,
    spec,
    x0,
    card_t,
    dy_label,
    dy_old,
    dy_new,
    h,
    t,
    label_font,
    old_font,
    new_font,
    dim_rgb,
    text_rgb,
    accent_rgb,
) -> None:
    # ── the field: the one thing that changes, and the largest thing in frame ───────────
    _text_tracked(draw, (x0, card_t + dy_label), spec.field_label, label_font, dim_rgb)

    y = card_t + dy_old
    if spec.old_value:
        draw.text((x0, y), spec.old_value, font=old_font, fill=dim_rgb)
        strike = _ease_in_out(_window(t, STRIKE_START, STRIKE_END))
        if strike > 0:
            ow = _text_w(draw, spec.old_value, old_font)
            sy = y + round(h * 0.034)
            draw.line(
                (x0, sy, x0 + round(ow * strike), sy),
                fill=dim_rgb,
                width=stroke_px("heavy", h),
            )

    y = card_t + dy_new
    type_t = _ease_in_out(_window(t, TYPE_START, TYPE_END))
    shown = spec.new_value[: round(len(spec.new_value) * type_t)]
    dot_r = round(h * 0.012)
    if type_t > 0:
        cy = y + round(h * 0.044)
        draw.ellipse((x0, cy - dot_r, x0 + 2 * dot_r, cy + dot_r), fill=accent_rgb)
    tx = x0 + round(h * 0.048)
    if shown:
        draw.text((tx, y), shown, font=new_font, fill=text_rgb)
    # A caret only while the value is still arriving — a blinking caret on a settled field
    # reads as a form waiting for input, which is the opposite of what this shot says.
    if 0 < type_t < 1:
        cx = tx + round(_text_w(draw, shown, new_font)) + round(h * 0.008)
        draw.rectangle(
            (cx, y + round(h * 0.010), cx + round(h * 0.008), y + round(h * 0.076)),
            fill=accent_rgb,
        )


def _draw_systems_row(
    img,
    draw,
    spec,
    x0,
    box_w,
    sys_gap,
    n_sys,
    sys_h,
    sys_y,
    value_bottom,
    h,
    motion,
    duration_s,
    t,
    wrote_t,
    held,
    canvas_rgb,
    text_rgb,
    dim_rgb,
    accent_rgb,
    sys_font,
    note_font,
):
    # ── the systems of record, beneath: how many places this one answer touched ─────────
    unlit_edge = _lerp_color(canvas_rgb, text_rgb, 0.16)
    for idx, (name, note) in enumerate(spec.systems):
        bx = x0 + idx * (box_w + sys_gap)
        # Staggered so the reads are sequential, not simultaneous: an agent that touched three
        # systems did so one after another, and the beat is how MANY, not how fast.
        share = READ_SPAN / max(1, n_sys)
        # A system box is a sibling arriving inside a card that is already on screen, so it
        # takes `scale_in` from the ported vocabulary rather than the panel's `fade_up`. The
        # authored READ cadence still says WHEN — the tempo only says how it arrives.
        lit, sys_dy = _arrive(
            _entrance(
                idx,
                motion=motion,
                duration_s=duration_s,
                h=h,
                start=READ_START + idx * share,
                cls="scale_in",
            ),
            t,
        )
        if held:
            lit, sys_dy = 0.0, 0
        is_target = idx == spec.wrote_index
        target_t = wrote_t if is_target else 0.0

        # A reach DOWN from the field to each system, drawn as that system is read. Without it
        # the first half of the shot is a static card with a badge changing in the corner —
        # and the whitespace it crosses is the frame's emptiest region, so the one element
        # that carries meaning through the dead zone is also the one that fills it.
        if lit > 0:
            lx = bx + box_w // 2
            y_from = value_bottom
            y_to = sys_y
            draw.line(
                (lx, y_from, lx, y_from + round((y_to - y_from) * lit)),
                fill=_lerp_color(canvas_rgb, accent_rgb, 0.30 + 0.70 * lit),
                width=stroke_px("emphasis", h),
            )

        edge = _lerp_color(unlit_edge, accent_rgb, lit)
        fill = _lerp_color(canvas_rgb, accent_rgb, 0.22 * lit)
        if target_t > 0:
            edge = _lerp_color(edge, text_rgb, target_t)
            fill = _lerp_color(fill, text_rgb, 0.14 * target_t)
        # The system being read is the live element, so it — and only it — blooms, UNDER its
        # own box. Applied per-lit-box rather than to the row, which is what keeps the accent
        # meaning "this one" instead of decorating every panel equally.
        if max(lit, target_t) > 0.5:
            _glow(
                img,
                (bx, sys_y + sys_dy, bx + box_w, sys_y + sys_dy + sys_h),
                accent_rgb,
                strength=0.22 * max(lit, target_t),
                spread=0.018,
            )
            draw = ImageDraw.Draw(img)
        draw.rounded_rectangle(
            (bx, sys_y + sys_dy, bx + box_w, sys_y + sys_dy + sys_h),
            radius=round(h * RADIUS["sm"]),
            fill=fill,
            outline=edge,
            width=(stroke_px("emphasis", h) if max(lit, target_t) > 0.5 else stroke_px("rule", h)),
        )
        _text_tracked(
            draw,
            (bx + round(h * 0.022), sys_y + sys_dy + round(h * 0.020)),
            name,
            sys_font,
            _lerp_color(dim_rgb, text_rgb, max(lit, target_t)),
        )
        if note:
            draw.text(
                (bx + round(h * 0.022), sys_y + sys_dy + round(h * 0.072)),
                note,
                font=note_font,
                fill=_lerp_color(dim_rgb, accent_rgb, 0.5 * lit),
            )
    return draw


def _draw_record_header(
    draw,
    spec,
    x0,
    x1,
    card_t,
    dy_overline,
    dy_rule,
    h,
    held,
    overline_font,
    badge_font,
    dim_rgb,
    canvas_rgb,
    accent_rgb,
    text_rgb,
    wrote_t,
) -> None:
    y = card_t + dy_overline
    _text_tracked(draw, (x0, y), spec.sector, overline_font, dim_rgb)
    if not held:
        word = "WROTE" if wrote_t > 0.5 else "READ"
        bw = _text_w(draw, word, badge_font)
        bx = x1 - bw - round(h * 0.024)
        by = y - round(h * 0.008)
        fill = _lerp_color(canvas_rgb, accent_rgb, 0.18 + 0.82 * wrote_t)
        draw.rounded_rectangle(
            (bx - round(h * 0.020), by, x1, by + round(h * 0.062)),
            radius=round(h * RADIUS["xs"]),
            fill=fill,
            outline=accent_rgb,
            width=stroke_px("hairline", h),
        )
        draw.text((bx, by + round(h * 0.010)), word, font=badge_font, fill=text_rgb)
    y = card_t + dy_rule
    draw.line(
        (x0, y, x1, y),
        fill=_lerp_color(canvas_rgb, text_rgb, 0.16),
        width=stroke_px("hairline", h),
    )


def _draw_record_ask(
    draw, spec, x0, x1, card_t, dy_ask, ask_t, ask_font, canvas_rgb, dim_rgb, accent_rgb
) -> None:
    ay = card_t + dy_ask
    draw.text((x0, ay), spec.ask, font=ask_font, fill=_lerp_color(canvas_rgb, dim_rgb, ask_t))
    aw = _text_w(draw, spec.claim, ask_font)
    draw.text(
        (x1 - aw, ay),
        spec.claim,
        font=ask_font,
        fill=_lerp_color(canvas_rgb, accent_rgb, ask_t),
    )
