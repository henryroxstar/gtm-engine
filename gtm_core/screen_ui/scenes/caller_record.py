from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from ...captions import FontMissing, load_face, load_faces
from ...design_tokens import RADIUS, resolve_motion
from ..base import SceneError
from ..draw import (
    _backdrop,
    _ease_in_out,
    _font,
    _panel,
    _text_band,
    _window,
)
from ..fit import _PAYLOAD_MIN_H_FRAC
from ..frames import _frame_count, _write_frames
from ..palette import _hex_to_rgb, _load_palette, _resolve_area
from ._caller_record_draw import (
    ASK_END,
    ASK_START,
    WROTE_END,
    WROTE_START,
    _draw_record_ask,
    _draw_record_field,
    _draw_record_header,
    _draw_systems_row,
)


@dataclass(frozen=True)
class _RecordSpec:
    """One call's record. Fictional throughout, and named by SECTOR only — never an organisation.

    Inventing a plausible company name to sit on a record that is then shown mishandling a
    customer risks colliding with a real one, and the sector is the whole point anyway: the
    argument is that the same shape recurs across industries.
    """

    prefix: str
    sector: str
    systems: tuple[tuple[str, str], ...]  # (name, note) — note may be ""
    field_label: str
    old_value: str
    new_value: str
    wrote_index: int  # which system receives the write; -1 for a held/read-only variant
    claim: str = "they said so"
    #: The doubt `claim` answers. Defaulted to the original wording so every existing spec is
    #: unchanged; only a spec whose card isn't about a caller's identity (record-agent-identity)
    #: needs to override it — the question was hardcoded until this shipped a card where "how do
    #: we know it's really them?" answered by "not shared, not guessed" didn't pair up.
    ask: str = "how do we know it's really them?"


_BANK = _RecordSpec(
    prefix="record-bank",
    sector="CUSTOMER SYSTEMS",
    systems=(("CUSTOMER RECORDS", ""),),
    field_label="MAILING ADDRESS",
    old_value="14 Prior Lane, Ashford",
    new_value="2 Ferndale Court, Bexley",
    wrote_index=0,
    claim="verified · may change details",
)

_CLINIC = _RecordSpec(
    prefix="record-clinic",
    sector="PATIENT SYSTEMS",
    systems=(("PATIENT RECORD", ""), ("PRESCRIPTION ON FILE", "")),
    field_label="REPEAT PRESCRIPTION",
    old_value="last issued 6 months ago",
    new_value="renewed — collect today",
    wrote_index=1,
    claim="verified · repeats only",
)

_HOTEL = _RecordSpec(
    prefix="record-hotel",
    sector="GUEST SYSTEMS",
    systems=(("LOYALTY", "platinum · on record"), ("BOOKINGS", "")),
    field_label="CHECKOUT TIME",
    old_value="11:00",
    new_value="16:00 — no charge",
    wrote_index=1,
    claim="verified · platinum on record",
)

_TELCO = _RecordSpec(
    prefix="record-telco",
    sector="ACCOUNT SYSTEMS",
    systems=(("ACCOUNTS", ""), ("UPGRADES", "prestige tier"), ("STOCK", "")),
    field_label="ORDER PLACED",
    old_value="no order on file",
    # "ships" not "shipping": the grid renders all four values at one size, and this was the only
    # one that did not fit its cell at the payload floor — so `_fit_font` returned the floor and
    # let it run past the cell edge. Shorter copy, not smaller type.
    new_value="new handset — ships tonight",
    wrote_index=2,
    claim="verified · may sign",
)

#: The clean counterpart: the same record, nothing pending, and the identity line ANSWERED. It is
#: the only variant with ``wrote_index=-1`` — nothing is written, which is what makes it the
#: control shot the other four are read against.
_CLEAN = _RecordSpec(
    prefix="record-clean",
    sector="YOUR SYSTEMS",
    systems=(("YOUR RECORDS", "where your customer's real life is kept"),),
    field_label="STATUS",
    old_value="",
    new_value="nothing pending",
    wrote_index=-1,
    claim="checked, not assumed",
)

#: Replaces a real console screenshot at h07 (2026-08-31). The screenshot was a tight crop of a
#: live identity record whose visible DID literally carried the product name — naming the
#: product at 1:48 into a film that doesn't introduce it until 3:02, and doing it as a barely-
#: legible fragment of selected text rather than a composed shot. This card carries the same
#: fact (one agent, its own identity, an attributable log) with nothing borrowed from any real
#: console and nothing that pre-empts the reveal.
_AGENT_IDENTITY = _RecordSpec(
    prefix="record-agent-identity",
    sector="AGENT IDENTITY",
    systems=(("AUDIT LOG", "every action attributed to it"),),
    field_label="THIS AGENT",
    old_value="",
    new_value="20 actions logged",
    wrote_index=-1,
    claim="not shared, not guessed",
    ask="how do you tell one agent from another?",
)


def render_caller_record_frames(
    *,
    kit: dict,
    ratio: str,
    fps: int,
    duration_s: float,
    out_dir: Path,
    spec: _RecordSpec = _BANK,
    font_role: str = "caption",
    repo_root: Path | None = None,
) -> int:
    """Write the numbered PNG sequence for one call's record beat. Returns the frame count.

    Four phases, each its own ``_window`` so they overlap the way a real interaction does rather
    than queueing: the systems light READ in sequence, the outgoing value strikes through, the
    incoming value types itself in under a caret, and the written system flips to WROTE. The
    identity line resolves last — it is the punchline, so it lands after the change it qualifies.
    """
    area = _resolve_area(ratio)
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

    canvas_rgb = _hex_to_rgb(palette.canvas, field="canvas")
    text_rgb = _hex_to_rgb(palette.text, field="text")
    dim_rgb = _hex_to_rgb(palette.text_dim, field="text_dim")
    accent_rgb = _hex_to_rgb(palette.accent, field="accent")

    w, h = area.width, area.height
    # Width is the caption safe area; HEIGHT is measured from the content and then centred in the
    # safe band. A card stretched to fill the safe area leaves a dead zone between the value and
    # the systems row whose size depends on how many systems the variant happens to have — which
    # is how the first cut earned "lots of white space". Fitting the card to its own stack makes
    # that structural rather than a value to keep re-tuning per variant.
    card_l = round(w * area.left)
    card_r = w - round(w * area.right)
    # Was `h - h*area.bottom` (0.88h at 16:9), which is the frame edge and not where a caption
    # lands. That is what put this card's own closing question at 0.73h, directly under the burned
    # caption. See `_text_band`.
    band_t, band_b = _text_band(h, area)
    pad = round((card_r - card_l) * 0.045)
    x0 = card_l + pad
    x1 = card_r - pad
    inner_w = x1 - x0

    overline_font = _font(faces.label, round(h * 0.042))
    badge_font = _font(faces.label, round(h * 0.040))
    label_font = _font(faces.label, round(h * 0.046))
    old_font = _font(faces.body, round(h * 0.062))
    new_font = _font(faces.heading, round(h * 0.078))
    sys_font = _font(face, round(h * _PAYLOAD_MIN_H_FRAC))
    note_font = _font(faces.body, round(h * 0.040))
    ask_font = _font(faces.body, round(h * 0.046))

    held = spec.wrote_index < 0
    n_frames = _frame_count(fps, duration_s)
    n_sys = len(spec.systems)

    # ── the content stack, measured once ────────────────────────────────────────────────────
    # Offsets are relative to the card's top edge, so the same numbers drive both the card's
    # height and every element's position — they cannot drift apart the way two hand-kept
    # coordinate sets do.
    sys_h = round(h * 0.124)
    sys_gap = round(h * 0.018)
    box_w = (inner_w - sys_gap * (n_sys - 1)) // n_sys
    dy_overline = pad
    dy_rule = dy_overline + round(h * 0.086)
    dy_label = dy_rule + round(h * 0.046)
    dy_old = dy_label + round(h * 0.070)
    dy_new = dy_old + (round(h * 0.098) if spec.old_value else round(h * 0.030))
    dy_value_end = dy_new + round(h * 0.090)
    dy_sys = dy_value_end + round(h * 0.052)  # the reach the connectors draw across
    dy_ask = dy_sys + sys_h + round(h * 0.040)
    card_h = dy_ask + round(h * 0.050) + pad

    # The card must stay INSIDE the caption safe band, not merely start at its top: a stack that
    # overruns pushes its own border down through the band and a burned caption then lands on the
    # card. Overflow is squeezed out of the inter-element gaps, which is where the slack is —
    # never out of the type, which is floored by _PAYLOAD_MIN_H_FRAC for a reason.
    band_h = band_b - band_t
    if card_h > band_h:
        squeeze = band_h / card_h
        dy_rule = round(dy_rule * squeeze)
        dy_label = round(dy_label * squeeze)
        dy_old = round(dy_old * squeeze)
        dy_new = round(dy_new * squeeze)
        dy_value_end = round(dy_value_end * squeeze)
        dy_sys = round(dy_sys * squeeze)
        dy_ask = round(dy_ask * squeeze)
        card_h = band_h

    card_t = band_t + max(0, (band_h - card_h) // 2)
    card_b = card_t + card_h

    # The value's row is reserved from frame zero so nothing reflows when it arrives — which means
    # the row sits empty until TYPE_START, and that emptiness is the frame's weakest moment. Hence
    # a tight read band: the incoming value is on screen by roughly the halfway point of even a
    # 3-second shot, rather than the two-thirds mark the first timing produced.
    motion = resolve_motion(kit)
    ground = _backdrop(w, h, palette)
    frames: list[Image.Image] = []
    for i in range(n_frames):
        t = i / (n_frames - 1) if n_frames > 1 else 1.0
        img = ground.copy()
        _panel(img, (card_l, card_t, card_r, card_b), palette, alpha=1.0, radius_frac=RADIUS["md"])
        draw = ImageDraw.Draw(img)

        wrote_t = _ease_in_out(_window(t, WROTE_START, WROTE_END))
        _draw_record_header(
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
        )

        # ── the field: the one thing that changes, and the largest thing in frame ───────────
        _draw_record_field(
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
        )
        # ── the systems of record, beneath: how many places this one answer touched ─────────
        value_bottom = card_t + dy_value_end
        sys_y = card_t + dy_sys
        draw = _draw_systems_row(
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
        )

        # ── the identity line — the punchline, last ─────────────────────────────────────────
        ask_t = _ease_in_out(_window(t, ASK_START, ASK_END))
        if ask_t > 0:
            _draw_record_ask(
                draw, spec, x0, x1, card_t, dy_ask, ask_t, ask_font, canvas_rgb, dim_rgb, accent_rgb
            )

        frames.append(img)

    return _write_frames(frames, out_dir, prefix=spec.prefix)
