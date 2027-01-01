"""R8.4 Gate-2 preview check and the ready-to-send account listing.

PRD-101 PI-R4.1 Batch 6.6: split from the send_cards.py monolith; bodies verbatim
except lazy sibling imports, re-rooted one package level up.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..paths import resolve_content_root

__all__ = [
    "is_send_cards_required",
    "check_gate2_preview",
    "render_gate2_preview",
    "list_send_cards_accounts",
]


# ── R8.4 Gate-2 Preview Check ─────────────────────────────────────────────────


def is_send_cards_required(profile: str, content_root: Path | None = None) -> bool:
    """Check setting send_cards_required in content/<profile>/settings.json.

    Defaults to True if absent or unreadable (fail-closed, D6).
    """
    root = content_root if content_root is not None else resolve_content_root()
    if "workspaces" in root.parts:
        return False
    settings_file = root / profile / "settings.json"
    if not settings_file.is_file():
        return True
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return True
        return bool(data.get("send_cards_required", True))
    except Exception:  # nosec
        return True


def check_gate2_preview(
    draft: dict[str, Any],
    profile: str,
    content_root: Path | None = None,
) -> tuple[bool, str | None]:
    """Gate-2 preview check (R8.4).

    Refuses to offer approval for a draft without source: 'send-cards' and card_ids
    when send_cards_required is true/absent/unreadable. With false, draft is offered.
    """
    if not is_send_cards_required(profile, content_root):
        return True, None
    if draft.get("source") != "send-cards":
        return False, "Gate 2 refused: draft is missing required source 'send-cards'"
    card_ids = draft.get("card_ids")
    if not isinstance(card_ids, list) or not card_ids:
        return False, "Gate 2 refused: draft is missing required 'card_ids'"
    return True, None


def render_gate2_preview(
    draft: dict[str, Any], profile: str, content_root: Path | None = None
) -> dict[str, Any]:
    """Renders the Gate-2 approval preview data."""
    from ..capability_ledger import attestable_settings

    offered, reason = check_gate2_preview(draft, profile, content_root)
    p = str(draft.get("provider") or draft.get("tool") or "").strip().casefold()
    return {
        "offered": offered,
        "reason": reason,
        "card_ids": list(draft.get("card_ids") or []),
        "card_titles": list(draft.get("card_titles") or []),
        "lead_count": len(draft.get("prospect_list") or draft.get("lead_ids") or []),
        "attestable_settings": attestable_settings(p, profile=profile, content_root=content_root),
    }


def list_send_cards_accounts(
    profile: str,
    content_root: Path | None = None,
    cells: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Return sorted unique list of company/account names ready to send."""
    from ..email_campaign_dashboard.frontier import list_ready_to_send_accounts

    return list_ready_to_send_accounts(cells, profile, content_root)
