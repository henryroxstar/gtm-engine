"""Retention normalization and the model retention prompt/response contract.

Split from hook_score.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
import re
from typing import Any, cast

from .. import hooks as hk
from .weights import _RETENTION_MAX, ScoreError

__all__ = [
    "normalize_retention",
    "build_retention_prompt",
    "parse_retention_response",
]


# --------------------------------------------------------------------------- #
# Retention (model-facing helpers)
# --------------------------------------------------------------------------- #


def normalize_retention(raw: int) -> int:
    """Convert a Part A score (0–14) to a 0–100 scale."""
    return int(round(max(0, min(_RETENTION_MAX, raw)) * 100.0 / _RETENTION_MAX))


def build_retention_prompt(
    hook: hk.Hook,
    format: str,
    text: str,
    *,
    platform: str | None = None,
) -> str:
    """Build a ``brain_radar`` prompt that scores ``text`` against Part A of the rubric."""
    beat = next(
        (b for b in hook.opening_beats if b.format == format),
        None,
    )
    beat_note = ""
    if beat is not None:
        beat_note = (
            f"\nOpening beat for {format}: {beat.text or beat.video or beat.image or '(none)'}\n"
        )

    platform_note = f"Target platform: {platform}\n" if platform else ""

    return (
        "You are a short-form content retention grader. Score the following script/storyboard "
        "against Part A of the retention rubric.\n\n"
        "Rubric Part A — Retention craft (0–2 each, intro counts double, total 0–14):\n"
        "1. Intro retention (first ~3s) — states stakes, shows a result, or poses a live question. Weight double.\n"
        "2. Cold open — starts mid-action or mid-sentence, already inside the argument.\n"
        "3. Micro-retention beats — something changes at ~1s, ~3s, then every few seconds.\n"
        "4. Completion realism — length matches how much the idea actually needs.\n"
        "5. Silent legibility — lands with sound off; captions/text carry the claim.\n"
        "6. Payoff density — delivers the promised thing and earns a re-watch or save.\n\n"
        "Hook angle: " + hook.angle + "\n"
        "Payoff promise: "
        + hook.payoff_promise
        + "\n"
        + beat_note
        + platform_note
        + "\nScript/storyboard to score:\n---\n"
        + text
        + "\n---\n\n"
        "Return ONLY a JSON object with this exact shape (no markdown, no prose):\n"
        '{"part_a_score": <0-14 int>, "weakest_dims": ["dim1", "dim2"], "fix": "one-sentence fix"}'
    )


def parse_retention_response(text: str) -> dict[str, Any]:
    """Extract the JSON grading object from a model response.

    Tolerates JSON wrapped in markdown fences.
    """
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()

    # If there is prose around the JSON, grab the first JSON object.
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        text = match.group(0)

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ScoreError(f"retention response is not valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ScoreError("retention response JSON is not an object")

    raw = data.get("part_a_score")
    try:
        # A JSON scalar of unknown shape; the except below handles anything unconvertible.
        raw = int(cast("str | int | float", raw))
    except (TypeError, ValueError) as err:
        raise ScoreError(f"part_a_score is not an integer: {raw!r}") from err

    weakest = data.get("weakest_dims") or []
    if isinstance(weakest, str):
        weakest = [weakest]
    if not isinstance(weakest, list):
        weakest = []

    fix = data.get("fix") or "Revise the weakest retention dimensions."
    if not isinstance(fix, str):
        fix = str(fix)

    return {
        "part_a_score": raw,
        "weakest_dims": [str(w) for w in weakest],
        "fix": fix.strip(),
    }
