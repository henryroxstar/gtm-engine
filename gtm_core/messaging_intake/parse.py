"""Parse MESSAGING-INTAKE.md into records and validate them against registry invariants.

PRD-101 PI-R4.1 Batch 6.6: split from the messaging_intake.py monolith; bodies verbatim.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from ..messaging.registry import (
    ANGLE_STATUSES,
    CLAIM_STATUSES,
    FIGURE_KINDS,
    OPENER_KINDS,
    PROOF_KINDS,
)
from ..slugify import slug as slugify
from .model import (
    AngleIntake,
    ClaimIntake,
    IntakeDocument,
    OfferLadderIntake,
    ProofIntake,
    SeatIntake,
)

__all__ = [
    "_clean_val",
    "_split_list",
    "_parse_bullet_kv",
    "parse_intake_markdown",
    "_validate_claims",
    "_validate_proofs",
    "_validate_angles",
    "validate_intake_document",
]


# --- parsing ------------------------------------------------------------------


def _clean_val(val: str) -> str:
    val = val.strip()
    # Strip any bold or italic markdown markers
    while val.startswith("**") and val.endswith("**") and len(val) >= 4:
        val = val[2:-2].strip()
    if val.startswith("**"):
        val = val[2:].strip()
    if val.endswith("**"):
        val = val[:-2].strip()
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        val = val[1:-1].strip()
    return val


def _split_list(val: str) -> list[str]:
    val = _clean_val(val)
    if not val:
        return []
    # If formatted as JSON / TOML array: ["a", "b"]
    if val.startswith("[") and val.endswith("]"):
        try:
            parsed = tomllib.loads(f"k = {val}").get("k", [])
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            val = val[1:-1]
    # Split by comma (when not followed by digits, e.g. 5,000) or semicolon
    raw_items = re.split(r",(?!\d)|;", val)
    return [p.strip().strip('"').strip("'") for p in raw_items if p.strip()]


def _parse_bullet_kv(lines: list[str]) -> dict[str, str]:
    kv: dict[str, str] = {}
    current_key: str | None = None
    for line in lines:
        line_clean = line.strip()
        if not line_clean:
            continue
        m_bullet = re.match(r"^[-*+]\s+(.*)$", line_clean)
        if m_bullet:
            content = m_bullet.group(1).strip()
            if ":" in content:
                k_part, _, v_part = content.partition(":")
                k_clean = (
                    k_part.replace("*", "")
                    .strip()
                    .lower()
                    .replace(" ", "_")
                    .replace("/", "_")
                    .replace("-", "_")
                )
                v_clean = _clean_val(v_part)
                if k_clean:
                    kv[k_clean] = v_clean
                    current_key = k_clean
                    continue
        if current_key and (
            line.startswith("  ")
            or line.startswith("\t")
            or not line_clean.startswith(("-", "*", "+", "#"))
        ):
            kv[current_key] += " " + _clean_val(line_clean)
    return kv


def parse_intake_markdown(text: str) -> IntakeDocument:
    """Parse an intake markdown document into structured dataclasses."""
    doc = IntakeDocument()

    # Split by level 3 headers: ### (Seat|Claim|Proof|Angle): <name>
    # or iterate line by line
    lines = text.splitlines()
    block_type: str | None = None
    block_id: str = ""
    block_lines: list[str] = []

    def flush_block() -> None:
        if not block_type or not block_id:
            return
        kv = _parse_bullet_kv(block_lines)
        b_type = block_type.lower()
        if b_type == "seat":
            doc.seats.append(
                SeatIntake(
                    name=slugify(block_id),
                    personas=_split_list(
                        kv.get("title___persona") or kv.get("persona") or kv.get("title", "")
                    ),
                    lead_pain=kv.get("lead_pain", ""),
                    gain=kv.get("gain", ""),
                    forbidden_pains=_split_list(kv.get("forbidden_pains", "")),
                    register=kv.get("register", "standard"),
                    notes=kv.get("notes", ""),
                )
            )
        elif b_type == "claim":
            status = kv.get("status", "design-target").lower()
            boundary_str = kv.get("boundary", "false").lower()
            doc.claims.append(
                ClaimIntake(
                    id=slugify(block_id),
                    group=slugify(kv.get("group", "general")),
                    status=status,
                    statement=kv.get("statement", ""),
                    source=kv.get("source", ""),
                    do_not_say=_split_list(kv.get("do_not_say", "")),
                    boundary=boundary_str in ("true", "yes", "1"),
                    notes=kv.get("notes", ""),
                )
            )
        elif b_type == "proof":
            binding_str = kv.get("binding", "false").lower()
            doc.proofs.append(
                ProofIntake(
                    id=slugify(block_id),
                    kind=kv.get("kind", "stat").lower(),
                    market=kv.get("market", "global").lower(),
                    figure_kind=kv.get("figure_kind", "none").lower(),
                    statement=kv.get("statement", ""),
                    source=kv.get("source", ""),
                    binding=binding_str in ("true", "yes", "1"),
                    notes=kv.get("notes", ""),
                )
            )
        elif b_type == "angle":
            doc.angles.append(
                AngleIntake(
                    id=slugify(block_id),
                    seat=slugify(kv.get("seat", "")),
                    premise=slugify(kv.get("premise", "")),
                    claim=slugify(kv.get("claim", "")),
                    proof=slugify(kv.get("proof", "")),
                    opener_kind=kv.get("opener_kind", "account-event").lower(),
                    summary=kv.get("summary", ""),
                    status=kv.get("status", "draft").lower(),
                    cta=kv.get("give_first_gift_cta") or kv.get("cta", ""),
                    notes=kv.get("notes", ""),
                )
            )
        elif b_type == "offer":
            doc.offer_ladder = OfferLadderIntake(
                dream_outcome=kv.get("dream_outcome", ""),
                perceived_likelihood=kv.get("perceived_likelihood", ""),
                time_delay=kv.get("time_delay", ""),
                effort_and_sacrifice=kv.get("effort___sacrifice")
                or kv.get("effort_and_sacrifice")
                or kv.get("effort", ""),
                scope_boundaries=_split_list(
                    kv.get("scope_boundaries")
                    or kv.get("scope_boundary")
                    or kv.get("boundaries", "")
                ),
                touch1_offers=_split_list(
                    kv.get("touch_1_offers")
                    or kv.get("touch_1_give_first_artifacts")
                    or kv.get("touch1_offers", "")
                ),
                touch2_stepdown=kv.get("touch_2_commercial_step_down")
                or kv.get("touch_2_step_down")
                or kv.get("touch2_stepdown")
                or kv.get("touch_2_step_down___free_trial", ""),
                internal_quota_bans=_split_list(
                    kv.get("internal_quota_bans") or kv.get("quota_bans", "")
                ),
                touch3_breakup_framing=kv.get("touch_3_breakup_framing")
                or kv.get("touch3_breakup_framing", ""),
                notes=kv.get("notes", ""),
            )

    for line in lines:
        line_s = line.strip()

        # Subsections: ### (Seat|Claim|Proof|Angle|Offer): <name>
        m_head = re.match(r"^###\s+(Seat|Claim|Proof|Angle|Offer):\s*(.+)$", line_s, re.I)
        if m_head:
            flush_block()
            block_type = m_head.group(1).lower()
            block_id = m_head.group(2).strip()
            block_lines = []
            continue

        if block_type:
            block_lines.append(line)

    flush_block()
    return doc


# --- validation ---------------------------------------------------------------


def _validate_claims(claims: list[ClaimIntake]) -> list[str]:
    errors: list[str] = []
    for claim in claims:
        if not claim.id:
            errors.append("claim missing id")
        if claim.status not in CLAIM_STATUSES:
            errors.append(
                f"claim '{claim.id}': invalid status {claim.status!r} (must be one of {sorted(CLAIM_STATUSES)})"
            )
        if claim.status == "verified" and not claim.source:
            errors.append(
                f"claim '{claim.id}': marked 'verified' but missing 'source' line (required by product-accuracy)"
            )
        if not claim.statement:
            errors.append(f"claim '{claim.id}': missing statement")
    return errors


def _validate_proofs(proofs: list[ProofIntake]) -> list[str]:
    errors: list[str] = []
    for proof in proofs:
        if not proof.id:
            errors.append("proof missing id")
        if proof.kind not in PROOF_KINDS:
            errors.append(
                f"proof '{proof.id}': invalid kind {proof.kind!r} (must be one of {sorted(PROOF_KINDS)})"
            )
        if proof.figure_kind not in FIGURE_KINDS:
            errors.append(
                f"proof '{proof.id}': invalid figure_kind {proof.figure_kind!r} (must be one of {sorted(FIGURE_KINDS)})"
            )
        if not proof.statement:
            errors.append(f"proof '{proof.id}': missing statement")
    return errors


def _validate_angles(angles: list[AngleIntake]) -> list[str]:
    errors: list[str] = []
    for angle in angles:
        if not angle.id:
            errors.append("angle missing id")
        if angle.opener_kind not in OPENER_KINDS:
            errors.append(
                f"angle '{angle.id}': invalid opener_kind {angle.opener_kind!r} (must be one of {sorted(OPENER_KINDS)})"
            )
        if angle.status not in ANGLE_STATUSES:
            errors.append(
                f"angle '{angle.id}': invalid status {angle.status!r} (must be one of {sorted(ANGLE_STATUSES)})"
            )
        if not angle.seat:
            errors.append(f"angle '{angle.id}': missing seat reference")
        if not angle.claim:
            errors.append(f"angle '{angle.id}': missing claim reference")
        if not angle.proof:
            errors.append(f"angle '{angle.id}': missing proof reference")
    return errors


def validate_intake_document(
    doc: IntakeDocument,
    *,
    profiles_root: Path | None = None,
    profile: str | None = None,
) -> list[str]:
    """Validate intake records against registry invariants. Returns list of defect messages."""
    return (
        _validate_claims(doc.claims) + _validate_proofs(doc.proofs) + _validate_angles(doc.angles)
    )
