"""Caption screen segmentation: even apportionment, per-shot windows, real word timings,
and the Article 50 disclosure overlay. Split from captions.py (PRD-101 PI-R4.1 Batch 6.8).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..word_timing import WordTiming

__all__ = [
    "DEFAULT_DISCLOSURE_HOLD_S",
    "Screen",
    "split_screens",
    "with_disclosure",
    "split_screens_segmented",
    "split_screens_from_word_timings",
]


#: Default hold, in seconds, for a disclosure line burned onto an asset's own final frames
#: (see with_disclosure). Long enough to read once, short enough to stay inside a real caption
#: beat rather than reading as a dedicated "outro" segment.
DEFAULT_DISCLOSURE_HOLD_S = 2.5


@dataclass(frozen=True)
class Screen:
    text: str
    start_s: float
    end_s: float
    estimated: bool = False


def split_screens(
    text: str,
    *,
    max_words: int = 4,
    total_s: float | None = None,
) -> list[Screen]:
    """Split raw caption text into ~max_words-word screens. When total_s is given, screen
    durations are apportioned evenly across it (estimated=True) — real per-word timing (Reap
    transcribe, Phase E) supersedes this and is not estimated."""
    words = text.split()
    if not words:
        return []
    chunks = [words[i : i + max_words] for i in range(0, len(words), max_words)]
    if total_s is None:
        return [Screen(text=" ".join(c), start_s=0.0, end_s=0.0, estimated=True) for c in chunks]

    per_screen = total_s / len(chunks)
    screens = []
    for i, c in enumerate(chunks):
        start = round(i * per_screen, 3)
        end = round((i + 1) * per_screen, 3) if i < len(chunks) - 1 else round(total_s, 3)
        screens.append(Screen(text=" ".join(c), start_s=start, end_s=end, estimated=True))
    return screens


def with_disclosure(
    screens: list[Screen],
    line: str,
    *,
    total_s: float,
    hold_s: float = DEFAULT_DISCLOSURE_HOLD_S,
) -> list[Screen]:
    """Append ONE more Screen carrying a required disclosure line (EU AI Act Article 50), held
    over the LAST ``hold_s`` seconds of the asset's OWN existing runtime — an overlay on real
    frames that are already there, never a separately appended segment.

    This is the direct fix for the "black disclosure card" defect: the earlier ad-hoc pipeline
    appended a 2s black card after the finished video, which cost runtime with no content in it
    (12% of a 15s asset) and read as dead air killing the loop. Since a caption is just an
    overlay on
    frames that already exist, disclosure needs no extra runtime at all — it rides on the video's
    own closing seconds.

    ``total_s`` is the asset's total duration and is REQUIRED (not inferred) — this function has
    no way to know the real duration on its own, and a wrong guess would either clip the
    disclosure off-screen or place it mid-video. Raises ``ValueError`` for a non-positive
    ``total_s`` rather than silently placing a disclosure screen with a negative or zero-length
    window.  A ``hold_s`` longer than ``total_s`` clamps to the whole asset (``start_s=0``) rather
    than raising — a very short asset still gets full disclosure coverage, it just isn't a clean
    2.5s window.

    Returns ``screens`` unchanged (a new list, not mutated in place) when ``line`` is falsy — no
    disclosure required, nothing appended.
    """
    if not line:
        return list(screens)
    if total_s <= 0:
        raise ValueError(f"total_s must be positive to place a disclosure screen, got {total_s!r}")
    start = max(0.0, total_s - hold_s)
    # Clear the window first. Appending without truncating draws the disclosure ON TOP of whatever
    # caption still runs there — verified 2026-08-19, where the closing caption and "Made with AI.
    # Reviewed and posted by a human." rendered over each other into an unreadable stack. That is
    # not a cosmetic bug: Article 50 disclosure is the one line that must stay legible, and
    # `validate_disclosure` checks the TEXT is present, never that it can be read.
    kept: list[Screen] = []
    for sc in screens:
        if sc.start_s >= start:
            continue  # entirely inside the disclosure window
        if sc.end_s > start:
            sc = replace(sc, end_s=round(start, 3))
        kept.append(sc)
    return [
        *kept,
        Screen(text=line, start_s=round(start, 3), end_s=round(total_s, 3), estimated=False),
    ]


def split_screens_segmented(segments: list[dict], *, max_words: int = 4) -> list[Screen]:
    """Split per-shot caption lines, each inside its OWN time window.

    :func:`split_screens` chunks one concatenated blob and apportions it evenly across the asset.
    That is right for a single-clip script and wrong for a shot list: the chunk boundaries fall
    wherever every fourth word lands, so a screen straddles two shots' captions and reads as a
    fragment of each. Verified 2026-08-19 on a six-shot asset, where "IT CANCELLED SOMEONE ELSE'S
    SPOT" and "NOBODY HAD LOCKED THAT DOOR" rendered as "...ELSE'S SPOT NOBODY HAD", over a shot
    whose voice-over was saying neither.

    Each segment is ``{"text": str, "start_s": float, "end_s": float}`` — the shot's own window,
    so caption and voice-over stay in step by construction rather than by even division.
    """
    screens: list[Screen] = []
    for seg in segments:
        text = str(seg.get("text", "") or "").strip()
        start = float(seg["start_s"])
        end = float(seg["end_s"])
        if not text or end <= start:
            continue
        words = text.split()
        # Balance the chunks instead of taking max_words until the tail runs out. Fixed-size
        # chunking leaves an orphan: a 5-word line splits 4+1 and the last screen is one word held
        # for half the shot ("DOOR", "SPOT", "ACTING" — observed 2026-08-19). Same screen count,
        # evenly filled.
        n_chunks = max(1, -(-len(words) // max_words))
        base, extra = divmod(len(words), n_chunks)
        chunks, cut = [], 0
        for i in range(n_chunks):
            size = base + (1 if i < extra else 0)
            chunks.append(words[cut : cut + size])
            cut += size
        per = (end - start) / len(chunks)
        for i, c in enumerate(chunks):
            a = start + i * per
            b = end if i == len(chunks) - 1 else start + (i + 1) * per
            screens.append(
                Screen(text=" ".join(c), start_s=round(a, 3), end_s=round(b, 3), estimated=True)
            )
    return screens


def split_screens_from_word_timings(
    word_timings: list[WordTiming], *, max_words: int = 4
) -> list[Screen]:
    """Group real per-word timings (e.g. Reap ``transcribe`` output) into ~max_words-word
    screens. Unlike :func:`split_screens`'s ``total_s`` path, each screen's ``start_s``/``end_s``
    come from its own first/last word's REAL timing, not an even apportionment across the whole
    duration — ``estimated`` is therefore ``False``. Empty input returns no screens."""
    if not word_timings:
        return []
    chunks = [word_timings[i : i + max_words] for i in range(0, len(word_timings), max_words)]
    screens = []
    for chunk in chunks:
        text = " ".join(w.word for w in chunk)
        screens.append(
            Screen(text=text, start_s=chunk[0].start_s, end_s=chunk[-1].end_s, estimated=False)
        )
    return screens
