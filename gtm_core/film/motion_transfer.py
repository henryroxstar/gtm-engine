"""Motion transfer model resolution and pricing rules (PRD 2026-10-21 Movement Rule)."""

from __future__ import annotations

from typing import Any, Literal

GENJUTSU_MODEL = "hf_mult_motion_control"
KLING_IMAGE_TO_VIDEO = "kling_v3_pro_i2v"
KLING_MOTION_CONTROL = "kling_motion_control"

# Prices per 5-second chunk in credits (PRD §0 movement rule table)
CREDIT_RATES = {
    "hf_mult_motion_control_1080p": 100.0,
    "hf_mult_motion_control_720p": 35.0,
    "kling_v3_pro_i2v": 8.75,
}


class MotionRoutingError(Exception):
    """Raised when motion routing violates safety or pricing constraints."""


def resolve_remix_render_model(
    motion_level: Literal["still", "slow", "fast"] | str,
    *,
    face_drift: bool = False,
    resolution: Literal["1080p", "720p"] = "720p",
    requested_model: str | None = None,
    cost_source: str | None = None,
) -> dict[str, Any]:
    """Resolve render model, motion transfer requirement, and credit cost.

    Movement rule (PRD 2026-10-21):
    - Fast motion ("fast") with face_drift or fast dance moves requires motion transfer
      via Higgsfield Genjutsu `hf_mult_motion_control`.
    - Normal/still motion or without face drift routes to standard image-to-video (`kling_v3_pro_i2v`).
    - Kling motion_control is refused unless cost_source == "post-hoc-balance-delta".
    """
    if requested_model == KLING_MOTION_CONTROL:
        if cost_source != "post-hoc-balance-delta":
            raise MotionRoutingError(
                f"{KLING_MOTION_CONTROL} refused: lacks cost preflight and failed A/B testing. "
                "Only allowed when cost_source is 'post-hoc-balance-delta'."
            )
        return {
            "model": KLING_MOTION_CONTROL,
            "motion_transfer": True,
            "cost_source": cost_source,
            "credits_per_5s": None,
        }

    # Movement rule: fast motion or face drift triggers motion transfer
    needs_motion_transfer = face_drift or motion_level == "fast"

    if needs_motion_transfer:
        res = "1080p" if resolution == "1080p" else "720p"
        cost_key = f"hf_mult_motion_control_{res}"
        credits = CREDIT_RATES[cost_key]
        return {
            "model": GENJUTSU_MODEL,
            "motion_transfer": True,
            "resolution": res,
            "credits_per_5s": credits,
            "references": ["start_image", "motion_clip"],
        }

    return {
        "model": KLING_IMAGE_TO_VIDEO,
        "motion_transfer": False,
        "resolution": resolution,
        "credits_per_5s": CREDIT_RATES[KLING_IMAGE_TO_VIDEO],
    }
