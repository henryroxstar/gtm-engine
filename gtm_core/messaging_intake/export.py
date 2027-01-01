"""Export live messaging registries to intake markdown, and dated intake backups.

PRD-101 PI-R4.1 Batch 6.6: split from the messaging_intake.py monolith; bodies verbatim.
"""

from __future__ import annotations

import tomllib
from datetime import UTC, datetime
from pathlib import Path

from .. import run_scope
from ..fsio import atomic_write_text, utc_stamp
from ..messaging.registry import ANGLES_FILE, CLAIMS_FILE, PROOF_FILE
from ..paths import (
    _safe_segment,
    resolve_content_root,
    resolve_knowledge_file,
    resolve_profiles_root,
)
from .model import BACKUPS_DIRNAME, ROLE_VOCABULARY_FILE

__all__ = [
    "_load_toml_items",
    "_format_seat_export",
    "_format_claim_export",
    "_format_proof_export",
    "_format_angle_export",
    "_format_offer_ladder_export",
    "_resolve_scope_product",
    "export_profile_to_markdown",
    "create_intake_backup",
]


# --- export to markdown -------------------------------------------------------


def _load_toml_items(file: Path, key: str) -> list[dict]:
    if not file.is_file():
        return []
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
        return data.get(key, [])
    except Exception:
        return []


def _format_seat_export(s: dict) -> list[str]:
    s_name = s.get("name", "unknown")
    personas = ", ".join(s.get("personas", []))
    lead_pain = s.get("lead_pain", "")
    gain = s.get("gain", "")
    forbidden = ", ".join(s.get("forbidden_pains", []))
    register = s.get("register", "standard")
    return [
        f"### Seat: {s_name}",
        f"- **Title / Persona:** {personas}",
        f"- **Lead Pain:** {lead_pain}",
        f"- **Gain:** {gain}",
        f"- **Forbidden Pains:** {forbidden}",
        f"- **Register:** {register}",
        "",
    ]


def _format_claim_export(c: dict) -> list[str]:
    cid = c.get("id", "unknown")
    group = c.get("group", "general")
    status = c.get("status", "design-target")
    stmt = c.get("statement", "")
    src = c.get("source", "")
    dns = ", ".join(c.get("do_not_say", []))
    boundary = str(c.get("boundary", False)).lower()
    notes = c.get("notes", "")
    res = [
        f"### Claim: {cid}",
        f"- **Group:** {group}",
        f"- **Status:** {status}",
        f"- **Statement:** {stmt}",
        f"- **Source:** {src}",
        f"- **Do Not Say:** {dns}",
        f"- **Boundary:** {boundary}",
    ]
    if notes:
        res.append(f"- **Notes:** {notes}")
    res.append("")
    return res


def _format_proof_export(p: dict) -> list[str]:
    pid = p.get("id", "unknown")
    kind = p.get("kind", "stat")
    market = p.get("market", "")
    fig_kind = p.get("figure_kind", "none")
    stmt = p.get("statement", "")
    src = p.get("source", "")
    binding = str(p.get("binding", False)).lower()
    notes = p.get("notes", "")
    res = [
        f"### Proof: {pid}",
        f"- **Kind:** {kind}",
        f"- **Market:** {market}",
        f"- **Figure Kind:** {fig_kind}",
        f"- **Statement:** {stmt}",
        f"- **Source:** {src}",
        f"- **Binding:** {binding}",
    ]
    if notes:
        res.append(f"- **Notes:** {notes}")
    res.append("")
    return res


def _format_angle_export(a: dict) -> list[str]:
    aid = a.get("id", "unknown")
    seat = a.get("seat", "")
    premise = a.get("premise", "")
    claim = a.get("claim", "")
    proof = a.get("proof", "")
    opener = a.get("opener_kind", "account-event")
    summary = a.get("summary", "")
    status = a.get("status", "draft")
    cta = a.get("cta", "")
    notes = a.get("notes", "")
    res = [
        f"### Angle: {aid}",
        f"- **Seat:** {seat}",
        f"- **Premise:** {premise}",
        f"- **Claim:** {claim}",
        f"- **Proof:** {proof}",
        f"- **Opener Kind:** {opener}",
        f"- **Summary:** {summary}",
        f"- **Status:** {status}",
    ]
    if cta:
        res.append(f"- **Give-First Gift CTA:** {cta}")
    if notes:
        res.append(f"- **Notes:** {notes}")
    res.append("")
    return res


def _format_offer_ladder_export(gift_file: Path) -> list[str]:
    if not gift_file.is_file():
        return []
    raw = gift_file.read_text(encoding="utf-8")
    items = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not items:
        return []
    touch1: list[str] = []
    touch2 = ""
    for item in items:
        if any(kw in item.lower() for kw in ("trial", "free tier", "self-host")):
            if not touch2:
                touch2 = item
            else:
                touch1.append(item)
        else:
            touch1.append(item)
    lines = [
        "---",
        "",
        "## 5. Offer Ladder & Value Equation",
        "",
        "### Offer: ladder",
        "- **Dream Outcome:** ",
        "- **Scope Boundaries:** ",
        f"- **Touch 1 Offers:** {', '.join(touch1)}",
    ]
    if touch2:
        lines.append(f"- **Touch 2 Commercial Step-Down:** {touch2}")
    lines.append("")
    return lines


def _resolve_scope_product(profile_safe: str, product: str | None, p_root: Path) -> str | None:
    """Resolve product slug for intake authoring/export without requiring prospecting readiness."""
    facts = run_scope._load_facts(profile_safe, p_root)
    if product:
        if facts.products:
            return run_scope._match(facts, product)
        return _safe_segment(product, "product")
    if facts.second:
        names = ", ".join(run_scope._clean(p.name) for p in facts.products)
        raise run_scope.ProductRequired(
            "product-required",
            f"{profile_safe} sells more than one product ({names}). Name one with --product.",
        )
    return None


def export_profile_to_markdown(
    profile: str, profiles_root: Path | None = None, product: str | None = None
) -> str:
    """Export a profile's live knowledge registry to MESSAGING-INTAKE.md format.

    ``product`` selects the registry the export describes: a second product's claims, proof and
    angles, with the company-wide seats when it has none of its own. Required once the profile has
    a second product, so an export of "the profile" cannot quietly be the default product's.
    """
    roots = profiles_root or resolve_profiles_root()
    profile_safe = _safe_segment(profile, "profile")
    prod_slug = _resolve_scope_product(profile_safe, product, roots)

    def _file(name: str) -> Path:
        return resolve_knowledge_file(roots, profile_safe, name, product=prod_slug)

    seats = _load_toml_items(_file(ROLE_VOCABULARY_FILE), "seat")
    claims = _load_toml_items(_file(CLAIMS_FILE), "claim")
    proofs = _load_toml_items(_file(PROOF_FILE), "proof")
    angles = _load_toml_items(_file(ANGLES_FILE), "angle")

    out: list[str] = [
        f"# Messaging & Hook Intake — {profile_safe}",
        "",
        f"Consolidated human-readable export of live messaging facts for `{profile_safe}`.",
        f"Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%SZ')}",
        "",
        "---",
        "",
        "## 1. Target Seats & Pains",
        "",
    ]

    if seats:
        for s in seats:
            out.extend(_format_seat_export(s))
    else:
        out.extend(
            ["*(No seat overrides declared in profile; uses built-in default vocabulary)*", ""]
        )

    out.extend(["---", "", "## 2. Capabilities & Claims", ""])
    if claims:
        for c in claims:
            out.extend(_format_claim_export(c))
    else:
        out.extend(["*(No claims declared)*", ""])

    out.extend(["---", "", "## 3. Proof Points & Benchmarks", ""])
    if proofs:
        for p in proofs:
            out.extend(_format_proof_export(p))
    else:
        out.extend(["*(No proof points declared)*", ""])

    out.extend(["---", "", "## 4. Narrative Angles & Hooks", ""])
    if angles:
        for a in angles:
            out.extend(_format_angle_export(a))
    else:
        out.extend(["*(No angles declared)*", ""])

    offer_lines = _format_offer_ladder_export(_file("gift-artifacts.txt"))
    if offer_lines:
        out.extend(offer_lines)

    return "\n".join(out)


# --- backups & staging --------------------------------------------------------


def create_intake_backup(
    profile: str,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
    product: str | None = None,
) -> Path:
    """Create a dated markdown backup of current live messaging in content/<profile>/knowledge-backups/."""
    c_root = content_root or resolve_content_root()
    p_root = profiles_root or resolve_profiles_root()
    profile_safe = _safe_segment(profile, "profile")

    backup_dir = c_root / profile_safe / BACKUPS_DIRNAME
    backup_dir.mkdir(parents=True, exist_ok=True)

    stamp = utc_stamp()
    dest = backup_dir / f"messaging-intake-backup-{stamp}.md"

    md_content = export_profile_to_markdown(profile_safe, profiles_root=p_root, product=product)
    atomic_write_text(dest, md_content)
    return dest
