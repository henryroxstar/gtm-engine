"""Cell identity: cell ids, variants, the cell-map loader and lane indexes.

Split from cells.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import csv
import tomllib
from pathlib import Path

from gtm_core.linters.outreach import seat_of
from gtm_core.paths import _safe_segment
from gtm_core.prospects_consolidate import _prospects_dir

__all__ = [
    "UNKNOWN",
    "cells_map_path",
    "variant_of",
    "BASE_OVERLAY",
    "cell_id",
    "_resolver_overlay",
    "load_cell_map",
    "lane_by_sequence",
    "cells_by_sequence",
    "lane_index",
    "_enrolled_cells",
]


# The persona-axis resolver lives with the linter that enforces it. Importing it here
# (rather than re-deriving a seat map) is deliberate: two implementations of "which
# seat is this person" would drift, and the drift would be invisible — the page would
# report cells the gate never checked.

#: Cell dimension used when the CSV carries no segment for a row. Never guessed —
#: an unknown segment is reported as unknown so the gap is visible in the table.
UNKNOWN = "unknown"

#: Power/interval arithmetic lives in :mod:`gtm_core.power`, a stdlib-only leaf, and is
#: re-exported here so every existing caller (and ``tests/test_cells.py``, which reaches
#: them as ``cells.wilson`` / ``cells.detectable_lift``) is unchanged. Extracted 2026-09-21
#: because importing this module drags in the linter package, and a caller that
#: only wants to ask "is this n powered?" should not have to take that on. ONE
#: implementation: a second copy would let two modules disagree about whether the same n
#: supports the same claim.


def cells_map_path(profile: str, content_root: Path | None = None) -> Path:
    return _prospects_dir(profile, content_root) / "sequences" / "cells.toml"


def variant_of(spec: str) -> str:
    """The variant key for a spec file: its stem, minus the ``spec-`` prefix and any
    trailing ``-YYYY-MM-DD``.

    One spec file is one variant — the property the 2026-08-18 split established and
    that :mod:`gtm_core.linters.outreach` now depends on, since a spec holding
    two variants renders both against every row and mis-attributes the failures.
    """
    stem = Path(spec).stem
    if stem.startswith("spec-"):
        stem = stem[len("spec-") :]
    parts = stem.split("-")
    # Trailing ISO date: <...>-2026-08-18
    if len(parts) >= 4 and parts[-3].isdigit() and len(parts[-3]) == 4:
        parts = parts[:-3]
    return "-".join(parts) or stem


#: The overlay dimension's value for a run on the tenant's own targeting. Spelled rather
#: than left empty so a historical cell id stays readable and never silently changes identity
#: when the dimension was added — ``base:enterprise:cto:v1``, not ``:enterprise:cto:v1``.
BASE_OVERLAY = "base"


def cell_id(segment: str, seat: str | None, variant: str, overlay: str | None = None) -> str:
    """The unit of analysis: one audience, one message, under one targeting definition.

    ``overlay`` names the experiment overlay the run resolved against
    (:mod:`gtm_core.experiments`), or :data:`BASE_OVERLAY` for the tenant's live targeting.
    It is a full dimension rather than a tag because two cells differing ONLY in it are a
    clean ICP comparison — same audience description, same seat, same copy, two definitions
    of who to target — and :func:`_mark_comparability` can then say so without knowing
    anything about experiments.
    """
    ov = (overlay or BASE_OVERLAY).strip().lower() or BASE_OVERLAY
    return f"{ov}:{(segment or UNKNOWN).strip().lower()}:{seat or UNKNOWN}:{variant}"


def _resolver_overlay(src: dict) -> str | None:
    """The overlay to resolve this source's seats under, or ``None`` for the live vocabulary.

    A list built under an experiment may hold titles only that experiment's
    ``role-vocabulary.toml`` can seat; resolving them against the live file books every such
    row as ``unknown``. :data:`BASE_OVERLAY` is the spelled "no overlay", so it maps to
    ``None`` here rather than being handed to the resolver as a slug named ``base``.
    """
    ov = str(src.get("overlay") or "").strip().lower()
    return ov if ov and ov != BASE_OVERLAY else None


def load_cell_map(profile: str, content_root: Path | None = None) -> list[dict]:
    """The sequence → (csv, spec) join, from ``sequences/cells.toml``.

    Fail-closed: a missing or malformed file yields no sources rather than a guess.
    Guessing this join would attribute one seat's replies to another.
    """
    path = cells_map_path(profile, content_root)
    if not path.is_file():
        return []
    try:
        with path.open("rb") as fh:
            doc = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    out = []
    for row in doc.get("sequence", []):
        if row.get("id") and row.get("csv") and row.get("spec"):
            out.append(
                {
                    "sequence_id": row["id"],
                    "csv": row["csv"],
                    "spec": row["spec"],
                    "title": row.get("title", ""),
                    "campaign": row.get("campaign", ""),
                    # personalised | generic | repair. Optional; a missing lane reads as
                    # "unregistered" downstream, never as personalised.
                    "lane": str(row.get("lane", "") or "").strip().lower(),
                    # The experiment overlay this list was built under, if any. Absent means
                    # the tenant's live targeting, which is the overwhelming majority of rows
                    # and the reason the default is a value rather than a blank.
                    "overlay": str(row.get("overlay", "") or "").strip().lower() or BASE_OVERLAY,
                }
            )
    return out


def lane_by_sequence(profile: str, content_root: Path | None = None) -> dict[str, str]:
    """``sequence_id -> lane`` for every registered list that declares one."""
    out: dict[str, str] = {}
    for src in load_cell_map(profile, content_root):
        if src["lane"]:
            out.setdefault(src["sequence_id"], src["lane"])
    return out


def cells_by_sequence(profile: str, content_root: Path | None = None) -> dict[str, list[str]]:
    """``sequence_id -> [cell_id, …]`` — which cells a sequence's lists enrol. A sequence
    whose lists resolve to exactly one cell can take a ``cell:`` tag on an aggregate row."""
    base = _prospects_dir(profile, content_root) / "sequences"
    out: dict[str, list[str]] = {}
    for src in load_cell_map(profile, content_root):
        ids = out.setdefault(src["sequence_id"], [])
        for cid in _enrolled_cells(src, base, profile):
            if cid not in ids:
                ids.append(cid)
    return out


def lane_index(profile: str, content_root: Path | None = None) -> dict[str, str]:
    """``lowercased email -> lane``, first list to claim an address wins (as ``email_index``)."""
    base = _prospects_dir(profile, content_root) / "sequences"
    index: dict[str, str] = {}
    for src in load_cell_map(profile, content_root):
        if not src["lane"]:
            continue
        csv_path = base / _safe_segment(src["csv"], "csv")
        if not csv_path.is_file():
            continue
        with csv_path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                email = (row.get("email") or "").strip().lower()
                if email:
                    index.setdefault(email, src["lane"])
    return index


def _enrolled_cells(src: dict, base: Path, profile: str | None = None) -> dict[str, dict]:
    """Cell rows for one sequence, counted from its enrolment CSV."""
    csv_path = base / _safe_segment(src["csv"], "csv")
    variant = variant_of(src["spec"])
    cells: dict[str, dict] = {}
    if not csv_path.is_file():
        return cells
    with csv_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            segment = (row.get("segment") or UNKNOWN).strip().lower() or UNKNOWN
            seat = seat_of(row.get("title") or "", profile, overlay=_resolver_overlay(src))
            overlay = src.get("overlay") or BASE_OVERLAY
            cid = cell_id(segment, seat, variant, overlay)
            cell = cells.setdefault(
                cid,
                {
                    "cell_id": cid,
                    "overlay": overlay,
                    "segment": segment,
                    "seat": seat or UNKNOWN,
                    "variant": variant,
                    "sequence_id": src["sequence_id"],
                    "lane": src.get("lane") or "unregistered",
                    "enrolled": 0,
                    "suppressed": 0,
                },
            )
            cell["enrolled"] += 1
            if (row.get("suppression") or "").strip():
                cell["suppressed"] += 1
    for cell in cells.values():
        cell["sendable"] = cell["enrolled"] - cell["suppressed"]
    return cells
