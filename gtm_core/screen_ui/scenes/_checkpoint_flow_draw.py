"""Drawing helpers for the checkpoint-flow scene (split out of checkpoint_flow.py for size)."""

from __future__ import annotations

from PIL import ImageDraw

from ...design_tokens import stroke_px
from ..draw import (
    CAPTION_BAND_TOP_FRAC,
    _arrive,
    _arrow_head,
    _ease_in_out,
    _ease_named,
    _entrance,
    _join_dot,
    _lerp,
    _lerp_color,
    _panel,
    _text_tracked,
    _text_w,
    _tracked_w,
    _window,
)
from ..fit import _fit_or_refuse, _fit_tracked


def _draw_nodes_and_links(
    img,
    draw,
    t,
    direct,
    nodes,
    node_w,
    node_h,
    row_y,
    node_pad,
    h,
    face,
    palette,
    node_font,
    canvas_rgb,
    text_rgb,
    dim_rgb,
    accent_rgb,
    motion,
    duration_s,
    NODES_END,
    LINK_START,
    LINK_END,
    x0,
    x1,
) -> object:
    for n, (label, nx) in enumerate(nodes):
        # Entrances ease OUT and RISE the last few pixels into place. A symmetric fade with no
        # displacement is the "boring" note in its purest form: nothing arrives, three
        # rectangles simply become visible.
        a, oy = _arrive(
            _entrance(n, motion=motion, duration_s=duration_s, h=h, start=n * (NODES_END / 3)),
            t,
        )
        if a <= 0:
            continue
        box = (nx, row_y + oy, nx + node_w, row_y + node_h + oy)
        _panel(img, box, palette, alpha=a)
        draw = ImageDraw.Draw(img)
        nf = _fit_tracked(
            draw, face, label, node_w - 2 * node_pad, node_font.size, round(h * 0.034)
        )
        tw = _tracked_w(draw, label, nf)
        _text_tracked(
            draw,
            (nx + (node_w - tw) / 2, row_y + (node_h - nf.size) / 2 - round(h * 0.006) + oy),
            label,
            nf,
            _lerp_color(canvas_rgb, text_rgb, a),
        )

    mid_y = row_y + node_h // 2
    a_end, b_start = x0 + node_w, nodes[1][1]
    b_end, c_start = nodes[1][1] + node_w, x1 - node_w
    link = _ease_in_out(_window(t, LINK_START, LINK_END))
    if link > 0:
        lx_end = a_end + round((b_start - a_end) * link)
        draw.line(
            (a_end, mid_y, lx_end, mid_y),
            fill=_lerp_color(canvas_rgb, dim_rgb, link),
            width=stroke_px("emphasis", h),
        )
        _join_dot(draw, a_end, mid_y, _lerp_color(canvas_rgb, dim_rgb, link), h, link)
    if direct > 0:
        dx_end = b_end + round((c_start - b_end) * direct)
        col = _lerp_color(canvas_rgb, accent_rgb, direct)
        draw.line((b_end, mid_y, dx_end, mid_y), fill=col, width=stroke_px("heavy", h))
        _join_dot(draw, b_end, mid_y, col, h, direct)
        _arrow_head(draw, dx_end, mid_y, col, h, when=direct > 0.85)

    return draw


def _draw_gateway(
    img,
    draw,
    t,
    reroute,
    DROP_START,
    DROP_END,
    cp_x,
    cp_y,
    cp_w,
    cp_h,
    node_pad,
    node_w,
    node_h,
    row_y,
    c_start,
    nodes,
    h,
    face,
    palette,
    lbl_map,
    node_font,
    cp_sub_font,
    canvas_rgb,
    text_rgb,
    dim_rgb,
    accent_rgb,
) -> object:
    drop = _ease_named("entrance", _window(t, DROP_START, DROP_END))
    if drop > 0:
        cy = round(_lerp(cp_y - round(h * 0.070), cp_y, drop))
        # The ONE live element on the card, and the only one that blooms. Everything else is
        # a surface; this is the thing being argued for.
        _panel(img, (cp_x, cy, cp_x + cp_w, cy + cp_h), palette, alpha=drop, active=True)
        draw = ImageDraw.Draw(img)
        lbl, sub = lbl_map["gateway"], lbl_map["gateway_sub"]
        cf = _fit_tracked(draw, face, lbl, cp_w - 2 * node_pad, node_font.size, round(h * 0.034))
        sf = _fit_or_refuse(
            draw,
            face,
            sub,
            cp_w - 2 * node_pad,
            cp_sub_font.size,
            round(h * 0.028),
            where="checkpoint-flow gateway sub",
        )
        _text_tracked(
            draw,
            (cp_x + (cp_w - _tracked_w(draw, lbl, cf)) / 2, cy + round(h * 0.030)),
            lbl,
            cf,
            _lerp_color(canvas_rgb, text_rgb, drop),
        )
        draw.text(
            (cp_x + (cp_w - _text_w(draw, sub, sf)) / 2, cy + round(h * 0.096)),
            sub,
            font=sf,
            fill=_lerp_color(canvas_rgb, dim_rgb, drop),
        )

        if reroute > 0:
            # Down from the helper, across, and up into records — the same reach, now bent
            # through the checkpoint. Drawn as three segments so it reads as a detour.
            # Legs stop at the gateway's EDGES — down into its top, out of its right side.
            # Routing them to its centre drew the reach straight across the panel and through
            # its own label, which reads as a line ignoring the checkpoint rather than passing
            # through it: the exact opposite of what this card argues.
            my = cy + cp_h // 2
            drop_x = nodes[1][1] + node_w // 2
            up_x = c_start + node_w // 2
            legs = [
                ((drop_x, row_y + node_h), (drop_x, cy)),
                ((cp_x + cp_w, my), (up_x, my)),
                ((up_x, my), (up_x, row_y + node_h)),
            ]
            per = 1.0 / len(legs)
            for k, ((sx, sy), (ex, ey)) in enumerate(legs):
                seg = _ease_in_out(_window(reroute, k * per, (k + 1) * per))
                if seg <= 0:
                    continue
                ex_now, ey_now = round(_lerp(sx, ex, seg)), round(_lerp(sy, ey, seg))
                draw.line((sx, sy, ex_now, ey_now), fill=accent_rgb, width=stroke_px("heavy", h))
                _join_dot(draw, sx, sy, accent_rgb, h, seg)
                # A chevron only on the LAST leg, and only once it lands: the reach now
                # arrives at your records THROUGH the checkpoint, and the arrow is what says
                # "arrives" rather than "stops here".
                _arrow_head(
                    draw,
                    ex_now,
                    ey_now,
                    accent_rgb,
                    h,
                    direction="up",
                    when=k == len(legs) - 1 and seg > 0.85,
                )

    return draw


def _draw_stream(
    img,
    draw,
    t,
    STREAM_START,
    SUB1_START,
    SUB1_END,
    SUB2_START,
    SUB2_END,
    motion,
    duration_s,
    h,
    nodes,
    node_w,
    node_h,
    row_y,
    st_x,
    st_y,
    st_w,
    st_h,
    node_pad,
    face,
    palette,
    lbl_map,
    node_font,
    canvas_rgb,
    text_rgb,
    dim_rgb,
    accent_rgb,
) -> object:
    sa, sy_off = _arrive(
        _entrance(0, motion=motion, duration_s=duration_s, h=h, start=STREAM_START), t
    )
    if sa > 0:
        # Elbowed down-and-left from THE AGENT, not straight up from the Stream box: the box
        # sits under "SOMEONE CALLING", so a plain vertical riser drew a line saying the
        # CALLER is what Stream governs. It governs the agent's own model traffic.
        s_ax = nodes[1][1] + round(node_w * 0.25)
        s_cx = st_x + st_w // 2
        s_elbow = st_y - round(h * 0.045) + sy_off
        s_col = _lerp_color(canvas_rgb, accent_rgb, 0.55 * sa)
        for k, ((sx_, sy_), (ex_, ey_)) in enumerate(
            (
                ((s_ax, row_y + node_h), (s_ax, s_elbow)),
                ((s_ax, s_elbow), (s_cx, s_elbow)),
                ((s_cx, s_elbow), (s_cx, st_y + sy_off)),
            )
        ):
            seg = _ease_in_out(_window(sa, k / 3, (k + 1) / 3))
            if seg <= 0:
                continue
            draw.line(
                (sx_, sy_, round(_lerp(sx_, ex_, seg)), round(_lerp(sy_, ey_, seg))),
                fill=s_col,
                width=stroke_px("emphasis", h),
            )
        _panel(
            img,
            (st_x, st_y + sy_off, st_x + st_w, st_y + st_h + sy_off),
            palette,
            alpha=sa,
        )
        draw = ImageDraw.Draw(img)
        s_lbl = lbl_map["stream"]
        sf_lbl = _fit_tracked(
            draw, face, s_lbl, st_w - 2 * node_pad, node_font.size, round(h * 0.034)
        )
        _text_tracked(
            draw,
            (
                st_x + (st_w - _tracked_w(draw, s_lbl, sf_lbl)) / 2,
                st_y + round(h * 0.030) + sy_off,
            ),
            s_lbl,
            sf_lbl,
            _lerp_color(canvas_rgb, text_rgb, sa),
        )
        # Two sub-lines, arriving on their own words. The single line this replaced
        # ("guardrails on what the model says") said the whole job at once, which is fine on a
        # 16s card and dead air on a 26.6s one — and it also dropped the half the VO now
        # names first: the deterministic filter on the request and response seams.
        for s_sub, s_dy, s_win in (
            ("input and output filters", 0.088, (SUB1_START, SUB1_END)),
            ("controls on what it says", 0.126, (SUB2_START, SUB2_END)),
        ):
            sub_a, _ = _arrive(
                _entrance(
                    0,
                    motion=motion,
                    duration_s=duration_s,
                    h=h,
                    start=s_win[0],
                    cls="soft_fade",
                ),
                t,
            )
            if sub_a <= 0:
                continue
            # Sized at 0.030h rather than fitted down from the 0.038h secondary size: two
            # lines 0.038h apart on a 0.162h panel overlap, and the first version drew the
            # second line straight through the first's descenders. The dy values below are
            # the line positions this size needs, not the other way round.
            sf_sub = _fit_or_refuse(
                draw,
                face,
                s_sub,
                st_w - 2 * node_pad,
                round(h * 0.030),
                round(h * 0.024),
                where="checkpoint-flow stream sub",
            )
            draw.text(
                (
                    st_x + (st_w - _text_w(draw, s_sub, sf_sub)) / 2,
                    st_y + round(h * s_dy) + sy_off,
                ),
                s_sub,
                font=sf_sub,
                fill=_lerp_color(canvas_rgb, dim_rgb, sub_a),
            )

    return draw


def _draw_note(
    img,
    draw,
    t,
    NOTE_START,
    motion,
    duration_s,
    h,
    note_y,
    note_h_px,
    cp_x,
    cp_y,
    cp_w,
    cp_h,
    note_x,
    note_w,
    node_pad,
    face,
    palette,
    small_font,
    canvas_rgb,
    text_rgb,
    dim_rgb,
    accent_rgb,
) -> object:
    na, note_dy = _arrive(
        _entrance(
            0,
            motion=motion,
            duration_s=duration_s,
            h=h,
            start=NOTE_START,
            room=round(h * CAPTION_BAND_TOP_FRAC) - (note_y + note_h_px),
        ),
        t,
    )
    if na > 0:
        ny = note_y + note_dy
        nh = note_h_px
        # Tie the note to the checkpoint that writes it. Floating free, it read as an
        # unrelated caption rather than as an output of the thing above it. Now that the
        # strip runs beneath the gateway the tie is a STRAIGHT DROP — the elbow that used to
        # travel left across the frame existed only because the box was parked in the corner.
        drop_x = cp_x + cp_w // 2
        draw.line(
            (drop_x, cp_y + cp_h, drop_x, round(_lerp(cp_y + cp_h, ny, na))),
            fill=_lerp_color(canvas_rgb, accent_rgb, na),
            width=stroke_px("emphasis", h),
        )
        _join_dot(draw, drop_x, cp_y + cp_h, accent_rgb, h, na)
        _panel(img, (note_x, ny, note_x + note_w, ny + nh), palette, alpha=na)
        draw = ImageDraw.Draw(img)
        t1, t2 = "A NOTE OF WHAT HAPPENED", "written every time, including the noes"
        # One baseline, label left and qualifier right, because the strip is now wide enough
        # to hold both and stacking them would leave the right half of a 0.81%-dense quadrant
        # empty for a second time.
        half = note_w // 2 - node_pad
        f1 = _fit_tracked(draw, face, t1, half, small_font.size, round(h * 0.026))
        f2 = _fit_or_refuse(
            draw,
            face,
            t2,
            half,
            small_font.size,
            round(h * 0.026),
            where="checkpoint-flow note sub",
        )
        _text_tracked(
            draw,
            (note_x + node_pad, ny + (nh - f1.size) / 2 - round(h * 0.004)),
            t1,
            f1,
            _lerp_color(canvas_rgb, text_rgb, na),
        )
        draw.text(
            (
                note_x + note_w - node_pad - _text_w(draw, t2, f2),
                ny + (nh - f2.size) / 2 - round(h * 0.004),
            ),
            t2,
            font=f2,
            fill=_lerp_color(canvas_rgb, dim_rgb, na),
        )

    return draw
