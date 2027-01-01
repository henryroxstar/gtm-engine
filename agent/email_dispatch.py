"""Shared operator-approved email-enrollment dispatch (A11).

The email analogue of ``agent/publish_dispatch.py``: when an operator approves the pack
graph's `sequence` gate, the *exact approved enrollment request* is dispatched here — in
Python, never the brain — to Saleshandy's lead/prospect enrollment endpoint. Nothing here
decides *what* to enroll; that was already fixed at approval time (the operator saw and
approved the drafted request — see ``agent.gate_actions.promote_enroll_draft``).

Invariants this module preserves:
  - The brain never calls ``add_leads_to_sequence``/``import_prospects_to_sequence`` itself
    — those leaves are denied outright by ``agent/permissions.py`` on every connector, and
    are allowed only inside the narrow ``email_context()`` window opened around the actual
    call (``agent.enroll_intents.call_provider``).
  - A missing/unconfigured Saleshandy key fails closed (no dispatch, no exception) — never
    falls back to any other source of a key.
  - Enrolling does not send anything: sending stays structurally unrepresentable
    (``agent/mcp/saleshandy/server.py`` exposes no activate/resume tool at all). This module
    only closes the ENROLLMENT gate; the send gate needed nothing new.
  - Nobody is enrolled who is suppressed or has an open opt-out row (PRD-081 ``GE-R9``): the
    suppression index and the open opt-outs are re-read here, at dispatch, for every approved
    person — a lead id through its own approved row — by address and by name plus domain, on
    the Saleshandy path and the shared adapter's alike, before anything is asked of a vendor.
    A refusal counts and says why; it never names the person (``agent.enroll_suppression``).
  - Nobody is enrolled who is on the vendor's own Do Not Contact list, and nobody at all while
    that list cannot be read (:mod:`agent.enroll_dnc`).
  - Nobody is enrolled unless the paused sequence in Saleshandy still says exactly what was
    approved: the approval covers the copy as well as the people (client issue #244), so the
    sequence is read back first and any difference refuses the whole enrollment.
  - Nobody is enrolled unless the profile's own records say the load may go ahead: the
    compliance preflight for THIS sequence is on record and did not fail, the copy is the copy
    that was digested at staging, and a pilot-limited campaign is not growing past its ceiling
    (:mod:`gtm_core.load_preconditions`, A5). These are read before anything is read from
    Saleshandy, and an unreadable record refuses rather than passes.
  - Every dispatch (success or failure) is audited via ``ledgers.append_history`` — a ledger
    write failure never blocks the caller from returning the outcome.
"""

from __future__ import annotations

import datetime
import json
import logging
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, cast

from agent.enroll_dnc import saleshandy_dnc_refusal
from agent.enroll_intents import (  # noqa: F401
    call_provider,
    claim_enrollment,
    classify_provider_result,
    refusal_reasons,
    without_refused,
)
from agent.enroll_provider import adapter_for, draft_provider, provider_refusal
from agent.enroll_suppression import safe_detail
from agent.enroll_suppression import suppression_refusal as _suppression_refusal
from gtm_core.copy_words import normalise_copy, variant_words
from gtm_core.dispatch_intents import FileIntentStore

log = logging.getLogger(__name__)

#: The closed set of enrollment request shapes an approved draft may declare — mirrors
#: gtm_core.packs.loader's external_effect vocabulary in spirit: adding a third tool here
#: needs its own branch below, never an implicit fallthrough.
_ENROLL_TOOLS = frozenset({"add_leads_to_sequence", "import_prospects_to_sequence"})

#: ``GET /sequences`` lists every sequence in the account; the approved one must turn up
#: within this many pages, or enrollment is refused rather than assumed.
_SEQUENCE_PAGE_SIZE = 1000
_MAX_SEQUENCE_PAGES = 20

# The words a recipient reads — one definition of "the same copy", shared with the digest
# recorded at staging (gtm_core.load_preconditions), so the two can never disagree.
_normalise_copy = normalise_copy
_variant_words = variant_words


def _read_json(raw: str) -> Any:
    """A Saleshandy response body, or the ``[saleshandy-error] …`` string it came back as."""
    if raw.startswith("[saleshandy-error]"):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return "[saleshandy-error] non-JSON response"


def _unreadable(what: str, body: Any) -> str:
    return f"could not read {what} from Saleshandy: {body if isinstance(body, str) else 'unexpected response'}"


async def _live_step_ids(api_key: str, sequence_id: str) -> tuple[list[str] | None, str | None]:
    """The approved sequence's step ids as Saleshandy lists them, or why they can't be used.

    The draft's ``sequence_id`` is model-written, so the sequence must also still be PAUSED:
    enrolling people into an active sequence sends to them, which no gate here approves.
    """
    from agent.mcp.saleshandy.server import _list_sequences_page_request

    for page in range(1, _MAX_SEQUENCE_PAGES + 1):
        body = _read_json(await _list_sequences_page_request(api_key, page, _SEQUENCE_PAGE_SIZE))
        rows = body.get("payload") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return None, _unreadable("the sequence", body)
        match = next((s for s in rows if isinstance(s, dict) and s.get("id") == sequence_id), None)
        if match is not None:
            if match.get("active") is not False:
                return None, f"sequence {sequence_id!r} is not paused in Saleshandy"
            steps = match.get("steps")
            if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
                return None, _unreadable("the sequence's steps", match)
            return [str(step.get("id")) for step in steps], None
        if len(rows) < _SEQUENCE_PAGE_SIZE:
            break
    return None, f"sequence {sequence_id!r} was not found in Saleshandy"


async def _live_copy_refusal(api_key: str, draft: dict) -> str | None:
    """Why the paused sequence in Saleshandy is not the copy the operator approved, or ``None``.

    The approval binds the draft's bytes — the people AND the copy — but the copy already sits
    in Saleshandy, staged before the gate. So read it back and refuse unless the sequence has
    exactly the approved steps, each with exactly the approved variants word for word and link
    for link: a step the approval never saw, a variant added or dropped, or wording or a link
    edited in Saleshandy after approval all stop the enrollment.
    """
    from agent.mcp.saleshandy.server import _get_step_variants_request

    steps = draft.get("steps")
    if not isinstance(steps, list) or not steps:
        return "the approved draft carries no sequence copy"
    sequence_id = draft["sequence_id"]
    live_ids, refusal = await _live_step_ids(api_key, sequence_id)
    if refusal is not None:
        return refusal
    approved = {str(step["step_id"]): step["variants"] for step in steps}
    if sorted(cast("list[str]", live_ids)) != sorted(approved):  # refusal is the only None ids
        return "the sequence's steps in Saleshandy are not the approved steps"
    for step_id, variants in approved.items():
        body = _read_json(await _get_step_variants_request(api_key, sequence_id, step_id))
        live = body.get("payload") if isinstance(body, dict) else body
        if not isinstance(live, list):
            return _unreadable(f"step {step_id!r}", body)
        live_words = sorted(_variant_words(v.get("payload")) for v in live if isinstance(v, dict))
        if live_words != sorted(_variant_words(v) for v in variants):
            return f"step {step_id!r} in Saleshandy does not match the approved copy"
    return None


async def _import_rows(api_key: str, prospects: list[dict]) -> tuple[list[dict] | None, str | None]:
    """Approved rows keyed by field label, in the documented import shape
    ``[{"fields": [{"id", "value"}]}]``. A label the account has no field for — or more than
    one — refuses the import: dropping it would enroll people without a value (a personalised
    ``Why Now`` line) that the approved copy relies on. Empty values are not sent."""
    from agent.mcp.saleshandy.server import _list_fields_request

    body = _read_json(await _list_fields_request(api_key))
    fields = body.get("payload") if isinstance(body, dict) else None
    if not isinstance(fields, list):
        return None, _unreadable("prospect fields", body)
    ids: dict[str, list] = {}
    for field in fields:
        if isinstance(field, dict):
            ids.setdefault(str(field.get("label", "")).strip().casefold(), []).append(
                field.get("id")
            )
    labels = sorted({label for row in prospects for label in row})
    unmatched = [label for label in labels if len(ids.get(label.strip().casefold(), [])) != 1]
    if unmatched:
        return None, f"Saleshandy has no single field for: {', '.join(unmatched)}"
    rows = [
        {
            "fields": [
                {"id": ids[label.strip().casefold()][0], "value": value}
                for label, value in row.items()
                if value.strip()
            ]
        }
        for row in prospects
    ]
    return rows, None


@dataclass(frozen=True)
class EnrollDispatchOutcome:
    """What the dispatch did. ``detail`` carries the Saleshandy response (or a
    ``[saleshandy-error] …`` string) for the operator/ledger — never a secret, the
    connector's own robustness contract guarantees the key is never echoed into it, and
    never a person: per-lead lists dropped, addresses masked (``enroll_suppression.safe_detail``)."""

    ok: bool
    status: str  # enrolled | enroll_failed | not_configured | dry_run
    detail: str = ""
    #: F4. ``code`` names a refusal by the intent ledger (already_dispatched | outcome_unknown |
    #: intent_ledger_unreadable | on_hold) — ``status`` stays ``enroll_failed`` so every history reader
    #: sees the event names it always did. ``batch_id`` is the intent this dispatch wrote;
    #: ``sent_state`` is what the provider response PROVED (ok | not_sent | unknown); ``open_batches``
    #: are the unsettled intents a refused repeat ran into.
    code: str | None = None
    batch_id: str | None = None
    sent_state: str | None = None
    open_batches: tuple[str, ...] = ()
    #: Who the vendor left out of a batch that otherwise went in: reasons and counts, never a person.
    left_out: str = ""
    #: Opted-out people the vendor's list is missing (``enroll_dnc.OWED_CODE``): for the review page only,
    #: so kept out of ``repr`` and never written to a log or the ledger.
    owed: tuple[str, ...] = dc_field(default=(), repr=False)

    def operator_line(self) -> str:
        if self.code is not None:
            return self.detail
        if self.sent_state == "unknown":
            return (
                "⚠️ I can't tell whether these leads were enrolled (the request did not finish). "
                "Open the sequence and check, then tell me — a repeat is blocked until you do."
            )
        if self.status == "not_configured":
            return (
                "⚠️ No Saleshandy API key configured for this profile — enrollment gate "
                "approved, but nothing was sent."
            )
        if self.status == "dry_run":
            return "🧪 Dry run — no lead was enrolled."
        if not self.ok:
            return f"❌ Enrollment failed: {self.detail}"
        left_out = f" Not added: {self.left_out}." if self.left_out else ""
        return "✅ Leads enrolled into the paused sequence." + left_out


#: Saleshandy field labels (what an approved draft is keyed by) → the lowercase column
#: names the lane gate reads. The draft speaks the import API's vocabulary because that is
#: what it will be POSTed as; the lane gate speaks the prospect CSV's. Without this
#: projection every row would carry no email and no identity, and the gate would match
#: nothing — a check that cannot discriminate is not a check (§R18). The name fields are for the
#: suppression re-check (PRD-081 verify C4(a)): an opt-out held by name plus domain, the key that
#: survives a re-sourced address, can only match a row that carries the name. The lane gate reads none.
_LANE_ROW_ALIASES = {
    "email": "email",
    "work email": "email",
    "first name": "first",
    "last name": "last",
    "name": "name",
    "full name": "name",
    "company": "company",
    "company domain": "company_domain",
    "domain": "company_domain",
    "account id": "account_id",
    "lane": "lane",
    "id": "id",
}


def _lane_rows(prospect_list: list[dict]) -> list[dict]:
    """Project label-keyed approved rows onto the lane gate's row shape."""
    rows: list[dict] = []
    for row in prospect_list:
        projected: dict = {}
        for label, value in row.items():
            key = _LANE_ROW_ALIASES.get(str(label).strip().casefold())
            if key and str(value or "").strip():
                projected[key] = value
        rows.append(projected)
    return rows


def _lane_refusal(draft: dict, ledgers: Any, cfg: Any) -> str | None:
    """Re-run the lane/verdict/account-status gate at dispatch, from lanes-state on disk.

    Why here and not only in the CLI. ``gtm_core/enrollment_gate.py`` holds the rules that
    stop a hold/excluded/unrouted row being enrolled, but its only caller was
    ``account_integrity --require-verdict`` — a CLI the *brain* is told to run by skill
    prose. A gate that holds only when the model chooses to invoke it is not a gate
    (§R13: a permanent ban lives in code, not prose). This runs it on the dispatch path
    instead, beside the paused-sequence and copy-match checks, so it holds on every
    enrollment regardless of what any skill did or skipped.

    Recomputed from ``lanes-state.jsonl`` rather than read off the draft: the draft is
    model-written, the lane state is not.

    Fail-closed at every step — an unresolvable profile, an unprojectable row, or an
    unreadable lane state all refuse. This is a PII egress to a third-party processor;
    "could not check" must never mean "go ahead".
    """
    prospects = draft.get("prospect_list")
    if not isinstance(prospects, list) or not prospects:
        # add_leads_to_sequence carries opaque lead_ids with no rows to check. Those are
        # refused upstream by the copy match; there is nothing lane-shaped to verify here.
        return None

    profile = getattr(ledgers, "profile", None)
    if not profile:
        return (
            "cannot verify enrollment lanes: no profile on the ledger handed to the "
            "dispatcher — refusing rather than enrolling unchecked"
        )

    rows = _lane_rows(prospects)
    missing = sum(1 for r in rows if not r.get("email"))
    if missing:
        return (
            f"cannot verify enrollment lanes: {missing} of {len(rows)} approved rows carry no "
            f"recognisable email field, so they cannot be joined to lanes-state"
        )

    from gtm_core.enrollment_gate import check_account_status, check_enrollment_lanes
    from gtm_core.prospect_paths import evals_dir

    content_root = getattr(cfg, "content_root", None)

    # Bind only where the mechanism being guarded is actually in use. A tenant that never
    # ran the lane router has no lanes-state.jsonl and therefore no lane a row could
    # violate — refusing there would block a legitimate enrollment on the absence of a
    # feature. `check_enrollment_lanes` itself refuses on a missing file, which is right
    # for the CLI (the operator IS mid-lane-routing and is told to run `lanes route`) and
    # wrong here. Present-but-unreadable still refuses: that is a broken guard, not an
    # unused one.
    try:
        in_use = (evals_dir(profile, content_root) / "lanes-state.jsonl").is_file()
    except Exception:  # noqa: BLE001 — an unresolvable path is not a licence to enroll
        return "cannot verify enrollment lanes: lane state path did not resolve"
    if not in_use:
        log.info(
            "enrollment lane gate: no lanes-state.jsonl for profile=%s — lane routing not "
            "in use, lane checks skipped (copy-match and paused-sequence checks still ran)",
            profile,
        )
        return None

    fieldnames = sorted({k for r in rows for k in r})
    refusal, _lane = check_enrollment_lanes(
        rows,
        profile,
        "",
        fieldnames,
        want="send",
        content_root=content_root,
        allow_unattended_holds=True,
    )
    if refusal:
        return refusal
    return check_account_status(rows, profile, content_root=content_root)


def _load_refusal(draft: dict, ledgers: Any, cfg: Any) -> str | None:
    """Why the profile's own records say this load must not go ahead, in plain words, or None.

    The compliance preflight used to be a command whoever drove the load had to choose to run;
    this makes it a precondition of the one path that loads people. Local reads only (history,
    cells.toml), so it runs before any network call. The rules and their wording live in
    :mod:`gtm_core.load_preconditions`, shared with the Claude Code hook.
    """
    from gtm_core.load_preconditions import load_refusal

    profile, root = getattr(ledgers, "profile", None), getattr(cfg, "content_root", None)
    refusal = load_refusal(profile, root, draft, ledgers=ledgers)
    return refusal.render() if refusal is not None else None


def _stamp_enrolments(cfg: Any, ledgers: Any, draft: dict, *, failed: bool) -> None:
    """Record who was enrolled (R6.2). A write failure is logged and never undoes an enrolment."""
    if failed:
        return
    try:
        from gtm_core import enrollment_gate, enrolments

        enrolments.record(cfg.content_root, ledgers.profile, draft)
        enrollment_gate.promote_enrolled_unattended_holds(
            getattr(cfg, "content_root", None), getattr(ledgers, "profile", ""), draft
        )
    except Exception:  # noqa: BLE001 - the people are already enrolled; the stamp is a record
        log.exception("Failed to write enrolments.jsonl")


def _expiry_refusal(draft: dict) -> str | None:
    """Why an approved draft is past its ``expires_on`` date, or ``None`` when it is not."""
    expires_on = draft.get("expires_on")
    if not expires_on:
        return None
    try:
        exp_date = datetime.date.fromisoformat(str(expires_on).strip())
    except ValueError:
        return f"draft has invalid expires_on {expires_on!r}"
    if datetime.date.today() > exp_date:
        return f"draft expired on {expires_on}"
    return None


async def _prechecks(
    cfg: Any, ledgers: Any, api_key: str, tool: str, draft: dict
) -> tuple[str | None, bool, list | None]:
    """Every refusal that needs no write: expiry, suppression, lane, records, live copy, field mapping.

    Returns ``(refusal, from_records, rows)``; ``from_records`` marks a refusal that is already a full
    plain-words sentence. An unexpected shape refuses (audited by the caller), it never raises.
    """
    rows = None
    refusal = _expiry_refusal(draft)
    from_records = False
    try:
        if refusal is None:
            refusal = _suppression_refusal(draft, ledgers, cfg)
        if refusal is None:
            refusal = _lane_refusal(draft, ledgers, cfg)
        if refusal is None:
            refusal = _load_refusal(draft, ledgers, cfg)
            from_records = refusal is not None
        if refusal is None:
            refusal = await _live_copy_refusal(api_key, draft)
        if refusal is None and tool == "import_prospects_to_sequence":
            rows, refusal = await _import_rows(api_key, draft["prospect_list"])
    except Exception as exc:  # noqa: BLE001 — an unexpected shape refuses, audited, never raises
        log.exception("dispatch_approved_enrollment: pre-enrollment check failed")
        refusal = f"could not verify the sequence before enrolling: {type(exc).__name__}"
    return refusal, from_records, rows


async def dispatch_approved_enrollment(
    cfg: Any,
    ledgers: Any,
    *,
    draft: dict,
    dry_run: bool = False,
    intents: Any = None,
) -> EnrollDispatchOutcome:
    """Enroll exactly the approved lead/prospect list, or refuse. Never raises.

    ``draft`` is the parsed, approved enrollment request — typically
    :func:`agent.gate_actions.promote_enroll_draft`'s return value, so it is already
    shape-validated (a recognised ``tool``, non-empty ``sequence_id``/``step_id``, the approved
    ``steps`` copy, and the matching lead/prospect list). Before any enroll call the paused
    sequence is read back and must match ``steps`` (:func:`_live_copy_refusal`), and prospect
    rows are mapped to Saleshandy field ids (:func:`_import_rows`); either failing refuses the
    enrollment with the reason. ``cfg`` supplies ``cfg.saleshandy_api_key`` — already
    workspace-scoped via BYOK on the backend (``backend/session.py``), or the VPS's own
    Doppler-injected key (``agent/config.py``). A missing key fails closed: no dispatch, no
    exception, no fallback to any other source. ``dry_run`` never dispatches — it is
    structurally impossible for it to reach Saleshandy, mirroring
    ``agent.publish_dispatch.dispatch_approved_publish``.
    """
    tool = draft.get("tool")
    if tool not in _ENROLL_TOOLS:
        return EnrollDispatchOutcome(
            ok=False, status="enroll_failed", detail=f"unrecognized draft tool {tool!r}"
        )

    if (refused := provider_refusal(ledgers, draft, EnrollDispatchOutcome)) is not None:
        return refused
    if (provider := draft_provider(draft)) != "saleshandy":
        return await adapter_for(provider)(
            cfg, ledgers, draft=draft, dry_run=dry_run, intents=intents
        )

    api_key = getattr(cfg, "saleshandy_api_key", None)
    if not api_key:
        log.warning(
            "dispatch_approved_enrollment: no saleshandy_api_key configured — not enrolling"
        )
        return EnrollDispatchOutcome(ok=False, status="not_configured")

    # A dry run stops here: it must be structurally impossible for it to dispatch.
    if dry_run:
        return EnrollDispatchOutcome(ok=False, status="dry_run")

    refusal, from_records, rows = await _prechecks(cfg, ledgers, api_key, tool, draft)
    refusal_code: str | None = None
    if refusal is None:
        refusal, refusal_code = await saleshandy_dnc_refusal(cfg, ledgers, draft)

    # Claim-before-call (F4): write the INTENT before the provider call, so a crash, timeout or 5xx can
    # never be mistaken for "nothing was sent". Overlapping an earlier batch refuses the WHOLE batch.
    store = intents if intents is not None else FileIntentStore(ledgers)
    claim = None
    open_batches: tuple[str, ...] = ()
    if refusal is None:
        claim, refusal, refusal_code, open_batches = await claim_enrollment(store, draft, tool)

    sent_state: str | None = None
    if refusal is not None:
        # A refusal from the records is already a full plain-words sentence ("I haven't loaded
        # anyone. That's because …"); the older fragments keep the prefix they always had.
        full_sentence = from_records or refusal_code is not None
        raw, is_error = (refusal if full_sentence else f"nothing enrolled — {refusal}"), True
    else:
        raw, intent_state = await call_provider(api_key, tool, draft, rows)
        is_error = intent_state != "dispatched"
        sent_state = {"dispatched": "ok", "failed": "not_sent", "unknown": "unknown"}[intent_state]
        try:
            await store.record_outcome(cast("Any", claim).batch_id, intent_state)
        except Exception:  # noqa: BLE001 — unrecorded stays an open intent, which reads as unknown
            log.exception("Could not record the enrollment outcome; the intent stays open")
    event = "enroll_failed" if is_error else "enrolled"
    enrolled = without_refused(raw, draft)
    left_out = "" if is_error else refusal_reasons(raw)
    raw = safe_detail(raw)  # history and the operator see no person (PRD-081 verify C-F4)
    outcome = EnrollDispatchOutcome(
        ok=not is_error,
        status=event,
        detail=raw,
        code=refusal_code,
        batch_id=claim.batch_id if claim is not None and claim.ok else None,
        sent_state=sent_state,
        open_batches=open_batches,
        left_out=left_out,
    )
    _stamp_enrolments(cfg, ledgers, enrolled, failed=is_error)

    # Audit, written by the component that actually dispatched — never trusted to the model.
    try:
        lead_count = len(draft.get("lead_ids") or draft.get("prospect_list") or [])
        row = {
            "event": event,
            "skill": "email-sequence",
            "tool": tool,
            "sequence_id": draft.get("sequence_id"),
            "step_id": draft.get("step_id"),
            "lead_count": lead_count,
            "detail": raw if is_error else left_out or None,
        }
        if from_records:
            row["reason_code"] = "load_preconditions"
        if refusal_code is not None:
            row["reason_code"] = refusal_code
        # F4: the intent ledger's verdict, so the two surfaces can be compared
        if sent_state is not None:
            row["intent_outcome"] = intent_state
            row["batch_id"] = outcome.batch_id
        ledgers.append_history(row)
    except Exception:  # noqa: BLE001 — a ledger write must never break the caller
        log.exception("Failed to write enrollment history")

    return outcome
