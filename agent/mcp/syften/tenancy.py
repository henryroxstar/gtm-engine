"""Which tenant a Syften pull belongs to, and which of its matches that tenant owns.

The Syften account can be shared across tenants, so a pull returns every tenant's matches.
These helpers decide, before anything is written, whose tree a pull goes to and which rows
may go there.
"""

from __future__ import annotations

import json
import os
from typing import NamedTuple

from gtm_core.active_profile import read_active_marker
from gtm_core.paths import resolve_profiles_root

_NOTES = {
    "unenforced": (
        "UNENFORCED: this profile has no strict syften-filters.json, so the raw file holds "
        "every match the Syften account returned. If the account is shared, that includes "
        "other tenants' filters: read only rows whose filter this profile owns."
    ),
    "unreadable": (
        "The profile's syften-filters.json could not be parsed, so nothing was persisted "
        "(ownership unknown). Fix the file and pull again."
    ),
}


def safe_profile(profile: object) -> str | None:
    """A profile slug usable as one path segment, or None."""
    if not isinstance(profile, str) or not profile:
        return None
    # profile is a server-issued/config value, not free-form input, but guard it anyway.
    if "/" in profile or "\\" in profile or profile in (".", ".."):
        return None
    return profile


def active_profile() -> str | None:
    """The tenant this pull belongs to: ``GTM_PROFILE`` (set per session by the engine), else
    the desktop session's active-profile marker. Resolved at call time, so a desktop session
    follows the operator's active profile instead of a profile pinned in ``.mcp.json``."""
    env = os.environ.get("GTM_PROFILE")
    if env:
        return safe_profile(env)
    return safe_profile(read_active_marker())


def partition(matches: list[dict], profile: str) -> tuple[list[dict], int, str]:
    """Keep only the matches this tenant owns. Returns ``(kept, dropped, status)``.

    Ownership is declared in ``profiles/<profile>/knowledge/syften-filters.json`` (the same
    file ``gtm_core.community_signal.score`` reads). ``status`` is:

    - ``enforced``: the file is strict; only rows whose ``filter`` is a key of it are kept.
    - ``unenforced``: no file, or ``strict`` is false; every row is kept (the caller says so).
    - ``unreadable``: the file exists but cannot be parsed. Ownership is unknown, so nothing
      is kept: falling open here would write another tenant's rows into this tree.
    """
    path = resolve_profiles_root() / profile / "knowledge" / "syften-filters.json"
    if not path.is_file():
        return matches, 0, "unenforced"
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = None
    filters = cfg.get("filters") if isinstance(cfg, dict) else None
    strict = cfg.get("strict", False) if isinstance(cfg, dict) else None
    if not isinstance(filters, dict) or not isinstance(strict, bool):
        return [], len(matches), "unreadable"
    if not strict:
        return matches, 0, "unenforced"
    kept = [m for m in matches if str(m.get("filter", "")) in filters]
    return kept, len(matches) - len(kept), "enforced"


class Scoped(NamedTuple):
    """One pull, narrowed to the tenant it belongs to."""

    kept: list[dict]
    dropped: int
    status: str  # "enforced" | "unenforced" | "unreadable" | "no-profile"
    write_to: str | None  # the profile whose tree may receive ``kept``; None means write nothing

    def fields(self) -> dict:
        """What the tool result says about this narrowing."""
        out: dict = {
            "kept": len(self.kept),
            "dropped_off_tenant": self.dropped,
            "tenant_partition": self.status,
        }
        if self.status in _NOTES:
            out["note_partition"] = _NOTES[self.status]
        return out


def scope(matches: list[dict]) -> Scoped:
    """Resolve the tenant and narrow ``matches`` to what it owns, before anything is written."""
    profile = active_profile()
    if profile is None:
        return Scoped(matches, 0, "no-profile", None)
    kept, dropped, status = partition(matches, profile)
    write_to = None if status == "unreadable" else profile
    return Scoped(kept, dropped, status, write_to)
