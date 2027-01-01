from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ...captions import FontMissing, load_face, load_faces
from ..base import SceneError
from ..draw import _backdrop, _font
from ..frames import _frame_count, _write_frames
from ..palette import _hex_to_rgb, _load_palette, _prepare_logo, _resolve_area
from ._title_card_draw import (
    _draw_title_frame,
    _resolve_title_text,
    _title_layout,
    _title_schedule,
)

# ── title-card — the film's spine line, and its reprise ────────────────────────────────────────


@dataclass(frozen=True)
class _TitleSpec:
    prefix: str
    line_one: str
    line_two: str
    with_disclosure: bool = False
    #: Whether this card carries a CTA at all — never the URL itself. The URL is a tenant fact
    #: and belongs in the kit (``[cta].url``), resolved at render time by
    #: ``render_title_card_frames``, the same way the disclosure line is read from
    #: ``[disclosure].line`` rather than written here. A literal here is exactly the bug this
    #: replaced: every tenant's close card said "nexus.com" until 2026-09-02, because the string
    #: was hardcoded on this dataclass instead of resolved per profile.
    has_cta: bool = False


#: The film's spine line, said once at 0:40 and reprised over the disclosure at the end. It
#: replaced "A name is a claim. / It isn't proof." on 2026-08-30: nobody believes a name is
#: proof, so that framing argued with a position no viewer holds. The point is not that people
#: are fooled — every caller in Act 1 is honest — it is that nothing in the system required the
#: truth. State the requirement and the reason instead.
_SPINE_ONE = "Every caller has to be verified."
_SPINE_TWO = "Everything after that depends on it."

_TITLE_CLAIM = _TitleSpec("title-claim", _SPINE_ONE, _SPINE_TWO)
#: ``with_disclosure`` is OFF, and the Art. 50 duty is not weakened by that — it never lived here.
#: ``agent.publish.validate_disclosure`` reads the POST TEXT and fails closed on a synthetic-identity
#: post that does not carry the tenant's ``[disclosure].line``; the burned-in copy was always a second
#: rendering of a line the gate already enforces somewhere else. Removed 2026-09-09 on the operator's
#: instruction after it shipped on an end card at 0.040h — 77px at 9:16, set larger than the CTA and
#: second only to the wordmark, so a legal footnote read as the card's message. **Do not reinstate an
#: on-card disclosure, and do not reintroduce a minimum size for one.** If a future surface genuinely
#: needs the line burned in, it gets a footnote treatment sized against the caption scale and argued
#: for on that surface — never a floor asserted here as a duty.
_TITLE_CLOSE = _TitleSpec("title-close", _SPINE_ONE, _SPINE_TWO, has_cta=True)


# (``CAPTION_BAND_TOP_FRAC`` and ``_text_band`` now live in the design-system section above, so
# every scene shares one bottom edge instead of each keeping its own.)


#: Wraps a string to a pixel width. (It previously carried a rule that the disclosure line be drawn
#: at a FIXED size "because its size is a legibility duty rather than a design choice" — deleted
#: 2026-09-09. That reasoning is what produced 77px type at 9:16: a size floor asserted as a legal
#: obligation, when the obligation is discharged on the post text by ``validate_disclosure``. No
#: element on this card carries a minimum size.)
def _wrap_px(
    text: str, font: ImageFont.FreeTypeFont, max_w: int, draw: ImageDraw.ImageDraw
) -> list[str]:
    lines: list[str] = []
    current: list[str] = []
    for word in text.split():
        if current and draw.textlength(" ".join([*current, word]), font=font) > max_w:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines


def _apply_title_override(spec: _TitleSpec, title: dict[str, str] | None) -> _TitleSpec:
    """``spec`` with ``line_one``/``line_two`` replaced where the caller supplied them.

    An unknown key raises rather than being dropped: a typo'd key would otherwise ship the built-in
    spine as if it were the film's own line, which is the failure the override exists to prevent.
    """
    if not title:
        return spec
    allowed = {"line_one", "line_two"}
    unknown = sorted(set(title) - allowed)
    if unknown:
        raise SceneError(
            f"title card: unknown key(s) {unknown} — expected one of {sorted(allowed)}"
        )
    fields = {}
    for key, value in title.items():
        text = str(value).strip()
        # `line_two=""` is a REQUEST, not a mistake: a name-only end card. `line_one=""` is not —
        # a card with no first line is a card with nothing on it.
        if not text and key != "line_two":
            raise SceneError(f"title card: {key} was set to an empty string")
        fields[key] = text
    return replace(spec, **fields)


def render_title_card_frames(
    *,
    kit: dict,
    ratio: str,
    fps: int,
    duration_s: float,
    out_dir: Path,
    spec: _TitleSpec = _TITLE_CLAIM,
    font_role: str = "caption",
    logo: bool = False,
    logo_variant: str = "horizontal",
    title: dict[str, str] | None = None,
    cta_text: str | None = None,
    repo_root: Path | None = None,
) -> int:
    """Two lines of type, the second landing after the first has been read.

    The reprise variant fades the tenant's disclosure line up beneath them. That line is read from
    the kit, never written here: ``[disclosure].line`` is the tenant's own wording and a tenant who
    has not configured one has not opted out of the duty — a hardcoded default would paper over
    exactly the fail-closed check ``validate_disclosure`` performs at the publish gate.

    ``logo=True`` composites the brand mark top-left, background-matched via ``[assets]``. Default
    ``False``, and title-claim/title-close are the only scenes wired to accept it at all — see the
    "logo compositing" section above ``_load_palette`` for why every other scene refuses it.

    ``logo_variant`` picks which ``[assets].logo_<variant>_<background>`` entry is composited.
    Defaults to the horizontal lockup, which is what a wordmark-carrying brand wants; a brand whose
    end card is its SYMBOL (and which therefore vendors no horizontal lockup) passes ``"symbol"``.
    Stated by the caller rather than inferred from which keys the kit happens to hold — falling
    back from a missing lockup to a symbol would silently change the design of the card.

    ``title={"line_one": ..., "line_two": ...}`` overrides the spine for a film that is not the one
    :data:`_SPINE_ONE` was written for. The literals below are ONE film's argument sitting in engine
    code — the same shape as the hardcoded CTA URL this module already had to unlearn, and it fails
    the same silent way: a second film calling ``title-close`` gets the first film's sentences,
    rendered perfectly, with nothing to notice. Unset keys keep the spec, so every existing caller
    is byte-identical.
    """
    area = _resolve_area(ratio)
    spec = _apply_title_override(spec, title)
    palette = _load_palette(kit)
    try:
        faces = load_faces(kit, repo_root=repo_root)
        face = (
            faces.caption
            if font_role == "caption"
            else load_face(kit, role=font_role, repo_root=repo_root)
        )
    except FontMissing as exc:
        raise SceneError(str(exc)) from exc

    # PER-STRING font roles, not one face for the whole card. The kit's `[typography].display_use`
    # is explicit that the display face is for "hero headline only — the single main
    # campaign/page/slide headline, never body, labels, captions, tables, charts or UI text", so a
    # card-wide `--font-role display` would set the Art. 50 disclosure in it and violate the kit
    # while appearing to honour it. Only the two spine lines get the hero face; the CTA and the
    # disclosure stay on `face`.
    #
    # OPTIONAL, and it degrades rather than raising: a kit that vendors no display face renders
    # the spine in its body face, which is what a single-face tenant should get. Same posture as
    # `load_faces` falling back to `caption` for an omitted weight role.
    try:
        hero_face = load_face(kit, role="display", repo_root=repo_root)
    except FontMissing:
        hero_face = face

    canvas_rgb = _hex_to_rgb(palette.canvas, field="canvas")
    text_rgb = _hex_to_rgb(palette.text, field="text")
    dim_rgb = _hex_to_rgb(palette.text_dim, field="text_dim")
    accent_rgb = _hex_to_rgb(palette.accent, field="accent")

    w, h = area.width, area.height
    max_w = w - 2 * round(w * area.left) - 2 * round(w * 0.04)
    line_px = round(h * 0.115)
    floor_px = round(h * 0.070)
    disc_px = round(h * 0.040)

    disclosure, cta_text = _resolve_title_text(kit, spec, cta_text)

    _probe = ImageDraw.Draw(Image.new("RGB", (w, h)))
    disc_font = _font(face, disc_px)
    disc_lines = _wrap_px(disclosure, disc_font, max_w, _probe) if disclosure else []
    disc_line_h = round(disc_px * 1.28)
    disc_block_h = disc_line_h * len(disc_lines)

    n_frames = _frame_count(fps, duration_s)
    schedule = _title_schedule(cta_text, disclosure, duration_s)
    #: The disclosure line must END above this fraction of frame height, because a burned
    #: caption lands under it. Measured 2026-08-29 on a Reap `system_pro_box` pass over this
    #: exact card: the caption box occupied y=0.72..0.79 and cut through the middle of "Made
    #: with AI. Reviewed and posted by a human." A partially occluded Art. 50 line is not a
    #: cosmetic problem, and no gate caught it — `video_lint`'s caption check confirms the
    #: caption is inside the safe area, which it was; it has no idea the disclosure lives there
    #: too. 0.70 clears Reap's observed band by 2% and our own `captions.py` lower block (which
    #: sits lower still, at the bottom of the safe box) by much more.

    ground = _backdrop(w, h, palette)

    #: Prepared ONCE, before the frame loop — resize is not free 250 times over. Placed top-left,
    #: matching the text block's own left margin (`area.left + 0.04`, same inset `max_w` above is
    #: built from) so the mark and the copy share one vertical guide instead of two competing
    #: margins.
    LOGO_TOP_MARGIN_FRAC = 0.035
    LOGO_GAP_FRAC = 0.02  # clearance required between the logo's bottom edge and the spine block
    logo_img: Image.Image | None = None
    logo_x = logo_y = 0
    logo_bottom = 0
    if logo:
        logo_img = _prepare_logo(
            kit, palette=palette, frame_w=w, variant=logo_variant, repo_root=repo_root
        )
        logo_x = round(w * area.left) + round(w * 0.04)
        logo_y = round(h * LOGO_TOP_MARGIN_FRAC)
        logo_bottom = logo_y + logo_img.height

    cta_font, cta_y, disc_y_fixed, stack_top = _title_layout(
        spec,
        disclosure,
        cta_text,
        h,
        line_px,
        disc_block_h,
        disc_lines,
        logo_img,
        logo_bottom,
        LOGO_GAP_FRAC,
        face,
        max_w,
        ground,
    )

    frames: list[Image.Image] = []
    for i in range(n_frames):
        t = i / (n_frames - 1) if n_frames > 1 else 1.0
        img = ground.copy()
        draw = ImageDraw.Draw(img)
        img = _draw_title_frame(
            img,
            draw,
            t,
            w=w,
            h=h,
            spec=spec,
            hero_face=hero_face,
            max_w=max_w,
            line_px=line_px,
            floor_px=floor_px,
            canvas_rgb=canvas_rgb,
            text_rgb=text_rgb,
            dim_rgb=dim_rgb,
            accent_rgb=accent_rgb,
            stack_top=stack_top,
            disclosure=disclosure,
            cta_font=cta_font,
            cta_text=cta_text,
            cta_y=cta_y,
            disc_lines=disc_lines,
            disc_font=disc_font,
            disc_line_h=disc_line_h,
            disc_y_fixed=disc_y_fixed,
            logo_img=logo_img,
            logo_x=logo_x,
            logo_y=logo_y,
            schedule=schedule,
        )
        frames.append(img)

    return _write_frames(frames, out_dir, prefix=spec.prefix)
