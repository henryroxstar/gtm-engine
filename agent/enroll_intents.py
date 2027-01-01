"""agent.enroll_intents — the enrollment dispatcher's intent-ledger half (F4).

Split out of :mod:`agent.email_dispatch` (the §R10 ratchet caps it): which recipients a draft names, what a
Saleshandy response PROVES about whether anything was sent, the claim-before-call, and the one outbound call.
:func:`agent.email_dispatch.dispatch_approved_enrollment` stays the only entry point.
"""

from __future__ import annotations

import logging
from typing import Any

from agent import inflight
from agent.permissions import email_context
from gtm_core.dispatch_intents import recipient_key
from gtm_core.sequencer_vocab import error_tail, is_error

log = logging.getLogger("agent.email_dispatch")


def enrollment_recipients(draft: dict) -> list[str]:
    """The recipient keys of an approved draft: lead ids as ``id:<n>``, prospect rows by ``Email``.

    A row without a usable email raises ``ValueError`` and the caller refuses — an unidentifiable
    recipient can never be proven not to be a duplicate.
    """
    if draft.get("tool") == "add_leads_to_sequence":
        return [recipient_key(lead_id=lead) for lead in draft.get("lead_ids") or []]
    keys = []
    for row in draft.get("prospect_list") or []:
        email = next((v for k, v in row.items() if str(k).strip().casefold() == "email"), None)
        keys.append(recipient_key(email))
    return keys


def classify_provider_result(raw: str, *, aggregate: bool = False) -> str:
    """What a sequencer response PROVES: ``dispatched`` | ``failed`` | ``unknown``.

    Fail-closed: ``dispatched`` only for a recognised success shape — a string that parses as JSON
    (an object or array, the shape every tool returns on success). Anything else, including an empty
    string, a bare word or an error prefix we do not recognise, is ``unknown`` and blocks a repeat.

    An explicit 4xx (except 408 Request Timeout) or a pre-send validation refusal proves nothing was
    accepted (``failed``); a timeout, connection error, 5xx, 408 or an unparseable body does not — the
    request may have been processed — so it is ``unknown``. Both the ``[sequencer-error]`` prefix and the
    legacy ``[saleshandy-error]`` one are classified until Saleshandy moves behind the adapter.
    """
    if not isinstance(raw, str):
        return "unknown"
    if not is_error(raw):
        return _success_state(raw, aggregate)
    tail = error_tail(raw)
    if tail.startswith("HTTP"):
        code = tail[4:].split()[0] if tail[4:].split() else ""
        if code.isdigit() and 400 <= int(code) < 500 and int(code) != 408:
            return "failed"
        return "unknown"
    if tail.startswith(("request failed", "non-JSON response")):
        return "unknown"
    return "failed"  # a pre-send refusal from our own wrapper (missing key, empty list, …)


#: Saleshandy's per-person import codes (developer.saleshandy.com, read 2026-12-24).
_SH_ADDED = 10000
#: Codes that say the person was NOT added by this request, in the words the operator reads.
_SH_NOT_ADDED = {
    10100: "invalid email",
    10200: "already in this sequence",
    10300: "a custom field has the wrong type",
    10600: "duplicate",
    10700: "bounced before",
    10800: "unsubscribed",
    10900: "more than one separator in a value",
    11000: "belongs to another owner",
    12000: "active in another sequence",
}
#: "Nothing to update" / "nothing to overwrite": documented, but silent on whether the person is in the step.
_SH_UNCLEAR = frozenset({10400, 10500})


def _saleshandy_import_state(rows: list) -> str:
    """What an import reply's per-person codes prove. A list without codes is not an import reply and stays
    the ``dispatched`` every recognised Saleshandy reply is.

    A 201 is not proof: it comes back even when every person was refused. ``dispatched`` needs at least one
    person added and every code documented; ``failed`` needs every code to say "not added"."""
    if not any(isinstance(r, dict) and "status" in r for r in rows):
        return "dispatched"
    codes = [r.get("status") if isinstance(r, dict) else None for r in rows]
    known = {*_SH_NOT_ADDED, *_SH_UNCLEAR, _SH_ADDED}
    if any(type(c) is not int or c not in known for c in codes):
        return "unknown"
    added = codes.count(_SH_ADDED)
    if added < len(codes):
        log.warning("Saleshandy import: %d of %d people were added", added, len(codes))
    if added:
        return "dispatched"
    return "failed" if all(c in _SH_NOT_ADDED for c in codes) else "unknown"


def refused_people(raw: str) -> list[tuple[str, int]]:
    """``(email, code)`` for each person an import reply says was not added; empty for any other reply."""
    import json

    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return []
    rows = body.get("payload") if isinstance(body, dict) else None
    return [
        (str(r.get("email", "")).strip().casefold(), r["status"])
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict) and type(r.get("status")) is int and r["status"] in _SH_NOT_ADDED
    ]


def refusal_reasons(raw: str) -> str:
    """Why people were not added, as counts and never names: ``"2 unsubscribed, 1 duplicate"``."""
    from collections import Counter

    reasons = Counter(_SH_NOT_ADDED[code] for _, code in refused_people(raw))
    return ", ".join(f"{n} {why}" for why, n in reasons.items())


def without_refused(raw: str, draft: dict) -> dict:
    """``draft`` minus the people Saleshandy refused, for the "who was enrolled" record. Someone already in
    this sequence is in it, so they stay."""
    refused = {email for email, code in refused_people(raw) if code != 10200}
    if not refused:
        return draft
    kept = [
        row
        for row in draft.get("prospect_list") or []
        if not any(
            str(k).strip().casefold() == "email" and str(v).strip().casefold() in refused
            for k, v in row.items()
        )
    ]
    return {**draft, "prospect_list": kept}


def _success_state(raw: str, aggregate: bool = False) -> str:
    """``dispatched`` | ``failed`` | ``unknown`` for a non-error string.

    Only JSON counts as a recognised success shape. A vendor that enrols one lead per request (lemlist)
    returns an aggregate ``{"payload": {"counts": {dispatched, skipped, failed, unknown}, "complete": bool}}``:
    that is ``dispatched`` only when the whole batch was attempted and at least one lead was enrolled; a
    batch that stopped part-way after enrolling some is ``unknown`` (some people are in, so a repeat is
    blocked until a human settles it); a batch that enrolled nobody is ``failed``."""
    import json

    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return "unknown"
    if not isinstance(body, dict | list):
        return "unknown"
    payload = body.get("payload") if isinstance(body, dict) else None
    counts = payload.get("counts") if isinstance(payload, dict) else None
    if not aggregate and isinstance(payload, list):
        return _saleshandy_import_state(payload)
    if not isinstance(payload, dict) or not isinstance(counts, dict):
        # Saleshandy's own replies carry no aggregate. A sequencer behind the shared adapter ALWAYS does
        # (``enrol_aggregate``), so for it a reply without one is not a reply we understand.
        return "unknown" if aggregate else "dispatched"
    sent, unknown, failed = counts.get("dispatched"), counts.get("unknown"), counts.get("failed")
    if (
        not isinstance(sent, int)
        or isinstance(sent, bool)
        or not isinstance(unknown, int)
        or isinstance(unknown, bool)
        or not isinstance(failed, int)
        or isinstance(failed, bool)
        or unknown > 0
    ):
        return "unknown"
    if sent == 0:
        return "failed"
    if failed > 0:
        return "unknown"  # some people are in and some definitely are not: a human settles which
    return "dispatched" if payload.get("complete") is True else "unknown"


async def claim_enrollment(
    store: Any, draft: dict, tool: str
) -> tuple[Any, str | None, str | None, tuple]:
    """Write the enrollment's INTENT. Returns ``(claim, refusal, code, open_batches)``; ``refusal`` is a
    complete plain-words sentence when the batch must not go."""
    try:
        claim = await store.claim(
            str(draft.get("sequence_id", "")),
            enrollment_recipients(draft),
            tool=tool,
            provider=str(draft.get("provider") or "saleshandy").strip().casefold(),
        )
    except ValueError as exc:  # a recipient with no identity cannot be proven not to be a duplicate
        return None, f"Not sent: {exc}.", "unidentifiable_recipient", ()
    except Exception:  # noqa: BLE001 — an unreadable intent ledger cannot authorise a send
        log.exception("dispatch_approved_enrollment: the dispatch-intent ledger could not be read")
        return (
            None,
            "Not sent: I couldn't read the record of sends in progress, so I can't rule out a "
            "duplicate. Check that this profile's dispatch-intents.jsonl is readable, then try again.",
            "intent_ledger_unreadable",
            (),
        )
    if not claim.ok:
        message = claim.message
        if claim.code == "already_dispatched":
            # The shared wording lists up to five recipients; for an enrolment those are people, and
            # this becomes a history.jsonl ``detail`` no erasure can redact (PRD-081 verify C-F4).
            message = (
                f"Not sent: {len(claim.overlap)} of these recipients already went out. "
                "Nothing was sent again."
            )
        return claim, message, claim.code, claim.open_batches
    return claim, None, None, ()


async def call_provider(api_key: str, tool: str, draft: dict, rows: Any) -> tuple[str, str]:
    """The ONE outbound call. Returns ``(raw_response, intent_state)``; never raises.

    The email-context flag permits the two Saleshandy enroll verbs only during this approved dispatch
    window (mirrors ``publish_context()`` for Reap publish verbs). The request functions below don't go
    through the MCP tool-call surface at all — this is belt-and-suspenders — but it keeps the two paths
    symmetric. ``inflight.track()``: the cockpit watchdog and SIGTERM both wait for this window (F7), so a
    restart can never land between the provider call and its recorded outcome.
    """
    from agent.mcp.saleshandy.server import (
        _add_leads_to_sequence_request,
        _import_prospects_to_sequence_request,
    )

    try:
        with inflight.track("email"), email_context():
            if tool == "add_leads_to_sequence":
                raw = await _add_leads_to_sequence_request(
                    api_key,
                    draft["lead_ids"],
                    draft["sequence_id"],
                    draft["step_id"],
                    draft.get("tag_ids"),
                    draft.get("new_tags"),
                )
            else:  # import_prospects_to_sequence
                raw = await _import_prospects_to_sequence_request(
                    api_key,
                    rows,
                    draft.get("step_id", ""),
                    bool(draft.get("verify_prospects", False)),
                    draft.get("conflict_action", ""),
                )
        state = classify_provider_result(raw)
        if state == "failed" and not is_error(raw):
            if len(refused_people(raw)) < len(rows or []):
                return raw, "unknown"  # the reply does not account for everyone that was sent
            raw = f"Saleshandy added nobody: {refusal_reasons(raw)}"
        return raw, state
    except Exception as exc:  # noqa: BLE001 — blew up mid-call: we cannot know whether it sent
        log.exception("dispatch_approved_enrollment: the provider call raised")
        return f"[saleshandy-error] request failed: {type(exc).__name__}", "unknown"
