"""Intake record dataclasses and knowledge directory constants.

PRD-101 PI-R4.1 Batch 6.6: split from the messaging_intake.py monolith; bodies verbatim.
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = [
    "BACKUPS_DIRNAME",
    "STAGING_DIRNAME",
    "ROLE_VOCABULARY_FILE",
    "SeatIntake",
    "ClaimIntake",
    "ProofIntake",
    "AngleIntake",
    "OfferLadderIntake",
    "IntakeDocument",
]


BACKUPS_DIRNAME = "knowledge-backups"
STAGING_DIRNAME = "knowledge-staging"
ROLE_VOCABULARY_FILE = "role-vocabulary.toml"


@dataclass
class SeatIntake:
    name: str
    personas: list[str] = field(default_factory=list)
    lead_pain: str = ""
    gain: str = ""
    forbidden_pains: list[str] = field(default_factory=list)
    register: str = "standard"
    notes: str = ""


@dataclass
class ClaimIntake:
    id: str
    group: str = ""
    status: str = "design-target"
    statement: str = ""
    source: str = ""
    do_not_say: list[str] = field(default_factory=list)
    boundary: bool = False
    notes: str = ""


@dataclass
class ProofIntake:
    id: str
    kind: str = "stat"
    market: str = ""
    figure_kind: str = "none"
    statement: str = ""
    source: str = ""
    binding: bool = False
    notes: str = ""


@dataclass
class AngleIntake:
    id: str
    seat: str = ""
    premise: str = ""
    claim: str = ""
    proof: str = ""
    opener_kind: str = "account-event"
    summary: str = ""
    status: str = "draft"
    cta: str = ""
    notes: str = ""


@dataclass
class OfferLadderIntake:
    dream_outcome: str = ""
    perceived_likelihood: str = ""
    time_delay: str = ""
    effort_and_sacrifice: str = ""
    scope_boundaries: list[str] = field(default_factory=list)
    touch1_offers: list[str] = field(default_factory=list)
    touch2_stepdown: str = ""
    internal_quota_bans: list[str] = field(default_factory=list)
    touch3_breakup_framing: str = ""
    notes: str = ""


@dataclass
class IntakeDocument:
    seats: list[SeatIntake] = field(default_factory=list)
    claims: list[ClaimIntake] = field(default_factory=list)
    proofs: list[ProofIntake] = field(default_factory=list)
    angles: list[AngleIntake] = field(default_factory=list)
    offer_ladder: OfferLadderIntake | None = None
