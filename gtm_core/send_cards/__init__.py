"""Outreach campaign review surface for Gate 2 (W8, R8.1 - R8.4).

R8.1: Card generator: HTML/JSON review cards, exactly one per cell_id (cohort x seat x variant).
      Card title in plain words, emails hidden by default, example member named with rendered email.
      Personalised cards list every member's opener, source link, and capture date; the link is
      rendered only for an http(s) URL (B8).
      Panel verdicts are not rendered in the initial DOM (their data rides in the page's CARDS
      JSON); the verdict block renders only after a decision event.
      Export records revealed_before_decision.
R8.2: Closed decision set: 'send this cell', 'not this wave', 'rewrite' (with a note).
      Personalised members can be unticked individually. Blank decision exports as 'not decided'.
      Unknown decision word refused at apply.
R8.3: Apply writes one enroll draft per 'send this cell' card, and only for that decision:
      .pending/<run-id>.enroll-draft.json when a single cell is approved,
      .pending/<run-id>-<cell_id>.enroll-draft.json for each when several are (a pack gate reads
      only the first name).
      Unticked personalised members are excluded. Members suppressed since render are removed and listed.
      Draft matches Step 6a schema, carries card_ids, source: 'send-cards', and expires_on under R0.2.
      rewrite rows go to the repair queue with the note.
R8.4: Gate-2 preview check: refuses without source: 'send-cards' and card_ids when send_cards_required
      is true/absent/unreadable. With false, the draft is offered; so is any draft whose content
      root has a path component named `workspaces` (the backend's `data/workspaces/<id>/` tree),
      whatever its settings say.

PRD-101 PI-R4.1 Batch 6.6: the pre-split ``send_cards.py`` monolith became this package;
every name it defined is re-exported here, so ``from gtm_core.send_cards import X`` and
``python -m gtm_core.send_cards`` are unchanged.
"""

from __future__ import annotations

from .apply import _attribution as _attribution
from .apply import _compute_earliest_personalised_expiry as _compute_earliest_personalised_expiry
from .apply import _process_send_cell as _process_send_cell
from .apply import send_cards_apply as send_cards_apply
from .cards import _format_card_title as _format_card_title
from .cards import _render_card_block as _render_card_block
from .cards import generate_cards as generate_cards
from .cards import generate_cards_page as generate_cards_page
from .cli import main as main
from .export import create_card_export as create_card_export
from .export import simulate_client_decision as simulate_client_decision
from .gate import check_gate2_preview as check_gate2_preview
from .gate import is_send_cards_required as is_send_cards_required
from .gate import list_send_cards_accounts as list_send_cards_accounts
from .gate import render_gate2_preview as render_gate2_preview
from .model import ATTRIBUTION_FIELDS as ATTRIBUTION_FIELDS
from .model import NOT_DECIDED as NOT_DECIDED
from .model import VALID_DECISIONS as VALID_DECISIONS
from .model import ApplyResult as ApplyResult
from .model import Card as Card
from .model import CardMember as CardMember
from .model import log as log

__all__ = [
    "VALID_DECISIONS",
    "NOT_DECIDED",
    "ATTRIBUTION_FIELDS",
    "CardMember",
    "Card",
    "ApplyResult",
    "generate_cards",
    "generate_cards_page",
    "simulate_client_decision",
    "create_card_export",
    "send_cards_apply",
    "is_send_cards_required",
    "check_gate2_preview",
    "render_gate2_preview",
    "list_send_cards_accounts",
    "main",
    "log",
    "_format_card_title",
    "_render_card_block",
    "_compute_earliest_personalised_expiry",
    "_attribution",
    "_process_send_cell",
]
