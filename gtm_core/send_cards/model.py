"""Card record types, the closed decision set, and attribution fields (W8).

PRD-101 PI-R4.1 Batch 6.6: split from the send_cards.py monolith; bodies verbatim.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "log",
    "VALID_DECISIONS",
    "NOT_DECIDED",
    "ATTRIBUTION_FIELDS",
    "CardMember",
    "Card",
    "ApplyResult",
]


log = logging.getLogger(__name__)

#: Closed set of card decisions (R8.2)
VALID_DECISIONS: frozenset[str] = frozenset({"send this cell", "not this wave", "rewrite"})

NOT_DECIDED: str = "not decided"


ATTRIBUTION_FIELDS = ("signal_class", "premise_via", "source_id")


@dataclass
class CardMember:
    name: str
    email: str
    company: str
    industry: str = ""
    country: str = ""
    level: str = ""
    seat: str = ""
    opener: str = ""
    source_url: str = ""
    capture_date: str = ""
    signal_kind: str = "event"
    ticked: bool = True
    #: What evidence the person was chosen on (R6.1): ``signal_class`` (a registry kind such as
    #: ``source_list``), ``premise_via`` (``evidence``/``source``/...), ``source_id`` (the list).
    #: All empty for a person chosen the old way, and then absent from the serialised card.
    signal_class: str = ""
    premise_via: str = ""
    source_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for key in ATTRIBUTION_FIELDS:
            if not d[key]:
                del d[key]
        return d


@dataclass
class Card:
    cell_id: str
    title: str
    cohort: str
    seat: str
    message_variant: str
    angle: str
    segment: str
    premise_ids: list[str]
    proof_ids: list[str]
    gate_receipt: dict[str, str]
    is_personalised: bool
    example_member: dict[str, Any]
    members: list[CardMember]
    panel_verdicts: list[dict[str, Any]]
    sequence_id: str = ""
    step_id: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    spec: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["members"] = [m.to_dict() for m in self.members]
        return d


@dataclass
class ApplyResult:
    draft_paths: list[Path]
    drafts: list[dict[str, Any]]
    suppressed_removed: list[dict[str, Any]]
    unticked_excluded: list[dict[str, Any]]
    repair_rows: list[dict[str, Any]]
    refused_cells: list[dict[str, Any]] = field(default_factory=list)
