"""Dossier depth: which research variant (if any) sits behind an account's Why Now.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (dossier depth section).
"""

from __future__ import annotations

from pathlib import Path

from ..paths import _safe_segment, resolve_content_root
from ..prospects_consolidate import (
    DOSSIER_GLOB_BRIEF,
    DOSSIER_GLOB_FULL,
    DOSSIER_GLOB_ONEPAGER,
    dossier_folder,
)

__all__ = ["DossierDepth", "classify_dossier_folder", "dossier_depth"]


# --- dossier depth ---------------------------------------------------------


class DossierDepth:
    NONE = "none"
    #: The prospecting-brief variant — by design skips fresh leadership re-verification.
    BRIEF = "brief"
    ONEPAGER = "onepager"
    #: The full ≤4-page dossier — the only variant that re-checks leadership (Step 4).
    FULL = "full"


def dossier_depth(
    profile: str, company: str, company_domain: str = "", content_root: Path | None = None
) -> str:
    """Which dossier variant (if any) exists for this account, checked cheapest-first
    so a ``full`` dossier is never misclassified as merely a brief. The folder is the
    one :func:`gtm_core.prospects_consolidate.dossier_folder` resolves; this classifies it.
    """
    has, folder_name, _ = dossier_folder(profile, company, company_domain, content_root)
    return classify_dossier_folder(profile, folder_name, content_root) if has else DossierDepth.NONE


def classify_dossier_folder(
    profile: str, folder_name: str, content_root: Path | None = None
) -> str:
    """Classify an already-located account folder, without re-running the folder scan.

    Split out so a caller that has already resolved the folder (the row audit does,
    for every account) classifies it with one filesystem walk instead of two — resolving
    the folder lists every account folder under the profile and reads the ledger.
    """
    if not folder_name:
        return DossierDepth.NONE
    root = content_root or resolve_content_root()
    # ``profile`` reaches here from --profile; guard it as a bare segment before it is
    # joined, exactly as the canonical accounts-dir helper does. Directory traversal
    # here is the highest-risk tenant error.
    folder = root / _safe_segment(profile, "profile") / "accounts" / folder_name
    if any(any(folder.glob(p)) for p in DOSSIER_GLOB_FULL):
        return DossierDepth.FULL
    if any(any(folder.glob(p)) for p in DOSSIER_GLOB_ONEPAGER):
        return DossierDepth.ONEPAGER
    if any(any(folder.glob(p)) for p in DOSSIER_GLOB_BRIEF):
        return DossierDepth.BRIEF
    return DossierDepth.NONE  # matched folder but no known glob hit — fail-closed, not assumed-full
