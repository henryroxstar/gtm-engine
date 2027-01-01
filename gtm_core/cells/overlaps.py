"""List overlap and reply-cell resolution over the enrolled cell map.

Split from cells.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import csv
from pathlib import Path

from gtm_core.linters.outreach import seat_of
from gtm_core.paths import _safe_segment
from gtm_core.prospects_consolidate import _prospects_dir

from .identity import BASE_OVERLAY, UNKNOWN, _resolver_overlay, cell_id, load_cell_map, variant_of

__all__ = [
    "list_overlaps",
    "email_index",
    "resolve_reply_cell",
]


def list_overlaps(profile: str, content_root: Path | None = None) -> list[dict]:
    """Addresses enrolled in more than one registered list — the duplicate-enrolment defect
    ``email_index``'s first-claim rule hides. Reported as counts per list pair, never as
    addresses (PII stays under content/)."""
    base = _prospects_dir(profile, content_root) / "sequences"
    seen: dict[str, str] = {}
    pairs: dict[tuple[str, str], int] = {}
    for src in load_cell_map(profile, content_root):
        csv_path = base / _safe_segment(src["csv"], "csv")
        if not csv_path.is_file():
            continue
        with csv_path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                email = (row.get("email") or "").strip().lower()
                if not email:
                    continue
                if email in seen and seen[email] != src["csv"]:
                    key = (seen[email], src["csv"])
                    pairs[key] = pairs.get(key, 0) + 1
                else:
                    seen.setdefault(email, src["csv"])
    return [{"first": a, "also_in": b, "emails": n} for (a, b), n in sorted(pairs.items())]


def email_index(profile: str, content_root: Path | None = None) -> dict[str, str]:
    """``lowercased email -> cell_id`` across every enrolment list in the cell map.

    The join key for attributing a provider reply to a cell. An address enrolled in
    two lists maps to the FIRST list that claims it and is not silently overwritten —
    a duplicate enrolment is a list defect, and letting the last writer win would hide
    it while quietly moving a reply between cells.
    """
    base = _prospects_dir(profile, content_root) / "sequences"
    index: dict[str, str] = {}
    for src in load_cell_map(profile, content_root):
        csv_path = base / _safe_segment(src["csv"], "csv")
        if not csv_path.is_file():
            continue
        variant = variant_of(src["spec"])
        with csv_path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                email = (row.get("email") or row.get("Email") or "").strip().lower()
                if not email or email in index:
                    continue
                segment = (row.get("segment") or UNKNOWN).strip().lower() or UNKNOWN
                resolved_seat = (
                    seat_of(row.get("title") or "", profile, overlay=_resolver_overlay(src))
                    or (row.get("seat") or UNKNOWN).strip().lower()
                )
                index[email] = cell_id(
                    segment,
                    resolved_seat,
                    variant,
                    src.get("overlay") or BASE_OVERLAY,
                )
    return index


def resolve_reply_cell(
    reply_email: str | None,
    profile: str,
    content_root: Path | None = None,
) -> str | None:
    """Resolve a reply email back to its expected ``cell_id``.

    Uses ``cells.toml`` to find registered enrolment CSVs (such as
    ``<sequence>-enrolled.csv``) and specs, mapping the replying address
    to the (overlay, segment, seat, variant) learning cell it was sent from.

    Returns ``None`` if the email is not enrolled in any registered sequence,
    or if ``cells.toml`` is absent / empty.
    """
    clean_email = (reply_email or "").strip().lower()
    if not clean_email:
        return None
    index = email_index(profile, content_root)
    return index.get(clean_email)
