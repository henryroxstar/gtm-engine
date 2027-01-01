"""Eval-directory resolution: where labels, holdouts, sheets and drafted cells live.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (paths helpers).
"""

from __future__ import annotations

from pathlib import Path

from ..judge_calibration import newest_holdout_passed
from ..paths import _safe_segment, resolve_content_root

__all__ = [
    "DRAFTS_DIRNAME",
    "DRAFT_SPEC_NAME",
    "DRAFT_CSV_NAME",
    "draft_cell_dirs",
    "evals_dir",
    "is_calibrated",
    "sealed_holdouts",
]


def evals_dir(profile: str, content_root: Path | None = None) -> Path:
    """``content/<profile>/prospects/evals/`` — the one writable location for labels,
    holdouts, and sheets (§R9: PII stays under content/, never in code/tests/docs). Every
    segment passes through :func:`_safe_segment`, so a traversal-shaped profile name fails
    closed here exactly as it does in :mod:`gtm_core.paths`'s other resolvers."""
    root = content_root if content_root is not None else resolve_content_root()
    return root / _safe_segment(profile, "profile") / "prospects" / "evals"


def sealed_holdouts(profile: str, content_root: Path | None = None) -> list[Path]:
    """Every sealed holdout on disk for ``profile``, newest first. Empty means **this judge
    has never been measured against a human label**.

    The one question a caller must be able to ask cheaply before believing a verdict, and
    until 2026-08-27 nothing could ask it: the judge scored, wrote records, and returned a
    tidy ``{"verdicts": {...}}`` payload whether or not any holdout existed. It never did —
    for any profile — so every verdict the system had ever produced was unvalidated, and
    indistinguishable from a validated one at every layer that consumed it.

    Deliberately a file-existence check and nothing more. Whether a holdout that *does*
    exist is any good (large enough, class-balanced, free of prefilled rows) is
    :func:`verify_holdout`'s job, and is a different and stricter question. This answers
    only "has anyone ever tried", because that was the one being silently answered "yes".
    """
    d = evals_dir(profile, content_root)
    if not d.is_dir():
        return []
    # Sorted by the date in the filename, not mtime: a fresh clone, a `cp -r`, or a
    # restore rewrites every mtime at once and would silently reorder the history.
    return sorted(d.glob("*-holdout.json"), key=lambda p: p.name, reverse=True)


def is_calibrated(profile: str, content_root: Path | None = None) -> bool:
    """Whether the NEWEST sealed holdout for ``profile`` carries a score record that says PASS.

    Until 2026-09-03 this was ``bool(sealed_holdouts(...))`` — a holdout's mere existence made
    every judge record ``calibrated: true`` and let ``account_integrity`` obey its drops, even
    after the 2026-09-01 run FAILED all four bars against that very holdout. Now ``score``
    persists its verdict beside the holdout (:mod:`gtm_core.judge_calibration`), bound to the
    holdout's bytes; no record, a failed or provisional run, an older holdout's record, or a
    re-edited holdout all read as False — the direction in which the judge only ranks.
    """
    return newest_holdout_passed(sealed_holdouts(profile, content_root))


#: A drafted cell is a ``spec.md`` + ``rows.csv`` pair under ``evals/drafts/<cell-slug>/`` —
#: the same two files a staged sequence has, minus the sequencer. The names live here, beside
#: :func:`evals_dir`, because more than one module has to find them: the sheet builder samples
#: them and the message-axis audit counts them. Two copies of a path is how the two tools end
#: up disagreeing about which cells exist.
DRAFTS_DIRNAME = "drafts"
DRAFT_SPEC_NAME = "spec.md"
DRAFT_CSV_NAME = "rows.csv"


def draft_cell_dirs(profile: str, content_root: Path | None = None) -> list[tuple[str, Path, Path]]:
    """Every complete drafted cell as ``(slug, spec_path, csv_path)``, sorted by slug.

    A cell missing either file is skipped rather than reported: the directory is a working
    area, and a half-written cell is a draft in progress, not a defect to fail a run on.
    """
    root = evals_dir(profile, content_root) / DRAFTS_DIRNAME
    if not root.is_dir():
        return []
    out: list[tuple[str, Path, Path]] = []
    for cell_dir in sorted(root.iterdir()):
        if not cell_dir.is_dir():
            continue
        spec_path = cell_dir / DRAFT_SPEC_NAME
        csv_path = cell_dir / DRAFT_CSV_NAME
        if spec_path.is_file() and csv_path.is_file():
            out.append((cell_dir.name, spec_path, csv_path))
    return out
