"""build_cells — the per-lane cell build with comparability marking.

Split from cells.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.prospects_consolidate import _prospects_dir

from ..power import Z_CONF, Z_POWER, detectable_lift, wilson  # noqa: E402,F401
from .identity import BASE_OVERLAY, _enrolled_cells, load_cell_map
from .overlaps import list_overlaps

__all__ = [
    "build_cells",
    "_by_lane",
    "_mark_comparability",
]


def build_cells(
    profile: str,
    content_root: Path | None = None,
    *,
    outcome_rows: list[dict] | None = None,
    baseline: float = 0.059,
) -> dict:
    """The cell table: enrolment from the CSVs, results from the outcomes ledger.

    ``outcome_rows`` is injected rather than read here so this stays testable and so
    the caller controls the time window. A row joins a cell by carrying ``cell:<id>``
    in its ``tags``.
    """
    from gtm_core.outcomes import (  # local import: keeps module import cheap
        ATTEMPT_OUTCOMES,
        MEETING_OUTCOMES,
        REPLY_OUTCOMES,
    )

    base = _prospects_dir(profile, content_root) / "sequences"
    sources = load_cell_map(profile, content_root)

    cells: dict[str, dict] = {}
    for src in sources:
        for cid, cell in _enrolled_cells(src, base, profile).items():
            if cid in cells:
                cells[cid]["enrolled"] += cell["enrolled"]
                cells[cid]["suppressed"] += cell["suppressed"]
                cells[cid]["sendable"] += cell["sendable"]
            else:
                cells[cid] = cell
    for cell in cells.values():
        cell.update({"sent": 0, "replied": 0, "positive": 0, "meetings": 0})

    for row in outcome_rows or []:
        outcome = str(row.get("outcome", "")).strip().lower()
        try:
            value = float(row.get("value", 1) or 0)
        except (TypeError, ValueError):
            value = 1.0
        for tag in row.get("tags") or []:
            if not isinstance(tag, str) or not tag.startswith("cell:"):
                continue
            cell = cells.get(tag[len("cell:") :])
            if cell is None:
                continue
            if outcome in ATTEMPT_OUTCOMES:
                cell["sent"] += value
            if outcome in REPLY_OUTCOMES:
                cell["replied"] += value
            if outcome == "positive_reply":
                cell["positive"] += value
            if outcome in MEETING_OUTCOMES:
                cell["meetings"] += value

    for cell in cells.values():
        sent = cell["sent"]
        cell["reply_rate"] = round(cell["replied"] / sent, 4) if sent else None
        ci = wilson(cell["replied"], sent)
        cell["ci95"] = [round(ci[0], 4), round(ci[1], 4)] if ci else None
        cell["detectable_lift"] = detectable_lift(sent or cell["sendable"], baseline)
        # Whether the cell can be compared with any other at all. Two cells that
        # differ in BOTH seat and variant are confounded by construction.
        cell["comparable_on"] = []

    ordered = sorted(
        cells.values(),
        key=lambda c: (c.get("overlay", BASE_OVERLAY), c["segment"], c["seat"], c["variant"]),
    )
    _mark_comparability(ordered)
    return {
        "profile": profile,
        "baseline": baseline,
        "sources": sources,
        "cells": ordered,
        "confounded": all(not c["comparable_on"] for c in ordered) and len(ordered) > 1,
        "by_lane": _by_lane(ordered, outcome_rows or []),
        "overlaps": list_overlaps(profile, content_root),
    }


def _by_lane(cells: list[dict], outcome_rows: list[dict]) -> dict[str, dict]:
    """The oracle the lane design exists for: reply rate per lane (personalised / repair /
    generic), with a Wilson interval. Cell-attributed rows are summed through their cells;
    an aggregate ``sent`` row that carries only ``lane:`` (a sequence spanning several
    cells) is counted once here and nowhere else."""
    from gtm_core.outcomes import ATTEMPT_OUTCOMES, REPLY_OUTCOMES  # local import, as above

    lanes: dict[str, dict] = {}

    def bucket(lane: str) -> dict:
        return lanes.setdefault(
            lane,
            {
                "lane": lane,
                "enrolled": 0,
                "sendable": 0,
                "sent": 0.0,
                "replied": 0.0,
                "positive": 0.0,
            },
        )

    for c in cells:
        b = bucket(c["lane"])
        for k in ("enrolled", "sendable", "sent", "replied", "positive"):
            b[k] += c[k]
    for row in outcome_rows:
        tags = [t for t in (row.get("tags") or []) if isinstance(t, str)]
        if any(t.startswith("cell:") for t in tags):
            continue  # already counted through its cell
        lane = next((t[len("lane:") :] for t in tags if t.startswith("lane:")), None)
        if not lane:
            continue
        outcome = str(row.get("outcome", "")).strip().lower()
        try:
            value = float(row.get("value", 1) or 0)
        except (TypeError, ValueError):
            value = 1.0
        b = bucket(lane)
        if outcome in ATTEMPT_OUTCOMES:
            b["sent"] += value
        if outcome in REPLY_OUTCOMES:
            b["replied"] += value
        if outcome == "positive_reply":
            b["positive"] += value
    for b in lanes.values():
        sent = b["sent"]
        b["reply_rate"] = round(b["replied"] / sent, 4) if sent else None
        ci = wilson(b["replied"], sent)
        b["ci95"] = [round(ci[0], 4), round(ci[1], 4)] if ci else None
    return dict(sorted(lanes.items()))


def _mark_comparability(cells: list[dict]) -> None:
    """Tag each pair of cells that differ in exactly one dimension.

    This is the honesty mechanism: if no two cells differ in exactly one dimension,
    nothing on the page can be read as a message result, and the table says so
    instead of inviting the comparison anyway.
    """
    for a in cells:
        for b in cells:
            if a is b:
                continue
            diffs = [d for d in ("overlay", "segment", "seat", "variant") if a[d] != b[d]]
            if len(diffs) == 1:
                entry = f"{diffs[0]} vs {b['cell_id']}"
                if entry not in a["comparable_on"]:
                    a["comparable_on"].append(entry)
