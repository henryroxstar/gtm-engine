"""Deterministic cartoon mouth shape (viseme) generation (PRD 2026-10-21 Phase 3).

Maps phoneme windows and audio RMS levels into a standard 6-shape cartoon viseme set:
("closed", "slight", "wide", "o", "u", "teeth").

Pure Python: never executes ffmpeg or ffprobe, respecting module boundary rules.
"""

from __future__ import annotations

import re
from typing import Any

CARTOON_VISEMES: tuple[str, ...] = ("closed", "narrow", "open", "wide", "round", "teeth")

_CLOSED = frozenset({"M", "B", "P"})
_TEETH = frozenset({"F", "V"})
_ROUND = frozenset({"O", "OW", "AO", "U", "UW", "W"})
_VOWELS = frozenset({"AA", "AE", "AH", "AY", "AW", "EH", "IH", "IY", "ER"})


def normalize_phoneme(phoneme: str) -> str:
    """Normalize phoneme by uppercasing and stripping digits (stress marks)."""
    return re.sub(r"\d+", "", phoneme.strip().upper())


def phoneme_to_viseme(phoneme: str, *, energy: float = 1.0, silence_threshold: float = 0.01) -> str:
    """Map a phoneme and energy level to one of the 6 cartoon visemes."""
    if energy < silence_threshold:
        return "closed"

    p = normalize_phoneme(phoneme)
    if p in _CLOSED:
        return "closed"
    if p in _TEETH:
        return "teeth"
    if p in _ROUND:
        return "round"
    if p in _VOWELS:
        if energy < 0.2:
            return "narrow"
        if energy < 0.6:
            return "open"
        return "wide"
    return "narrow" if energy < 0.4 else "open"


def generate_mouth_track(
    *,
    duration_s: float,
    fps: int = 30,
    phonemes: list[dict[str, Any]] | None = None,
    energy_track: list[tuple[float, float]] | None = None,
    silence_threshold: float = 0.01,
) -> list[dict[str, Any]]:
    """Produce a deterministic per-frame viseme timeline for cartoon mouths."""
    if fps <= 0:
        raise ValueError(f"fps must be > 0, got {fps}")
    if duration_s <= 0:
        raise ValueError(f"duration_s must be > 0, got {duration_s}")

    num_frames = round(duration_s * fps)
    phoneme_list = phonemes or []

    # Sort phonemes by start time
    sorted_phonemes = sorted(phoneme_list, key=lambda x: x.get("start_s", 0.0))

    track: list[dict[str, Any]] = []
    p_idx = 0

    for frame_idx in range(num_frames):
        t = frame_idx / fps

        # Advance phoneme pointer
        while (
            p_idx + 1 < len(sorted_phonemes) and sorted_phonemes[p_idx + 1].get("start_s", 0.0) <= t
        ):
            p_idx += 1

        active_p: str = ""
        if sorted_phonemes and p_idx < len(sorted_phonemes):
            cur = sorted_phonemes[p_idx]
            if cur.get("start_s", 0.0) <= t <= cur.get("end_s", float("inf")):
                active_p = cur.get("phoneme", "")

        # Check energy if provided
        energy = 1.0
        if energy_track:
            # Find nearest energy sample
            # samples are (time_s, rms_val)
            nearest = min(energy_track, key=lambda sample: abs(sample[0] - t), default=None)
            if nearest is not None:
                energy = nearest[1]

        viseme = phoneme_to_viseme(active_p, energy=energy, silence_threshold=silence_threshold)
        track.append(
            {
                "frame": frame_idx,
                "time_s": round(t, 3),
                "viseme": viseme,
            }
        )

    return track
