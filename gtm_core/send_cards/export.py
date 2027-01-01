"""R8.2 decision simulation and the review-decisions export payload.

PRD-101 PI-R4.1 Batch 6.6: split from the send_cards.py monolith; bodies verbatim.
"""

from __future__ import annotations

import datetime
from typing import Any

from .cards import generate_cards
from .model import NOT_DECIDED, Card

__all__ = [
    "simulate_client_decision",
    "create_card_export",
]


def simulate_client_decision(
    cells: list[dict[str, Any]],
    card_id: str,
    decision: str,
    reveal_first: bool = False,
) -> dict[str, Any]:
    """Helper to simulate the browser client-side DOM/state change on decision."""
    state = {
        "decision": decision,
        "panel_verdict_rendered": True,
        "revealed_before_decision": bool(reveal_first),
    }
    return state


# ── R8.2 Card Decisions & Export ──────────────────────────────────────────────


def create_card_export(
    cells: list[dict[str, Any]] | list[Card],
    decisions: dict[str, str] | None = None,
    notes: dict[str, str] | None = None,
    unticked_members: dict[str, list[str]] | None = None,
    revealed_before: dict[str, bool] | None = None,
    run_id: str | None = None,
    wave: str | None = None,
) -> dict[str, Any]:
    """Create exported review decisions JSON payload."""
    card_objs = [c if isinstance(c, Card) else generate_cards([c])[0] for c in cells]
    decisions = decisions or {}
    notes = notes or {}
    unticked_members = unticked_members or {}
    revealed_before = revealed_before or {}

    exported_cards: list[dict[str, Any]] = []
    for c in card_objs:
        raw_dec = decisions.get(c.cell_id, "")
        dec = raw_dec.strip() if raw_dec else NOT_DECIDED
        unticked_emails = {e.strip().lower() for e in unticked_members.get(c.cell_id, [])}

        members_data = []
        for m in c.members:
            m_dict = m.to_dict()
            if m.email in unticked_emails:
                m_dict["ticked"] = False
            members_data.append(m_dict)

        exported_cards.append(
            {
                "card_id": c.cell_id,
                "cell_id": c.cell_id,
                "title": c.title,
                "cohort": c.cohort,
                "seat": c.seat,
                "message_variant": c.message_variant,
                "angle": c.angle,
                "segment": c.segment,
                "decision": dec,
                "note": notes.get(c.cell_id, ""),
                "revealed_before_decision": bool(revealed_before.get(c.cell_id, False)),
                "is_personalised": c.is_personalised,
                "sequence_id": c.sequence_id,
                "step_id": c.step_id,
                "steps": c.steps,
                "spec": getattr(c, "spec", "") or f"spec-{c.cell_id}.md",
                "members": members_data,
            }
        )

    return {
        "run_id": run_id or f"run-{datetime.date.today().strftime('%Y%m%d')}",
        "wave": wave or "",
        "cards": exported_cards,
    }
