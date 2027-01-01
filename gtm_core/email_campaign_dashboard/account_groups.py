"""Account worklist group membership rules and candidate staging."""

from __future__ import annotations

from ..account_folder import _squash, _strip_suffix
from ..lane_verdicts import LANE_VERDICTS
from ..slugify import slug

_SENDABLE = LANE_VERDICTS["generic"]


def _staged_candidates(m: dict) -> dict[str, dict]:
    """``email -> {sequences, admissible}`` for every row on a sequence's recipient list."""
    found: dict[str, set[str]] = {}
    for msg in m.get("messages") or []:
        label = msg.get("sequence_id") or "a sequence"
        for row in msg.get("list_rows") or []:
            email = (row.get("email") or "").strip().lower()
            if not email:
                continue
            entry = found.setdefault(email, set())
            if (row.get("verdict") or "").strip() in _SENDABLE:
                entry.add(label)
    return {
        email: {"sequences": tuple(sorted(seqs)), "admissible": bool(seqs)}
        for email, seqs in found.items()
    }


def _provider_enrolled(m: dict) -> dict[str, int]:
    """``sequence_id -> enrolled``, as the PROVIDER reported it — the only authority."""
    return {
        sq["sequence_id"]: int(sq.get("enrolled") or 0)
        for c in (m.get("campaigns") or {}).get("campaigns") or []
        for sq in c.get("sequences") or []
        if sq.get("sequence_id")
    }


def _pack_match(company: str, packs: set[str]) -> bool:
    """Does ``company`` own one of the folders in ``packs``?"""
    s = slug(company)
    if s in packs:
        return True
    squashed, stemmed = _squash(s), _strip_suffix(s)
    return any(_squash(p) == squashed or _strip_suffix(p) == stemmed for p in packs)


def _group_of(row: dict, packs: set[str], candidates: dict[str, dict]) -> str:
    """Which group this account belongs to. First match wins, and the order is the claim."""
    cand = candidates.get(row["email"].lower())
    if cand and cand["admissible"] and (row.get("verdict") or "") in _SENDABLE:
        return "staged"
    if _pack_match(row["company"], packs):
        return "pack"
    if row["verdict"] and row["verdict"] not in _SENDABLE:
        return "excluded"
    if not row["email"]:
        return "nocontact"
    if not row["named"]:
        return "handsend"
    return "held"
