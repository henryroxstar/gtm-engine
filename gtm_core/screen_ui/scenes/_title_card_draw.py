"""Title-card text resolution, schedule, layout and per-frame drawing.

Extracted from ``title_card.render_title_card_frames`` (PRD-101 PI-R4.1) so that orchestrator
stays under the complexity ceilings and the module under the 500-line cap. The drawing body is
moved verbatim — the golden transcript in ``tests/goldens/test_screen_ui_golden.py`` pins it.
"""

from __future__ import annotations

from PIL import ImageDraw

from ...design_tokens import stroke_px
from ..base import SceneError
from ..draw import (
    CAPTION_BAND_TOP_FRAC,
    _ease_in_out,
    _lerp_color,
    _text_w,
    _window,
)
from ..fit import _fit_or_refuse
from ..palette import _paste_logo


def _resolve_title_text(kit: dict, spec, cta_text: str | None) -> tuple[str, str]:
    """The disclosure line and the CTA copy, both resolved from the kit (never hardcoded)."""
    disclosure = ""
    if spec.with_disclosure:
        block = kit.get("disclosure") if isinstance(kit, dict) else None
        disclosure = (block or {}).get("line", "") if isinstance(block, dict) else ""

    # Same resolve-from-kit shape as `disclosure` just above: a tenant with no `[cta].url`
    # configured gets no CTA element at all (the schedule below already handles `cta_text == ""`
    # as "this card has four elements, not five"), never a placeholder domain that isn't theirs.
    #: The kit stays the source for a tenant's URL — that is a tenant fact and hardcoding it here
    #: is the bug this whole block replaced. A caller may override it because not every card's call
    #: to action IS a URL: a film whose ask is "free on the App Store" has a line that belongs to
    #: the film, not to the profile, and burning it as a caption instead puts the one frame that
    #: asks for something in subtitle styling.
    if cta_text is None:
        cta_text = ""
        if spec.has_cta:
            block = kit.get("cta") if isinstance(kit, dict) else None
            cta_text = (block or {}).get("url", "") if isinstance(block, dict) else ""
    return disclosure, cta_text


def _title_schedule(cta_text: str, disclosure: str, duration_s: float) -> tuple[float, ...]:
    """The element reveal windows, in emission order (ONE, TWO, RULE, CTA, DISC start/end pairs)."""
    ONE_START, ONE_END = 0.04, 0.20
    TWO_START, TWO_END = 0.38, 0.54
    RULE_START, RULE_END = 0.54, 0.70
    CTA_START, CTA_END = 0.70, 0.70  # inert unless the card carries a CTA
    DISC_START, DISC_END = 0.70, 0.90

    #: A purely proportional schedule gives the Art. 50 disclosure whatever time the card happens
    #: to have left, which is not a property anyone chose. Measured on the 2026-08-30 cut: the
    #: closing card ran 6.16s (its VO's length), so 0.70..0.90 put the line fully up at 5.54s and
    #: held it for 1.24s before the film cut to black — counted in frames, not estimated. The
    #: disclosure is the one element on this card with a legal reason to be legible, so the HOLD is
    #: specified in seconds and the schedule is compressed to make room for it, rather than the
    #: other way round. The compression is capped at 35% of the card so a very short card degrades
    #: to a shorter hold instead of stacking the whole reveal into its first second — and on a long
    #: card the cap never binds and the original rhythm is untouched.
    #: Compressing also improved VO sync here rather than costing it: line two had been landing at
    #: 3.33s against a spoken first sentence that ends at about 2.4s.
    #: The CTA's window is set HERE, independent of any disclosure. It used to be assigned only
    #: inside the disclosure branch below, so when the on-card disclosure was removed on 2026-09-09
    #: the CTA silently inherited its inert 0.70..0.70 default and stopped rendering at all — the
    #: card lost "On the App Store" without erroring. Caught by
    #: ``test_a_film_may_state_its_own_call_to_action``, which is the reason that test earns its
    #: keep: it compares two cards that differ ONLY in their CTA, so a CTA that renders nowhere
    #: makes them identical. With no disclosure after it, the CTA is the card's last element and
    #: takes the tail.
    if cta_text and not disclosure:
        ONE_START, ONE_END = 0.04, 0.20
        TWO_START, TWO_END = 0.30, 0.46
        RULE_START, RULE_END = 0.52, 0.64
        CTA_START, CTA_END = 0.70, 0.86

    if disclosure and duration_s > 0:
        DISC_HOLD_S = 2.5
        tail_frac = min(0.35, DISC_HOLD_S / duration_s)
        if cta_text:
            #: A CTA is a fifth element on a card built for four, so the schedule is rewritten
            #: rather than stretched: the disclosure keeps its measured hold (the tail is
            #: reserved first, exactly as below), and the four elements before it are spread
            #: across whatever is left. Landing the CTA at ~0.5 of the reserved span puts it up
            #: while the VO says "to learn more", and leaves it on screen through "visit nexus
            #: dot com" — a CTA that arrives ON the words has no time to be read or acted on.
            k = 1.0 - tail_frac
            ONE_START, ONE_END = 0.04 * k, 0.17 * k
            TWO_START, TWO_END = 0.29 * k, 0.43 * k
            RULE_START, RULE_END = 0.47 * k, 0.59 * k
            CTA_START, CTA_END = 0.65 * k, 0.81 * k
            DISC_START, DISC_END = 0.84 * k, k
        else:
            k = (1.0 - tail_frac) / DISC_END
            ONE_START, ONE_END = ONE_START * k, ONE_END * k
            TWO_START, TWO_END = TWO_START * k, TWO_END * k
            RULE_START, RULE_END = RULE_START * k, RULE_END * k
            DISC_START, DISC_END = DISC_START * k, DISC_END * k
    return (
        ONE_START,
        ONE_END,
        TWO_START,
        TWO_END,
        RULE_START,
        RULE_END,
        CTA_START,
        CTA_END,
        DISC_START,
        DISC_END,
    )


def _title_layout(
    spec,
    disclosure,
    cta_text,
    h,
    line_px,
    disc_block_h,
    disc_lines,
    logo_img,
    logo_bottom,
    logo_gap_frac,
    face,
    max_w,
    ground,
):
    """The upward stack (cta_font, cta_y, disc_y_fixed, stack_top), refusing off-frame layouts."""
    #: With a CTA the card carries five stacked elements instead of four, and the two that must
    #: not move are at the BOTTOM: the Art. 50 disclosure has to end above the burned caption
    #: band, and the CTA has to sit clear of it. So this variant stacks UPWARD from the band —
    #: disclosure, CTA, rule, then the spine block — instead of downward from a centred block.
    #: Laying it out downward is what put the disclosure into the caption band on the 2026-08-30
    #: cut: each element took its slot from the one above, and the last one absorbed every
    #: rounding error at exactly the position where being unreadable is a compliance problem.
    cta_font = None
    cta_y = disc_y_fixed = 0
    stack_top: float | None = None
    if disclosure and not cta_text:
        # Stack UPWARD from the caption band, exactly as the CTA variant below does and for the
        # same reason. Laying this card out downward from a centred block was fine while the
        # disclosure was one line: the 0.105h offset cleared the rule, and the band clamp rarely
        # fired. Once the line WRAPS (portrait), the clamp lifts the block by more than that gap
        # and the disclosure lands on top of the rule. Anchoring the bottom element to the band
        # and building up from it makes the gaps hold at any line count.
        probe = ImageDraw.Draw(ground)
        band = round(h * CAPTION_BAND_TOP_FRAC)
        block_h_probe = (line_px * 2 + round(h * 0.030)) if spec.line_two else line_px
        disc_y_fixed = band - disc_block_h
        stack_top = disc_y_fixed - round(h * 0.050) - round(h * 0.055) - block_h_probe
        floor = round(h * 0.06)
        if logo_img is not None:
            floor = max(floor, logo_bottom + round(h * logo_gap_frac))
        if stack_top < floor:
            raise SceneError(
                f"title card: the disclosure wraps to {len(disc_lines)} lines and pushes the "
                f"spine block to {stack_top / h:.3f}h, off the top of the frame"
            )
    #: Was ``if cta_text and disclosure`` until 2026-09-09 — a card with a CTA and NO disclosure had
    #: no layout branch at all, so ``cta_font`` stayed None and the CTA silently did not draw. That
    #: never surfaced while every CTA card also carried a disclosure. It is ``if cta_text`` now: with
    #: no disclosure ``disc_block_h`` is 0, so ``disc_y_fixed`` collapses to the caption band and the
    #: CTA anchors directly above it — the same upward stack, one element shorter.
    if cta_text:
        probe = ImageDraw.Draw(ground)
        block_h_probe = (line_px * 2 + round(h * 0.030)) if spec.line_two else line_px
        cta_font = _fit_or_refuse(
            probe,
            face,
            cta_text,
            max_w,
            round(h * 0.052),
            round(h * 0.036),
            where="title card: CTA",
        )
        band = round(h * CAPTION_BAND_TOP_FRAC)
        cb = probe.textbbox((0, 0), cta_text, font=cta_font)
        disc_y_fixed = band - disc_block_h
        cta_y = disc_y_fixed - round(h * 0.034) - cb[3]
        stack_top = cta_y + cb[1] - round(h * 0.044) - round(h * 0.055) - block_h_probe
        floor = round(h * 0.06)
        if logo_img is not None:
            # The logo occupies a fixed band at the top regardless of how tall the stacked block
            # below it grows; a stack that reaches this high must refuse rather than overlap it,
            # the same "raise, don't render on top of it" rule the plain 0.06h floor already
            # enforces for the frame edge.
            floor = max(floor, logo_bottom + round(h * logo_gap_frac))
        if stack_top < floor:
            reason = "the logo, the CTA," if logo_img is not None else "the CTA"
            raise SceneError(
                f"title card: {reason} and the disclosure push the spine block to "
                f"{stack_top / h:.3f}h, off the top of the frame"
            )
    return cta_font, cta_y, disc_y_fixed, stack_top


def _draw_title_frame(
    img,
    draw,
    t,
    *,
    w,
    h,
    spec,
    hero_face,
    max_w,
    line_px,
    floor_px,
    canvas_rgb,
    text_rgb,
    dim_rgb,
    accent_rgb,
    stack_top,
    disclosure,
    cta_font,
    cta_text,
    cta_y,
    disc_lines,
    disc_font,
    disc_line_h,
    disc_y_fixed,
    logo_img,
    logo_x,
    logo_y,
    schedule,
):
    """Draw one frame's elements onto ``img``; returns it (RGBA-converted when a logo is pasted)."""
    (
        ONE_START,
        ONE_END,
        TWO_START,
        TWO_END,
        RULE_START,
        RULE_END,
        CTA_START,
        CTA_END,
        DISC_START,
        DISC_END,
    ) = schedule
    f1 = _fit_or_refuse(
        draw, hero_face, spec.line_one, max_w, line_px, floor_px, where="title card: line one"
    )
    f2 = (
        _fit_or_refuse(
            draw,
            hero_face,
            spec.line_two,
            max_w,
            line_px,
            floor_px,
            where="title card: line two",
        )
        if spec.line_two
        else None
    )
    gap = round(h * 0.030)
    block_h = (line_px * 2 + gap) if spec.line_two else line_px
    top = (
        stack_top
        if stack_top is not None
        else (h - block_h) // 2 - (round(h * 0.045) if disclosure else 0)
    )

    a1 = _ease_in_out(_window(t, ONE_START, ONE_END))
    if a1 > 0:
        x = (w - _text_w(draw, spec.line_one, f1)) / 2
        # Line one is the SETUP and line two the payoff, so one is dimmed and the other is
        # not. On a name-only card there is no payoff line to defer to — the one line IS the
        # statement, and dimming it renders the whole card in secondary type.
        one_rgb = text_rgb if not spec.line_two else dim_rgb
        draw.text((x, top), spec.line_one, font=f1, fill=_lerp_color(canvas_rgb, one_rgb, a1))

    a2 = _ease_in_out(_window(t, TWO_START, TWO_END))
    if f2 is not None and a2 > 0:
        x = (w - _text_w(draw, spec.line_two, f2)) / 2
        y = top + line_px + gap
        draw.text((x, y), spec.line_two, font=f2, fill=_lerp_color(canvas_rgb, text_rgb, a2))

    rule = _ease_in_out(_window(t, RULE_START, RULE_END))
    if rule > 0:
        rw = round(w * 0.10 * rule)
        ry = top + block_h + round(h * 0.055)
        draw.line((w // 2 - rw, ry, w // 2 + rw, ry), fill=accent_rgb, width=stroke_px("heavy", h))

    if cta_font is not None:
        ac = _ease_in_out(_window(t, CTA_START, CTA_END))
        if ac > 0:
            x = (w - _text_w(draw, cta_text, cta_font)) / 2
            draw.text(
                (x, cta_y),
                cta_text,
                font=cta_font,
                fill=_lerp_color(canvas_rgb, accent_rgb, ac),
            )

    if disc_lines:
        ad = _ease_in_out(_window(t, DISC_START, DISC_END))
        if ad > 0:
            y = disc_y_fixed if stack_top is not None else top + block_h + round(h * 0.105)
            # Clamped against the caption band on the RENDERED box, never on the nominal font
            # size. The first version of this clamp used disc_px and silently did nothing: at
            # 1080 the draw origin was y=712 while the ink ran 755..794, so a 32px "height"
            # understated an 82px reach. textbbox is the only measurement that knows where the
            # glyphs actually land — and with the line wrapped it is the LAST line's box that
            # decides, so the whole block moves together.
            last = draw.textbbox(
                (0, y + disc_line_h * (len(disc_lines) - 1)), disc_lines[-1], font=disc_font
            )
            overshoot = last[3] - round(h * CAPTION_BAND_TOP_FRAC)
            if overshoot > 0:
                y -= overshoot
            fill = _lerp_color(canvas_rgb, dim_rgb, ad)
            for n, line in enumerate(disc_lines):
                x = (w - _text_w(draw, line, disc_font)) / 2
                draw.text((x, y + disc_line_h * n), line, font=disc_font, fill=fill)

    if logo_img is not None:
        # Arrives with line one rather than waiting its own turn — a persistent brand mark
        # reads as "always there", not as a fifth element in the reveal sequence.
        alogo = _ease_in_out(_window(t, 0.0, 0.10))
        img = img.convert("RGBA")
        _paste_logo(img, logo_img, x=logo_x, y=logo_y, opacity=alogo)

    return img
