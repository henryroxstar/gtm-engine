"""Beat-clocked timeline solver for music remixes (PRD 2026-10-21 Phase 4).

Solves shot durations against musical BPM and beat onsets rather than spoken voice lines.
"""

from __future__ import annotations

from typing import Any


def solve_beat_timeline(
    *,
    shots: list[dict[str, Any]],
    bpm: float = 120.0,
    downbeat_s: float = 0.0,
    beats: list[float] | None = None,
) -> dict[str, Any]:
    """Calculate shot durations and start times aligned to musical beats."""
    if bpm <= 0:
        raise ValueError(f"bpm must be > 0, got {bpm}")

    beat_interval = 60.0 / bpm
    current_time = max(0.0, downbeat_s)

    planned_shots: list[dict[str, Any]] = []

    for s in shots:
        sid = s["id"]
        if "beats" in s:
            num_beats = float(s["beats"])
            dur = num_beats * beat_interval
        elif "dur_s" in s:
            dur = float(s["dur_s"])
            num_beats = dur / beat_interval
        elif "dur" in s:
            dur = float(s["dur"])
            num_beats = dur / beat_interval
        else:
            num_beats = 4.0
            dur = num_beats * beat_interval

        start_s = current_time
        end_s = start_s + dur
        current_time = end_s

        raw_kind = s.get("kind", "G")
        kind = "G" if raw_kind == "graphic" else raw_kind
        planned_shots.append(
            {
                "id": sid,
                "kind": kind,
                "start_s": round(start_s, 3),
                "dur": round(dur, 3),
                "end_s": round(end_s, 3),
                "beats": round(num_beats, 2),
                "section": s.get("section"),
                "file": s.get("file"),
            }
        )

    return {
        "mode": "beat",
        "bpm": bpm,
        "beat_interval_s": round(beat_interval, 4),
        "downbeat_s": round(downbeat_s, 3),
        "total_s": round(current_time, 3),
        "shots": planned_shots,
    }
