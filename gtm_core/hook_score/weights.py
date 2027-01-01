"""Hook-score weights: defaults, bands, persistence and score/override recording.

Split from hook_score.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .. import outcomes as oc
from ..paths import _safe_segment

__all__ = [
    "DEFAULT_WEIGHTS",
    "_MIN_PRIOR_IMPRESSIONS",
    "_BAND_HIGH",
    "_BAND_MEDIUM",
    "_BAND_LOW",
    "_RETENTION_MAX",
    "ScoreResult",
    "ScoreError",
    "_weights_path",
    "load_weights",
    "save_weights",
    "record_score",
    "record_override",
]


#: Default conservative weights (must sum to 1.0).
DEFAULT_WEIGHTS: dict[str, float] = {
    "retention": 0.35,
    "prior": 0.35,
    "pattern": 0.30,
}

#: Minimum impressions before a hook×format prior is considered reliable.
_MIN_PRIOR_IMPRESSIONS = 500

#: Score thresholds per band.
_BAND_HIGH = 80

_BAND_MEDIUM = 60

_BAND_LOW = 40

#: Maximum Part A retention score.
_RETENTION_MAX = 14


@dataclass(frozen=True)
class ScoreResult:
    """Composite hook score report."""

    hook_id: str
    format: str
    score: int  # 0–100 blended score
    band: str  # high | medium | low | uncertain
    components: dict[str, int]  # retention / prior / pattern on 0–100
    weakest_dim: str
    fix: str
    prior_has_data: bool = True  # False iff the band is "uncertain" purely for cold-start

    # (no hook×format prior — see _compute_prior). Distinguishes the bootstrap case, where
    # an override is meaningful, from a genuine low-confidence score, where it is not.


class ScoreError(ValueError):
    """Raised when a required input is missing or malformed."""


# --------------------------------------------------------------------------- #
# Weights
# --------------------------------------------------------------------------- #


def _weights_path(content_root: Path, profile: str) -> Path:
    return content_root / _safe_segment(profile, "profile") / "models" / "hook_score_weights.json"


def load_weights(
    content_root: Path,
    profile: str,
    *,
    defaults: dict[str, float] | None = None,
) -> dict[str, float]:
    """Load profile-local scoring weights, falling back to conservative defaults."""
    path = _weights_path(content_root, profile)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                weights = {k: float(v) for k, v in data.items() if k in DEFAULT_WEIGHTS}
                if len(weights) == len(DEFAULT_WEIGHTS):
                    total = sum(weights.values())
                    if abs(total - 1.0) < 1e-6:
                        return weights
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
    return dict(defaults or DEFAULT_WEIGHTS)


def save_weights(
    content_root: Path,
    profile: str,
    weights: dict[str, float],
) -> None:
    """Persist profile-local scoring weights."""
    path = _weights_path(content_root, profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(weights, indent=2), encoding="utf-8")


def record_score(
    content_root: Path,
    profile: str,
    result: ScoreResult,
    *,
    platform: str | None = None,
) -> None:
    """Append a ``hook_score`` row to ``outcomes.jsonl`` for later calibration.

    The row is tagged ``hook:<id>``, ``format:<format>``, and
    ``predictor_band:<band>`` so the distiller and calibration job can correlate
    score components with real performance. Score rows do not count as
    impressions or engagements — they are analytics metadata.
    """
    tags = [
        f"hook:{result.hook_id}",
        f"format:{result.format}",
        f"predictor_band:{result.band}",
    ]
    oc.append_outcome(
        content_root,
        profile,
        {
            "channel": platform or "unknown",
            "outcome": "hook_score",
            "value": 1,
            "tags": tags,
            "meta": {
                "score": result.score,
                "components": result.components,
                "weakest_dim": result.weakest_dim,
                "fix": result.fix,
            },
        },
    )


def record_override(
    content_root: Path,
    profile: str,
    result: ScoreResult,
    reason: str,
    *,
    platform: str | None = None,
) -> None:
    """Append an audited ``hook_score_override`` row for a cold-start bootstrap decision.

    This exists because the ``uncertain`` band is fail-closed **by design**
    (:func:`_band_for` returns it before any threshold comparison whenever
    ``prior_has_data`` is False — a deliberate anti-injection property, not a bug,
    and it must never be relaxed: see ``tests/test_hook_score.py::
    test_score_with_retention_and_no_prior_is_uncertain``). But a hook with zero
    outcome rows can *never* clear ``uncertain`` on its own merits, because a script
    rewrite cannot manufacture the 500 impressions ``_compute_prior`` requires — and
    those impressions can only accrue by publishing, which the gate is blocking. The
    band stays exactly what it was; this only records that a human, not the model,
    decided to proceed anyway, with a reason, the same way ``gtm_core.hooks``
    ``promote_hook``/``demote_hook``/``revive_hook`` require ``--evidence`` for their
    own fail-closed overrides.

    Raises ``ValueError`` if ``reason`` is blank, and if ``result.prior_has_data`` is
    True — an override is only meaningful for the cold-start case; a genuinely
    ``low``/``uncertain`` score from real signal has no "cold start" to bypass.
    """
    if not reason or not reason.strip():
        raise ValueError("--override-reason must not be blank — the decision must be audited")
    if result.prior_has_data:
        raise ValueError(
            "record_override is for the cold-start case only (prior_has_data=False); "
            f"this score has prior data (band={result.band!r}) — an override here would "
            "silently paper over a genuine low-confidence or low-quality score instead of "
            "the bootstrap deadlock it exists to fix"
        )

    tags = [
        f"hook:{result.hook_id}",
        f"format:{result.format}",
        "band_override:cold_start",
    ]
    oc.append_outcome(
        content_root,
        profile,
        {
            "channel": platform or "unknown",
            "outcome": "hook_score_override",
            "value": 1,
            "tags": tags,
            "meta": {
                "reason": reason.strip(),
                "score": result.score,
                "band": result.band,
                "components": result.components,
            },
        },
    )
