"""Stage intake records into content/<profile>/knowledge-staging/ (promotion stays elsewhere).

PRD-101 PI-R4.1 Batch 6.6: split from the messaging_intake.py monolith; bodies verbatim.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from .. import run_scope
from ..fsio import atomic_write_text
from ..messaging.registry import ANGLES_FILE, CLAIMS_FILE, PROOF_FILE
from ..paths import _safe_segment, resolve_content_root, resolve_profiles_root
from .export import _resolve_scope_product, create_intake_backup
from .model import (
    ROLE_VOCABULARY_FILE,
    STAGING_DIRNAME,
    AngleIntake,
    ClaimIntake,
    IntakeDocument,
    ProofIntake,
    SeatIntake,
)
from .parse import _split_list, parse_intake_markdown, validate_intake_document

__all__ = [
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
    "stage_intake",
    "tomllib_list_repr",
]


def _serialize_toml_table(table_name: str, records: list[dict], existing_header: str = "") -> str:
    lines: list[str] = []
    if existing_header:
        lines.append(existing_header.strip())
        lines.append("")

    for rec in records:
        lines.append(f"[[{table_name}]]")
        for k, v in rec.items():
            if isinstance(v, bool):
                lines.append(f"{k} = {str(v).lower()}")
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{k} = []")
                else:
                    items_str = ", ".join(f'"{item}"' for item in v)
                    lines.append(f"{k} = [{items_str}]")
            else:
                s_val = str(v).replace('"', '\\"')
                lines.append(f'{k} = "{s_val}"')
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _extract_header(toml_text: str, first_key: str) -> str:
    """Extract comment/header lines before the first block."""
    header_lines: list[str] = []
    for line in toml_text.splitlines():
        if line.strip().startswith(f"[[{first_key}]]") or (
            first_key == "seat" and line.strip().startswith("default_persona")
        ):
            break
        header_lines.append(line)
    return "\n".join(header_lines)


def _stage_claims(claims: list[ClaimIntake], prof_knowledge: Path, staging_dir: Path) -> Path:
    live_claims_file = prof_knowledge / CLAIMS_FILE
    live_claims: list[dict] = []
    header = "# Outbound claim registry"
    if live_claims_file.is_file():
        raw_text = live_claims_file.read_text(encoding="utf-8")
        header = _extract_header(raw_text, "claim")
        try:
            live_claims = tomllib.loads(raw_text).get("claim", [])
        except Exception:
            live_claims = []

    claims_map = {c["id"].lower(): c for c in live_claims if "id" in c}
    for c in claims:
        cid = c.id.lower()
        rec = {
            "id": c.id,
            "group": c.group,
            "status": c.status,
            "statement": c.statement,
            "source": c.source,
            "do_not_say": c.do_not_say,
            "boundary": c.boundary,
        }
        if c.notes:
            rec["notes"] = c.notes
        claims_map[cid] = rec

    staged_claims_text = _serialize_toml_table("claim", list(claims_map.values()), header)
    dest = staging_dir / CLAIMS_FILE
    atomic_write_text(dest, staged_claims_text)
    return dest


def _stage_proofs(proofs: list[ProofIntake], prof_knowledge: Path, staging_dir: Path) -> Path:
    live_proof_file = prof_knowledge / PROOF_FILE
    live_proofs: list[dict] = []
    header = "# Outbound proof registry"
    if live_proof_file.is_file():
        raw_text = live_proof_file.read_text(encoding="utf-8")
        header = _extract_header(raw_text, "proof")
        try:
            live_proofs = tomllib.loads(raw_text).get("proof", [])
        except Exception:
            live_proofs = []

    proof_map = {p["id"].lower(): p for p in live_proofs if "id" in p}
    for p in proofs:
        pid = p.id.lower()
        rec = {
            "id": p.id,
            "kind": p.kind,
            "market": p.market,
            "figure_kind": p.figure_kind,
            "statement": p.statement,
            "source": p.source,
            "binding": p.binding,
        }
        if p.notes:
            rec["notes"] = p.notes
        proof_map[pid] = rec

    staged_proof_text = _serialize_toml_table("proof", list(proof_map.values()), header)
    dest = staging_dir / PROOF_FILE
    atomic_write_text(dest, staged_proof_text)
    return dest


def _stage_angles(angles: list[AngleIntake], prof_knowledge: Path, staging_dir: Path) -> Path:
    live_angles_file = prof_knowledge / ANGLES_FILE
    live_angles: list[dict] = []
    header = "# Outbound angle registry"
    if live_angles_file.is_file():
        raw_text = live_angles_file.read_text(encoding="utf-8")
        header = _extract_header(raw_text, "angle")
        try:
            live_angles = tomllib.loads(raw_text).get("angle", [])
        except Exception:
            live_angles = []

    angles_map = {a["id"].lower(): a for a in live_angles if "id" in a}
    for a in angles:
        aid = a.id.lower()
        rec = {
            "id": a.id,
            "seat": a.seat,
            "premise": a.premise,
            "claim": a.claim,
            "proof": a.proof,
            "opener_kind": a.opener_kind,
            "summary": a.summary,
            "status": a.status,
        }
        if a.cta:
            rec["cta"] = a.cta
        if a.notes:
            rec["notes"] = a.notes
        angles_map[aid] = rec

    staged_angles_text = _serialize_toml_table("angle", list(angles_map.values()), header)
    dest = staging_dir / ANGLES_FILE
    atomic_write_text(dest, staged_angles_text)
    return dest


def _stage_txt_list(
    items: list[str], live_file: Path, staging_dir: Path, filename: str = "gift-artifacts.txt"
) -> Path:
    existing_lines: list[str] = []
    if live_file.is_file():
        existing_lines = live_file.read_text(encoding="utf-8").splitlines()

    seen_lower: set[str] = set()
    for line in existing_lines:
        s = line.strip()
        if s:
            if s.startswith("#"):
                clean_comment = s.lstrip("#").strip().lower()
                clean_comment = clean_comment.removeprefix("retired:").strip()
                if clean_comment and not clean_comment.startswith("─"):
                    seen_lower.add(clean_comment)
            else:
                seen_lower.add(s.lower())

    new_items: list[str] = []
    for item in items:
        s = item.strip()
        if not s or s.startswith("#"):
            continue
        if s.lower() not in seen_lower:
            new_items.append(s)
            seen_lower.add(s.lower())

    out_lines = list(existing_lines)
    if new_items:
        if out_lines and out_lines[-1].strip():
            out_lines.append("")
        out_lines.extend(new_items)

    content = "\n".join(out_lines).strip() + "\n"
    dest = staging_dir / filename
    atomic_write_text(dest, content)
    return dest


_stage_gift_artifacts = _stage_txt_list


def _serialize_seat_entry(s: dict) -> list[str]:
    lines = ["[[seat]]", f'name = "{s.get("name", "")}"']
    for k in ("personas", "forbidden_pains", "segments", "stakes"):
        if k in s:
            lines.append(f"{k} = {tomllib_list_repr(s[k])}")
    for k in ("lead_pain", "gain", "register"):
        if k in s:
            lines.append(f'{k} = "{s[k]}"')
    lines.append("")
    return lines


def _stage_seats(seats: list[SeatIntake], prof_knowledge: Path, staging_dir: Path) -> Path | None:
    live_rv_file = prof_knowledge / ROLE_VOCABULARY_FILE
    if not live_rv_file.is_file():
        return None
    raw_text = live_rv_file.read_text(encoding="utf-8")
    parsed_rv = tomllib.loads(raw_text)
    live_seats = parsed_rv.get("seat", [])
    seats_map = {s["name"].lower(): s for s in live_seats if "name" in s}

    for s in seats:
        sname = s.name.lower()
        existing = seats_map.get(sname, {"name": s.name})
        if s.lead_pain:
            existing["lead_pain"] = s.lead_pain
        if s.gain:
            existing["gain"] = s.gain
        if s.forbidden_pains:
            existing["forbidden_pains"] = s.forbidden_pains
        if s.register:
            existing["register"] = s.register
        seats_map[sname] = existing

    parsed_rv["seat"] = list(seats_map.values())
    rv_lines: list[str] = [
        f'default_persona = "{parsed_rv.get("default_persona", "founder-operator")}"',
        f"segments = {tomllib_list_repr(parsed_rv.get('segments', ['enterprise', 'startup', 'unspecified']))}",
        "",
    ]
    if "persona" in parsed_rv:
        for p in parsed_rv["persona"]:
            rv_lines.append("[[persona]]")
            rv_lines.append(f'name = "{p.get("name", "")}"')
            rv_lines.append(f"cues = {tomllib_list_repr(p.get('cues', []))}")
            rv_lines.append("")

    for s in parsed_rv.get("seat", []):
        rv_lines.extend(_serialize_seat_entry(s))

    dest = staging_dir / ROLE_VOCABULARY_FILE
    atomic_write_text(dest, "\n".join(rv_lines).strip() + "\n")
    return dest


def _gather_candidate_gifts_and_bans(doc: IntakeDocument) -> tuple[list[str], list[str]]:
    candidate_gifts: list[str] = [a.cta.strip() for a in doc.angles if a.cta and a.cta.strip()]
    candidate_bans: list[str] = []
    if doc.offer_ladder:
        for t1 in doc.offer_ladder.touch1_offers:
            if t1 and t1.strip():
                candidate_gifts.append(t1.strip())
        if doc.offer_ladder.touch2_stepdown and doc.offer_ladder.touch2_stepdown.strip():
            candidate_gifts.extend(_split_list(doc.offer_ladder.touch2_stepdown.strip()))
        if doc.offer_ladder.internal_quota_bans:
            candidate_bans = [b.strip() for b in doc.offer_ladder.internal_quota_bans if b.strip()]
    return candidate_gifts, candidate_bans


def _resolve_stage_product(profile_safe: str, product: str | None, p_root: Path) -> str | None:
    prod_slug = _resolve_scope_product(profile_safe, product, p_root)
    if prod_slug:
        facts = run_scope._load_facts(profile_safe, p_root)
        if facts.products and prod_slug == facts.default:
            raise run_scope.ScopeError(
                "product-is-default",
                f"{profile_safe}: {prod_slug!r} is the default product (company-wide path); omit --product for company-wide files or name a non-default product to stage under products/<slug>/",
            )
    return prod_slug


def _stage_doc_sections(
    doc: IntakeDocument,
    prof_knowledge: Path,
    company_knowledge: Path,
    staging_dir: Path,
    staging_prefix: str,
    candidate_gifts: list[str],
    candidate_bans: list[str],
) -> dict[str, Path]:
    staged_files: dict[str, Path] = {}
    if doc.claims:
        staged_files[f"{staging_prefix}{CLAIMS_FILE}"] = _stage_claims(
            doc.claims, prof_knowledge, staging_dir
        )
    if doc.proofs:
        staged_files[f"{staging_prefix}{PROOF_FILE}"] = _stage_proofs(
            doc.proofs, prof_knowledge, staging_dir
        )
    if doc.angles:
        staged_files[f"{staging_prefix}{ANGLES_FILE}"] = _stage_angles(
            doc.angles, prof_knowledge, staging_dir
        )
    if doc.seats:
        seat_source = (
            prof_knowledge
            if (prof_knowledge / ROLE_VOCABULARY_FILE).is_file()
            else company_knowledge
        )
        seat_dest = _stage_seats(doc.seats, seat_source, staging_dir)
        if seat_dest:
            staged_files[f"{staging_prefix}{ROLE_VOCABULARY_FILE}"] = seat_dest
    if candidate_gifts:
        staged_files[f"{staging_prefix}gift-artifacts.txt"] = _stage_txt_list(
            candidate_gifts,
            prof_knowledge / "gift-artifacts.txt",
            staging_dir,
            filename="gift-artifacts.txt",
        )
    if candidate_bans:
        staged_files[f"{staging_prefix}voice-bans.txt"] = _stage_txt_list(
            candidate_bans,
            prof_knowledge / "voice-bans.txt",
            staging_dir,
            filename="voice-bans.txt",
        )
    return staged_files


def stage_intake(
    profile: str,
    intake_path: Path,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
    *,
    auto_backup: bool = True,
    product: str | None = None,
) -> tuple[dict[str, Path], Path | None]:
    """Parse, validate, backup, and stage candidate files in content/<profile>/knowledge-staging/."""
    c_root = content_root or resolve_content_root()
    p_root = profiles_root or resolve_profiles_root()
    profile_safe = _safe_segment(profile, "profile")
    prod_slug = _resolve_stage_product(profile_safe, product, p_root)
    company_knowledge = p_root / profile_safe / "knowledge"
    if prod_slug:
        staging_dir = c_root / profile_safe / STAGING_DIRNAME / "products" / prod_slug
        staging_prefix = f"products/{prod_slug}/"
        prof_knowledge = p_root / profile_safe / "products" / prod_slug
    else:
        staging_dir = c_root / profile_safe / STAGING_DIRNAME
        staging_prefix = ""
        prof_knowledge = company_knowledge

    text = intake_path.read_text(encoding="utf-8")
    doc = parse_intake_markdown(text)
    errors = validate_intake_document(doc, profiles_root=p_root, profile=profile_safe)
    if errors:
        raise ValueError("Intake document validation failed:\n  - " + "\n  - ".join(errors))
    candidate_gifts, candidate_bans = _gather_candidate_gifts_and_bans(doc)
    if prod_slug and candidate_bans:
        raise ValueError(
            f"{profile_safe}: voice-bans.txt is a company-wide file (TENANT_WIDE) and may not be staged under products/{prod_slug}/"
        )

    backup_path: Path | None = (
        create_intake_backup(
            profile_safe, content_root=c_root, profiles_root=p_root, product=product
        )
        if auto_backup
        else None
    )
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_files = _stage_doc_sections(
        doc,
        prof_knowledge,
        company_knowledge,
        staging_dir,
        staging_prefix,
        candidate_gifts,
        candidate_bans,
    )
    return staged_files, backup_path


def tomllib_list_repr(items: list[str]) -> str:
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"
