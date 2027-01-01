"""R8.1 card generation: Card objects and the HTML review sheet.

PRD-101 PI-R4.1 Batch 6.6: split from the send_cards.py monolith; bodies verbatim
except lazy sibling imports, re-rooted one package level up.
"""

from __future__ import annotations

import datetime
import html
import re
from typing import Any

from ..email_campaign_dashboard.i18n import map_term
from ..enrolments import label_for
from ..htmlpage import script_json
from .model import Card, CardMember

__all__ = [
    "_format_card_title",
    "generate_cards",
    "_render_card_block",
    "generate_cards_page",
]


# ── R8.1 Card Generation ──────────────────────────────────────────────────────


def _format_card_title(seat: str, angle: str, segment: str) -> str:
    """Format plain-words card title: seat · angle · segment."""
    s_clean = seat.replace("-", " ").strip().title() if seat else "Unspecified Seat"
    a_clean = angle.replace("-", " ").strip().title() if angle else "Standard Angle"
    seg_clean = segment.replace("-", " ").strip().title() if segment else "General Segment"
    return f"{s_clean} · {a_clean} · {seg_clean}"


def generate_cards(cells: list[dict[str, Any]]) -> list[Card]:
    """Build Card objects: exactly one card per cell_id (cohort x seat x variant)."""
    cards: list[Card] = []
    seen_cells: set[str] = set()

    for c in cells:
        cid = c.get("cell_id") or ""
        if not cid:
            continue
        if cid in seen_cells:
            continue
        seen_cells.add(cid)

        seat = c.get("seat") or ""
        angle = c.get("angle") or c.get("message_variant") or ""
        segment = c.get("segment") or c.get("cohort") or ""
        title = c.get("title") or _format_card_title(seat, angle, segment)

        raw_members = c.get("members") or []
        members: list[CardMember] = []
        for rm in raw_members:
            members.append(
                CardMember(
                    name=rm.get("name")
                    or f"{rm.get('first', '')} {rm.get('last', '')}".strip()
                    or rm.get("email", ""),
                    email=(rm.get("email") or "").strip().lower(),
                    company=rm.get("company") or "",
                    industry=rm.get("industry") or "",
                    country=rm.get("country") or "",
                    level=rm.get("level") or "",
                    seat=rm.get("seat") or seat,
                    opener=rm.get("opener") or rm.get("signal_clause") or "",
                    source_url=rm.get("source_url") or rm.get("source") or "",
                    capture_date=rm.get("capture_date") or rm.get("source_date") or "",
                    signal_kind=rm.get("signal_kind") or "event",
                    ticked=bool(rm.get("ticked", True)),
                    signal_class=rm.get("signal_class") or "",
                    premise_via=rm.get("premise_via") or "",
                    source_id=rm.get("source_id") or "",
                )
            )

        card = Card(
            cell_id=cid,
            title=title,
            cohort=c.get("cohort") or segment,
            seat=seat,
            message_variant=c.get("message_variant") or "",
            angle=angle,
            segment=segment,
            premise_ids=list(c.get("premise_ids") or []),
            proof_ids=list(c.get("proof_ids") or []),
            gate_receipt=dict(c.get("gate_receipt") or {}),
            is_personalised=bool(c.get("is_personalised", False)),
            example_member=dict(c.get("example_member") or {}),
            members=members,
            panel_verdicts=list(c.get("panel_verdicts") or []),
            sequence_id=c.get("sequence_id") or "",
            step_id=c.get("step_id") or "",
            steps=list(c.get("steps") or []),
            spec=c.get("spec") or f"spec-{cid}.md",
        )
        cards.append(card)

    return cards


def _render_card_block(c: Card, profile: str, voice_content_html: str) -> str:
    # Example member section
    ex = c.example_member or {}
    ex_name = html.escape(ex.get("name", "Named Member"))
    ex_company = html.escape(ex.get("company", ""))
    ex_subject = html.escape(ex.get("subject", ""))
    ex_body = html.escape(ex.get("body", "")).replace("\n", "<br>")

    # Receipts
    r_parts = [
        f'<span class="receipt-badge">{html.escape(k)}: {html.escape(v)}</span>'
        for k, v in c.gate_receipt.items()
    ]
    receipts_html = " ".join(r_parts)

    # Members table
    rows_html = []
    for m in c.members:
        tick_box = (
            f'<input type="checkbox" {"checked" if m.ticked else ""} '
            f'data-cell="{html.escape(c.cell_id)}" '
            f'data-email="{html.escape(m.email)}">'
        )
        email_td = (
            f"<td>{tick_box}</td>"
            f"<td>{html.escape(m.company)}</td>"
            f"<td>{html.escape(m.industry)}</td>"
            f"<td>{html.escape(m.country)}</td>"
            f"<td>{html.escape(map_term(m.level))}</td>"
            f"<td>{html.escape(m.seat)}</td>"
            f"<td><span class=\"email-hidden\">{html.escape(m.email)}</span><button class=\"reveal-btn\" onclick=\"this.previousElementSibling.classList.toggle('email-hidden'); this.textContent = this.textContent === 'Expand' ? 'Collapse' : 'Expand';\">Expand</button></td>"
        )
        if c.is_personalised:
            raw_url = (m.source_url or "").strip()
            src_link = (
                f'<a href="{html.escape(raw_url)}" target="_blank" rel="noopener noreferrer">source</a>'
                if raw_url.lower().startswith(("https://", "http://"))
                else ""
            )
            label = (
                f' <i class="evidence-class">({html.escape(label_for(m.signal_class))})</i>'
                if m.signal_class
                else ""
            )
            email_td += f"<td>{html.escape(m.opener)}{label}</td><td>{src_link}</td><td>{html.escape(m.capture_date)}</td>"
        rows_html.append(f"<tr>{email_td}</tr>")

    extra_cols = "<th>Opener</th><th>Source</th><th>Capture Date</th>" if c.is_personalised else ""
    table_html = f"""<table class="members-table">
<thead><tr><th>Tick</th><th>Company</th><th>Industry</th><th>Country</th><th>Level</th><th>Seat</th><th>Email</th>{extra_cols}</tr></thead>
<tbody>{"".join(rows_html)}</tbody>
</table>"""

    # Decision options: send this cell, not this wave, rewrite
    cid_attr = html.escape(c.cell_id)
    decision_html = f"""<div class="decision-box">
  <b>Decision:</b>
  <label><input type="radio" name="dec-{cid_attr}" data-cell-id="{cid_attr}" value="send this cell"> Approve Audience</label>
  <label><input type="radio" name="dec-{cid_attr}" data-cell-id="{cid_attr}" value="not this wave"> Skip for now</label>
  <label><input type="radio" name="dec-{cid_attr}" data-cell-id="{cid_attr}" value="rewrite"> Request rewrite</label>
  <input type="text" data-cell="{cid_attr}" oninput="onNoteChange(this)" placeholder="Note for rewrite..." style="width:380px; margin-left:10px;">
</div>"""

    # Notice: initial DOM has empty container for verdicts (panel verdict absent initially)
    verdicts_html = (
        f'<div class="panel-verdicts-container" id="verdicts-{html.escape(c.cell_id)}"></div>'
    )

    # Explainer block
    explainer_parts = []
    if c.cohort:
        explainer_parts.append(f"<b>Cohort:</b> {html.escape(c.cohort)}")
    if c.seat:
        explainer_parts.append(f"<b>Seat:</b> {html.escape(c.seat)}")
    if c.segment:
        explainer_parts.append(f"<b>Segment:</b> {html.escape(c.segment)}")
    if c.angle:
        explainer_parts.append(f"<b>Angle:</b> {html.escape(c.angle)}")
    if c.spec:
        explainer_parts.append(f"<b>Template:</b> {html.escape(c.spec)}")
    if c.premise_ids:
        explainer_parts.append(f"<b>Premises:</b> {html.escape(', '.join(c.premise_ids))}")
    if c.proof_ids:
        explainer_parts.append(f"<b>Proofs:</b> {html.escape(', '.join(c.proof_ids))}")

    voice_details = ""
    if voice_content_html:
        voice_details = (
            f'<details style="margin-top: 8px; border-top: 1px solid var(--line); padding-top: 8px;">'
            f'<summary style="cursor: pointer; font-weight: 600;">Active Voice Rules (voice.md)</summary>'
            f'<div style="margin-top: 8px; font-family: monospace; white-space: pre-wrap; max-height: 150px; '
            f"overflow-y: auto; background: var(--card); border: 1px solid var(--line); padding: 8px; "
            f'border-radius: 4px;">{voice_content_html}</div></details>'
        )

    explainer_html = (
        f'<div class="explainer" style="font-size:12px; color:var(--muted); margin-bottom:14px; '
        f'padding:10px; background:var(--bg); border:1px solid var(--line); border-radius:6px;">'
        f"{' | '.join(explainer_parts)}{voice_details}</div>"
        if explainer_parts
        else ""
    )

    return f"""<div class="card glass-panel animate-on-load anim-up-lg" style="--anim-delay: 50ms;" id="card-{html.escape(c.cell_id)}">
  <div class="card-title">{html.escape(c.title)}</div>
  <div class="receipts">{receipts_html}</div>
  {explainer_html}
  <div class="example-member">
    <div class="example-title">Example: {ex_name} ({ex_company})</div>
    <div class="rendered-email">
      <b>Subject:</b> {ex_subject}<br><br>
      {ex_body}
    </div>
  </div>
  {table_html}
  {decision_html}
  {verdicts_html}
</div>"""


def generate_cards_page(
    cells: list[dict[str, Any]] | list[Card], stamp: str = "", profile: str = ""
) -> str:
    """Renders the HTML review sheet for the outreach campaign.

    Emails hidden by default in initial DOM.
    Panel verdict elements absent from initial DOM state, present only after a decision event.
    """
    card_objs = [c if isinstance(c, Card) else generate_cards([c])[0] for c in cells]
    cards_payload = [c.to_dict() for c in card_objs]

    _mix_report = None
    try:
        from ..role_vocabulary import load as load_vocab
        from ..role_vocabulary.level_mix import level_mix_report

        vocab = load_vocab(profile) if profile else None
        if vocab and getattr(vocab, "level_mix", None):
            members = [m.to_dict() for c in card_objs for m in c.members]
            _mix_report = level_mix_report(members, vocab, profile=profile)
    except Exception:  # nosec
        _mix_report = None

    voice_content_html = ""
    if profile:
        try:
            from ..paths import resolve_knowledge_file, resolve_profiles_root

            # PI-R4.3 latent-bug fix: the resolver takes (profiles_root, profile, filename);
            # the old call passed only the filename and raised TypeError, silently swallowed
            # by the except below, so the voice panel never loaded. Resolve the root the same
            # way load_vocab does above.
            vpath = resolve_knowledge_file(resolve_profiles_root(), profile, "voice.md")
            if vpath.exists():
                vtext = vpath.read_text(encoding="utf-8")
                # Very basic markdown list to HTML conversion for the panel
                vlines = [html.escape(ln.strip()) for ln in vtext.splitlines() if ln.strip()]
                voice_content_html = "<br>".join(vlines)
        except Exception:  # nosec
            pass

    html_template = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Outreach Campaign Review · __STAMP__</title>
<style>
  :root { --ink:#1b1f24; --muted:#5b6470; --line:#e2e6ea; --bg:#fafbfc; --card:#fff; --accent:#1f6feb; --warn:#b54708; }
  body { margin:0; background:var(--bg); color:var(--ink); font:14px/1.45 system-ui,-apple-system,sans-serif; }
  header { position:sticky; top:0; z-index:5; background:var(--card); border-bottom:1px solid var(--line); padding:12px 20px; display:flex; gap:16px; align-items:center; }
  header h1 { font-size:16px; margin:0; }
  main { max-width:1100px; margin:0 auto; padding:20px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:8px; margin-bottom:24px; padding:20px; }
  .card-title { font-size:18px; font-weight:600; margin-bottom:12px; }
  .receipts { display:flex; gap:12px; margin-bottom:14px; font-size:12px; color:var(--muted); }
  .receipt-badge { background:#f1f5f9; padding:2px 8px; border-radius:4px; }
  .example-member { background:#f8fafc; border:1px solid var(--line); border-radius:6px; padding:12px; margin-bottom:16px; }
  .example-title { font-weight:600; margin-bottom:6px; }
  .rendered-email { font-family:monospace; font-size:13px; background:#fff; border:1px solid var(--line); padding:10px; border-radius:4px; }
  table.members-table { width:100%; border-collapse:collapse; margin-bottom:16px; font-size:13px; }
  table.members-table th, table.members-table td { padding:8px 10px; border-bottom:1px solid var(--line); text-align:left; }
  .email-hidden { display:none; }
  .reveal-btn { font-size:11px; padding:2px 6px; cursor:pointer; }
  .decision-box { margin-top:16px; padding:12px; background:#f8fafc; border-radius:6px; border:1px solid var(--line); }
  .panel-verdicts-container { margin-top:14px; }
  .panel-verdict-revealed { padding:10px; background:#f0fdf4; border:1px solid #bbf7d0; border-radius:6px; margin-top:8px; }
</style>
</head>
<body>
<header style="flex-wrap: wrap;">
  <div style="display:flex; justify-content:space-between; align-items:center; width:100%;">
    <div>
      <h1 style="display:inline-block; margin-right:12px;">Outreach Campaign Review</h1>
      <span style="color:var(--muted)">Profile: __PROFILE__ · Wave: __STAMP__</span>
    </div>
    <button onclick="downloadDecisions()" style="background:var(--accent); color:#fff; border:none; padding:8px 16px; border-radius:6px; font-weight:600; cursor:pointer;">📥 Download Decisions JSON</button>
  </div>
  <p style="width: 100%; margin: 8px 0 0 0; font-size: 13px; color: var(--muted);">Review the email template and recipient list below, select your decision for each card, then click "Download Decisions JSON" to save your review.</p>
</header>
<main id="cards-container">
__CARDS_HTML__
</main>
<script>
function downloadDecisions() {
  const exportData = {
    run_id: "__STAMP__",
    wave: "__STAMP__",
    cards: CARDS.map(c => {
      const s = clientState[c.cell_id] || {};
      return {
        card_id: c.cell_id,
        cell_id: c.cell_id,
        title: c.title,
        cohort: c.cohort,
        seat: c.seat,
        decision: s.decision || "not decided",
        note: s.note || "",
        revealed_before_decision: s.revealed_before_decision || false,
        members: (c.members || []).map(m => ({
          ...m,
          ticked: !(s.unticked || []).includes(m.email)
        }))
      };
    })
  };
  const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "send-cards-decisions-__STAMP__.json";
  a.click();
}
const CARDS = __CARDS_JSON__;
let clientState = {};
for (const c of CARDS) {
  clientState[c.cell_id] = {
    decision: "",
    note: "",
    revealed_before_decision: false,
    panel_verdict_rendered: false,
    unticked: []
  };
}

function onTickChange(checkbox, cellId, email) {
  const cid = cellId || (checkbox && checkbox.dataset ? checkbox.dataset.cell : "");
  const em = email || (checkbox && checkbox.dataset ? checkbox.dataset.email : "");
  const s = clientState[cid];
  if (!s) return;
  if (!checkbox.checked) {
    if (!s.unticked.includes(em)) s.unticked.push(em);
  } else {
    s.unticked = s.unticked.filter(e => e !== em);
  }
}

function onNoteChange(input) {
  const cid = input.dataset ? input.dataset.cell : "";
  const s = clientState[cid];
  if (!s) return;
  s.note = input.value;
}

function onRevealVerdicts(cellId) {
  const s = clientState[cellId];
  if (!s.decision) {
    s.revealed_before_decision = true;
  }
  renderVerdicts(cellId);
}

function onDecisionChange(cellId, decision) {
  const s = clientState[cellId];
  if (!s) return;
  s.decision = decision;
  renderVerdicts(cellId);
}
document.addEventListener("change", function(e) {
  const t = e.target;
  if (!t || !t.dataset) return;
  if (t.type === "radio" && t.dataset.cellId) onDecisionChange(t.dataset.cellId, t.value);
  else if (t.type === "checkbox" && t.dataset.cell) onTickChange(t);
});

function renderVerdicts(cellId) {
  const s = clientState[cellId];
  s.panel_verdict_rendered = true;
  const container = document.getElementById("verdicts-" + cellId);
  if (!container) return;
  const card = CARDS.find(c => c.cell_id === cellId);
  if (!card || !card.panel_verdicts || !card.panel_verdicts.length) return;

  function esc(s) {
    if (!s) return "";
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  let vhtml = '<div class="panel-verdict-revealed"><b>Panel Verdicts:</b><ul>';
  for (const v of card.panel_verdicts) {
    vhtml += '<li><b>' + esc(v.persona || 'Reviewer') + ':</b> ' + esc(v.verdict || '') + ' - ' + esc(v.notes || '') + '</li>';
  }
  vhtml += '</ul></div>';
  container.innerHTML = vhtml;
}
</script>
</body>
</html>"""

    cards_html_parts = [_render_card_block(c, profile, voice_content_html) for c in card_objs]
    subs = {
        "__STAMP__": html.escape(stamp or datetime.date.today().isoformat()),
        "__PROFILE__": html.escape(profile or "default"),
        "__CARDS_HTML__": "\n".join(cards_html_parts),
        "__CARDS_JSON__": script_json(cards_payload),
    }
    return re.sub(
        r"__(?:STAMP|PROFILE|CARDS_HTML|CARDS_JSON)__",
        lambda m: subs[m.group(0)],
        html_template,
    )
