"""Profile path resolution, unverified-product marker and the shared refusal guards.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import run_scope
from ..paths import _safe_segment
from ..run_scope import ScopeError
from .validate import _keys

__all__ = [
    "_UNVERIFIED",
    "_DEFAULT_KEY_RE",
    "_unverified",
    "_profile_path",
    "_refuse_name_taken",
    "_require_proven",
]


# --- edit and remove (PRD-075 A1-R11, A1-R12) ----------------------------------------------------

_UNVERIFIED = "The change could not be proven to touch nothing but this product, so PROFILE.md was left as it was."

_DEFAULT_KEY_RE = re.compile(r"( *)default_product[ \t]*:.*")


def _unverified() -> ScopeError:
    return ScopeError("product-update-unverified", _UNVERIFIED)


def _profile_path(profiles_root: Path, profile: str) -> Path:
    try:
        return profiles_root / _safe_segment(profile, "profile") / "PROFILE.md"
    except ValueError:
        raise ScopeError(
            "profile-name-invalid", "That is not a valid company folder name."
        ) from None


def _refuse_name_taken(existing: list, slug: str, new_name: str, current_name: str) -> None:
    """A new name may not be another product's slug or name (a run would then resolve to two)."""
    if _keys(new_name, new_name) == _keys(current_name, current_name):
        return
    taken: set[str] = set()
    for p in existing:
        if str(p["slug"]) != slug:
            taken |= _keys(str(p["slug"]), str(p.get("name") or p["slug"]))
    if _keys(new_name, new_name) & taken:
        raise ScopeError(
            "product-exists", "A product with that id or name already exists in this company."
        )


def _require_proven(new_text: str, expected: dict) -> None:
    """The edited text, read by the reader a run uses, must be exactly ``expected``."""
    try:
        ok = run_scope._products_block(new_text) == expected
    except ScopeError:
        ok = False
    if not ok:
        raise _unverified()
