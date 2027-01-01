"""Tests for deterministic cartoon mouth shape (viseme) generation.

PRD 2026-10-21 Phase 3.
Rules:
- 6 cartoon visemes: closed, slight, wide, o, u, teeth
- Bilabial closures (M, B, P) must produce "closed"
- Fricatives (F, V) produce "teeth"
- Energy scaling: silence or low energy forces "closed"
- Pure Python, deterministic
"""

from __future__ import annotations

from gtm_core.screen_ui.mouth_shapes import (
    CARTOON_VISEMES,
    generate_mouth_track,
    phoneme_to_viseme,
)


def test_cartoon_visemes_vocabulary():
    assert CARTOON_VISEMES == ("closed", "narrow", "open", "wide", "round", "teeth")


def test_bilabial_closure():
    # M, B, P must produce closed mouth
    for p in ["M", "B", "P", "m", "b", "p"]:
        assert phoneme_to_viseme(p) == "closed"


def test_labiodental_teeth():
    for p in ["F", "V", "f", "v"]:
        assert phoneme_to_viseme(p) == "teeth"


def test_vowel_visemes():
    # Rounded vowels -> "round"
    for p in ["O", "OW", "AO", "U", "UW", "W"]:
        assert phoneme_to_viseme(p) == "round"

    # Vowels scaled by energy
    for p in ["AA", "AE", "AH", "AY", "AW", "EH"]:
        assert phoneme_to_viseme(p, energy=0.1) == "narrow"
        assert phoneme_to_viseme(p, energy=0.4) == "open"
        assert phoneme_to_viseme(p, energy=0.8) == "wide"

    # Consonants
    for p in ["D", "T", "S", "Z", "N", "L"]:
        assert phoneme_to_viseme(p, energy=0.2) == "narrow"
        assert phoneme_to_viseme(p, energy=0.5) == "open"


def test_silence_forces_closed():
    # Even if phoneme is wide, low energy / silence forces closed
    assert phoneme_to_viseme("AA", energy=0.005, silence_threshold=0.01) == "closed"
    assert phoneme_to_viseme("AA", energy=0.8, silence_threshold=0.01) == "wide"


def test_generate_mouth_track_timeline():
    fps = 30
    duration_s = 2.0
    phonemes = [
        {"start_s": 0.0, "end_s": 0.5, "phoneme": "M"},  # 0 - 0.5s -> closed
        {"start_s": 0.5, "end_s": 1.0, "phoneme": "AA"},  # 0.5 - 1.0s -> wide (default energy 1.0)
        {"start_s": 1.0, "end_s": 1.5, "phoneme": "OW"},  # 1.0 - 1.5s -> round
        {"start_s": 1.5, "end_s": 2.0, "phoneme": "F"},  # 1.5 - 2.0s -> teeth
    ]
    track = generate_mouth_track(duration_s=duration_s, fps=fps, phonemes=phonemes)

    assert len(track) == 60
    assert track[0]["viseme"] == "closed"
    assert track[14]["viseme"] == "closed"  # ~0.467s
    assert track[15]["viseme"] == "wide"  # 0.5s (start of AA with energy 1.0)
    assert track[35]["viseme"] == "round"  # ~1.16s
    assert track[50]["viseme"] == "teeth"  # ~1.66s


def test_generate_mouth_track_deterministic():
    phonemes = [{"start_s": 0.0, "end_s": 1.0, "phoneme": "AA"}]
    t1 = generate_mouth_track(duration_s=1.0, fps=24, phonemes=phonemes)
    t2 = generate_mouth_track(duration_s=1.0, fps=24, phonemes=phonemes)
    assert t1 == t2
