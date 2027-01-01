"""R8.3 apply: enroll drafts, enrolled CSVs, suppression, and the repair queue.

PRD-101 PI-R4.1 Batch 6.6: split from the send_cards.py monolith; bodies verbatim.
"""

from __future__ import annotations

import csv
import datetime
import json
from pathlib import Path
from typing import Any

from ..append_only import append
from ..merge_hygiene.signal_dates import signal_age_limit
from ..prospect_paths import pool_dir, sequences_dir
from ..send_cards_review_gate import refuse_unreviewed
from .model import ATTRIBUTION_FIELDS, NOT_DECIDED, VALID_DECISIONS, ApplyResult

__all__ = [
    "_compute_earliest_personalised_expiry",
    "_attribution",
    "_process_send_cell",
    "send_cards_apply",
]


# ── R8.3 Apply ────────────────────────────────────────────────────────────────


def _compute_earliest_personalised_expiry(
    members: list[dict[str, Any]], segment: str
) -> str | None:
    """Compute earliest signal expiry across approved personalised members under R0.2."""
    expiries: list[datetime.date] = []
    for m in members:
        cap_str = str(m.get("capture_date") or "").strip()
        if not cap_str:
            continue
        try:
            cap_date = datetime.date.fromisoformat(cap_str)
        except ValueError:
            continue

        seg = (m.get("segment") or segment or "unknown").strip().lower()
        kind = (m.get("signal_kind") or "event").strip().lower()
        if kind not in {"event", "funding", "structural"}:
            kind = "event"

        limit_days = signal_age_limit(seg, kind)
        expiries.append(cap_date + datetime.timedelta(days=limit_days))

    if not expiries:
        return None
    return min(expiries).isoformat()


def _attribution(members: list[dict[str, Any]], prospect_rows: list[dict[str, str]]) -> list[dict]:
    """Per-person evidence for the people actually going into the draft (R6.1), beside the rows.

    Only people with some evidence are listed; a card with none adds no key at all, so a draft
    chosen the old way is unchanged.
    """
    going = {r["Email"].strip().lower() for r in prospect_rows}
    out = []
    for m in members:
        email = (m.get("email") or "").strip().lower()
        if email in going and any(m.get(k) for k in ATTRIBUTION_FIELDS):
            out.append({"email": email, **{k: str(m.get(k) or "") for k in ATTRIBUTION_FIELDS}})
    return out


def _process_send_cell(
    card: dict[str, Any],
    cell_id: str,
    approved_count: int,
    suppression_index: Any,
    profile: str,
    content_root: Path | None,
    run_id_val: str,
    pending_dir: Path,
    unticked_excluded: list[dict[str, Any]],
    suppressed_removed: list[dict[str, Any]],
) -> tuple[Path, dict[str, Any]]:
    from gtm_core.cells import register_sequence

    members = card.get("members") or []
    prospect_rows: list[dict[str, str]] = []
    approved_pers_members = []

    for m in members:
        if not m.get("ticked", True):
            unticked_excluded.append(dict(m))
            continue
        if suppression_index and suppression_index.match(m) is not None:
            suppressed_removed.append(dict(m))
            continue

        email = (m.get("email") or "").strip()
        parts = (m.get("name") or "").split()
        first = m.get("first") or (parts[0] if parts else "")
        last = m.get("last") or (" ".join(parts[1:]) if len(parts) > 1 else "")
        row = {
            "Email": email,
            "First Name": first,
            "Last Name": last,
            "Company": m.get("company") or "",
        }
        if card.get("is_personalised"):
            row["Why Now"] = m.get("opener") or m.get("signal_clause") or ""
            approved_pers_members.append(m)
        prospect_rows.append(row)

    expires_on = None
    if card.get("is_personalised"):
        expires_on = _compute_earliest_personalised_expiry(
            approved_pers_members, card.get("segment", "unknown")
        )

    sequence_id = card.get("sequence_id") or f"seq-{cell_id}"
    step_id = card.get("step_id") or f"step-{cell_id}"
    def_v = {
        "subject": "Follow up with {{Company}}",
        "content": "<p>Hi {{First Name}}, following up.</p>",
        "preheader": "",
    }
    steps = card.get("steps") or [{"step_id": step_id, "variants": [def_v]}]

    draft_payload = {
        "tool": "import_prospects_to_sequence",
        "sequence_id": sequence_id,
        "step_id": step_id,
        "steps": steps,
        "prospect_list": prospect_rows,
        "card_ids": [cell_id],
        "card_titles": [card.get("title", "")],
        "source": "send-cards",
        "profile": profile,
    }
    if expires_on:
        draft_payload["expires_on"] = expires_on
    attribution = _attribution(members, prospect_rows)
    if attribution:
        draft_payload["attribution"] = attribution

    draft_filename = (
        f"{run_id_val}.enroll-draft.json"
        if approved_count <= 1
        else f"{run_id_val}-{cell_id}.enroll-draft.json"
    )
    draft_path = pending_dir / draft_filename
    draft_path.write_text(json.dumps(draft_payload, indent=2), encoding="utf-8")

    # Register approved sequence in cells.toml and write -enrolled.csv
    seq_dir = sequences_dir(profile, content_root)
    seq_dir.mkdir(parents=True, exist_ok=True)
    enrolled_csv_name = f"{sequence_id}-enrolled.csv"
    enrolled_csv_path = seq_dir / enrolled_csv_name

    cols = ["email", "Email", "first", "First Name", "last", "Last Name", "company", "Company"]
    fieldnames = cols + ["cell_id", "segment", "seat", "title"]
    if card.get("is_personalised"):
        fieldnames += ["why_now", "Why Now"]
    with enrolled_csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for r in prospect_rows:
            em, fn, ln, comp = r["Email"], r["First Name"], r["Last Name"], r["Company"]
            out_row = dict(
                r,
                email=em,
                first=fn,
                last=ln,
                company=comp,
                cell_id=cell_id,
                segment=card.get("segment", "enterprise"),
                seat=card.get("seat", ""),
                title=card.get("title", ""),
            )
            if "Why Now" in r:
                out_row["why_now"] = r["Why Now"]
            writer.writerow(out_row)

    register_sequence(
        profile=profile,
        sequence_id=sequence_id,
        csv=enrolled_csv_name,
        spec=card.get("spec", f"spec-{cell_id}"),
        title=card.get("title", ""),
        campaign=card.get("campaign", ""),
        lane=card.get("lane", "personalised" if card.get("is_personalised") else "generic"),
        overlay=card.get("overlay"),
        content_root=content_root,
    )

    return draft_path, draft_payload


def send_cards_apply(
    export_path: Path,
    profile: str,
    content_root: Path | None = None,
    run_id: str | None = None,
) -> ApplyResult:
    """Applies decisions from card export JSON file (R8.3).

    - Writes one enroll draft (.pending/<run-id>.enroll-draft.json) only for 'send this cell'.
    - Excludes unticked personalised members.
    - Removes and lists members suppressed since render.
    - Carries card_ids, source: 'send-cards', and expires_on under R0.2.
    - Sends rewrite rows to repair queue with note.
    - Refuses unknown decision words.
    """
    if not export_path.is_file():
        raise FileNotFoundError(f"card decisions export not found: {export_path}")

    raw_text = export_path.read_text(encoding="utf-8")
    data = json.loads(raw_text)
    cards_list = data.get("cards", data) if isinstance(data, dict) else data
    if not isinstance(cards_list, list):
        raise ValueError("invalid card decisions export: expected list of cards")
    cards_list, refused_cells = refuse_unreviewed(cards_list)

    run_id_val = (
        run_id
        or (data.get("run_id") if isinstance(data, dict) else "")
        or f"run-{datetime.date.today().strftime('%Y%m%d')}"
    )

    # Load suppression ledger for profile
    from gtm_core.suppression import load_suppression_index

    # Company ∪ workspace on C1 (PRD-075 A1-R13.6).
    suppression_index = load_suppression_index(profile, content_root)

    draft_paths: list[Path] = []
    drafts: list[dict[str, Any]] = []
    suppressed_removed: list[dict[str, Any]] = []
    unticked_excluded: list[dict[str, Any]] = []
    repair_rows: list[dict[str, Any]] = []

    pending_dir = sequences_dir(profile, content_root) / ".pending"
    pending_dir.mkdir(parents=True, exist_ok=True)

    repair_queue_dir = pool_dir(profile, content_root)
    repair_queue_dir.mkdir(parents=True, exist_ok=True)
    repair_queue_file = repair_queue_dir / "repair-queue.jsonl"

    approved_count = sum(
        1 for c in cards_list if (c.get("decision") or "").strip() == "send this cell"
    )

    for card in cards_list:
        decision = (card.get("decision") or "").strip()
        cell_id = card.get("cell_id") or card.get("card_id") or ""
        note = card.get("note") or ""

        if decision == NOT_DECIDED or not decision:
            continue

        if decision not in VALID_DECISIONS:
            raise ValueError(f"unknown decision {decision!r} for cell {cell_id!r}")

        if decision == "not this wave":
            continue

        members = card.get("members") or []

        if decision == "rewrite":
            repair_rows.extend(
                dict(m, cell_id=cell_id, decision="rewrite", note=note) for m in members
            )
            continue

        if decision == "send this cell":
            d_path, d_payload = _process_send_cell(
                card,
                cell_id,
                approved_count,
                suppression_index,
                profile,
                content_root,
                run_id_val,
                pending_dir,
                unticked_excluded,
                suppressed_removed,
            )
            draft_paths.append(d_path)
            drafts.append(d_payload)

    # If any rewrite rows, append them to the repair queue
    if repair_rows:
        append(
            repair_queue_file,
            "".join(json.dumps(r) + "\n" for r in repair_rows),
            torn="terminate",
            fsync=False,
        )

    return ApplyResult(
        draft_paths=draft_paths,
        drafts=drafts,
        suppressed_removed=suppressed_removed,
        unticked_excluded=unticked_excluded,
        repair_rows=repair_rows,
        refused_cells=refused_cells,
    )
