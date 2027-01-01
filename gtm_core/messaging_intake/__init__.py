"""Deterministic parser, validator, exporter and stager for messaging intake documents.

Bridges the 3-Tier Seam:
  Tier 1: Human-facing markdown intake (MESSAGING-INTAKE.md)
  Tier 2: Parser, validator, backup generator, and staging into content/<profile>/knowledge-staging/
  Tier 3: Machine-checked fact registry (claims.toml, proof.toml, angles.toml, role-vocabulary.toml)

Stdlib-only, deterministic, zero egress (§R6). Only writes under content/<profile>/
(knowledge-staging/ and knowledge-backups/), preserving the read-only profiles/ boundary (§R1).
Promotion to profiles/<profile>/knowledge/ remains strictly with gtm_core.knowledge_staging.promote.

PRD-101 PI-R4.1 Batch 6.6: the pre-split ``messaging_intake.py`` monolith became this
package; every name it defined is re-exported here, so
``from gtm_core.messaging_intake import X`` and ``python -m gtm_core.messaging_intake``
are unchanged.
"""

from __future__ import annotations

from .cli import _cli_readiness as _cli_readiness
from .cli import _cli_stage as _cli_stage
from .cli import main as main
from .export import _format_angle_export as _format_angle_export
from .export import _format_claim_export as _format_claim_export
from .export import _format_offer_ladder_export as _format_offer_ladder_export
from .export import _format_proof_export as _format_proof_export
from .export import _format_seat_export as _format_seat_export
from .export import _load_toml_items as _load_toml_items
from .export import _resolve_scope_product as _resolve_scope_product
from .export import create_intake_backup as create_intake_backup
from .export import export_profile_to_markdown as export_profile_to_markdown
from .model import BACKUPS_DIRNAME as BACKUPS_DIRNAME
from .model import ROLE_VOCABULARY_FILE as ROLE_VOCABULARY_FILE
from .model import STAGING_DIRNAME as STAGING_DIRNAME
from .model import AngleIntake as AngleIntake
from .model import ClaimIntake as ClaimIntake
from .model import IntakeDocument as IntakeDocument
from .model import OfferLadderIntake as OfferLadderIntake
from .model import ProofIntake as ProofIntake
from .model import SeatIntake as SeatIntake
from .parse import _clean_val as _clean_val
from .parse import _parse_bullet_kv as _parse_bullet_kv
from .parse import _split_list as _split_list
from .parse import _validate_angles as _validate_angles
from .parse import _validate_claims as _validate_claims
from .parse import _validate_proofs as _validate_proofs
from .parse import parse_intake_markdown as parse_intake_markdown
from .parse import validate_intake_document as validate_intake_document
from .readiness import PRODUCT_ONBOARD_FILES as PRODUCT_ONBOARD_FILES
from .readiness import describe_product_readiness as describe_product_readiness
from .staging import _extract_header as _extract_header
from .staging import _gather_candidate_gifts_and_bans as _gather_candidate_gifts_and_bans
from .staging import _resolve_stage_product as _resolve_stage_product
from .staging import _serialize_seat_entry as _serialize_seat_entry
from .staging import _serialize_toml_table as _serialize_toml_table
from .staging import _stage_angles as _stage_angles
from .staging import _stage_claims as _stage_claims
from .staging import _stage_doc_sections as _stage_doc_sections
from .staging import _stage_gift_artifacts as _stage_gift_artifacts
from .staging import _stage_proofs as _stage_proofs
from .staging import _stage_seats as _stage_seats
from .staging import _stage_txt_list as _stage_txt_list
from .staging import stage_intake as stage_intake
from .staging import tomllib_list_repr as tomllib_list_repr

__all__ = [
    "BACKUPS_DIRNAME",
    "STAGING_DIRNAME",
    "ROLE_VOCABULARY_FILE",
    "PRODUCT_ONBOARD_FILES",
    "SeatIntake",
    "ClaimIntake",
    "ProofIntake",
    "AngleIntake",
    "OfferLadderIntake",
    "IntakeDocument",
    "parse_intake_markdown",
    "validate_intake_document",
    "export_profile_to_markdown",
    "create_intake_backup",
    "stage_intake",
    "describe_product_readiness",
    "tomllib_list_repr",
    "main",
    "_clean_val",
    "_split_list",
    "_parse_bullet_kv",
    "_validate_claims",
    "_validate_proofs",
    "_validate_angles",
    "_load_toml_items",
    "_format_seat_export",
    "_format_claim_export",
    "_format_proof_export",
    "_format_angle_export",
    "_format_offer_ladder_export",
    "_resolve_scope_product",
    "_serialize_toml_table",
    "_extract_header",
    "_stage_claims",
    "_stage_proofs",
    "_stage_angles",
    "_stage_txt_list",
    "_stage_gift_artifacts",
    "_serialize_seat_entry",
    "_stage_seats",
    "_gather_candidate_gifts_and_bans",
    "_resolve_stage_product",
    "_stage_doc_sections",
    "_cli_stage",
    "_cli_readiness",
]
