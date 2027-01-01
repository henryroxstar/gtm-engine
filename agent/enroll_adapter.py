"""The gated enrol path for a sequencer that lives behind the shared adapter (Instantly, Smartlead, lemlist).

The Saleshandy path in ``agent/email_dispatch.py`` is unchanged. This module is its vendor-neutral twin and
keeps every property of it: nothing is enrolled unless (1) the profile's own records allow the load, (2) the
campaign is still in a **non-sending state by exact type and value**, (3) the staged copy is word for word
the copy the operator approved, (4) the intent ledger can prove this is not a duplicate, and (5) the single
enrol request carries the vendor's pinned safety flags and is **never retried** — no vendor offers an
idempotency key, so a repeat could double-send.

The read-then-enroll window cannot be closed on a vendor with no conditional write (a person can activate
the campaign between the status read and the request). It is narrowed by reading the status immediately
before the one request and again after it, and recording both in the ledger row.
"""

from __future__ import annotations

import logging
from typing import Any

from agent import inflight
from agent.enroll_dnc import adapter_dnc_refusal
from agent.enroll_intents import claim_enrollment, classify_provider_result
from agent.enroll_suppression import safe_detail
from agent.mcp.sequencer.adapters import get_adapter_class
from agent.permissions import email_context
from gtm_core.copy_words import variant_words
from gtm_core.dispatch_intents import FileIntentStore
from gtm_core.sequencer_vocab import is_error, phrase

log = logging.getLogger(__name__)


def _copy_refusal(
    live: list[dict], approved_steps: list[dict], noun: str, comparable: Any = None
) -> str | None:
    """Why the staged campaign is not the approved copy, or ``None``. Vendor step ids differ, so the
    comparison is by the words each step's variants carry, in order of step."""

    def words(variants: Any) -> tuple:
        return tuple(sorted(variant_words(v) for v in variants if isinstance(v, dict)))

    def comparable_variants(variants: Any) -> list:
        if comparable is None or not isinstance(variants, list):
            return variants
        return [
            {**v, "content": comparable(v["content"])}
            if isinstance(v, dict) and isinstance(v.get("content"), str)
            else v
            for v in variants
        ]

    live_words = sorted(
        words(comparable_variants(s.get("variants"))) for s in live if isinstance(s, dict)
    )
    approved_words = sorted(words(comparable_variants(s.get("variants"))) for s in approved_steps)
    if len(live_words) != len(approved_words):
        return f"the campaign's steps in {noun} are not the approved steps"
    if live_words != approved_words:
        return f"a step in {noun} does not match the approved copy"
    return None


def chunk_prospect_list(rows: list[dict], max_rows: int) -> list[list[dict]]:
    """Split rows into chunks of at most max_rows."""
    if not rows:
        return []
    limit = max(1, max_rows)
    return [rows[i : i + limit] for i in range(0, len(rows), limit)]


def narrow_continuation(
    draft: dict,
    exclude_emails: set[str],
    *,
    parent_run_id: str | None = None,
) -> dict | None:
    """``draft`` narrowed to unattempted leads, excluding dispatched, failed, or unknown leads.

    Returns None when no leads remain.
    """
    rows = draft.get("prospect_list") or []
    c_excluded = {e.strip().casefold() for e in exclude_emails if isinstance(e, str)}
    remaining = [
        r
        for r in rows
        if not any(
            str(k).strip().casefold() in ("email", "work email")
            and str(v).strip().casefold() in c_excluded
            for k, v in r.items()
        )
    ]
    if not remaining:
        return None
    run_id = parent_run_id or (draft.get("card_ids") or ["unknown"])[0]
    return {
        **draft,
        "prospect_list": remaining,
        "continuation_of": run_id,
    }


def _lead_id_refusal(adapter: Any, draft: dict) -> str | None:
    """Refuse an ``add_leads_to_sequence`` draft: lead ids are Saleshandy Lead Finder ids, and this path
    enrols the draft's ``prospect_list``, which such a draft's approval did not check (invariant review
    of PRD-081 verify C4, item 1)."""
    if draft.get("tool") == "import_prospects_to_sequence":
        return None
    return (
        f"{phrase(adapter.PROVIDER, 'noun')} enrols prospect rows only; an add_leads_to_sequence "
        "draft (Lead Finder ids) is a Saleshandy draft"
    )


async def _prechecks(adapter: Any, cfg: Any, ledgers: Any, draft: dict) -> tuple[str | None, bool]:
    """``(refusal, from_records)``. ``from_records`` marks a refusal that is already a full sentence."""
    from agent import email_dispatch as ed

    # After expiry: a lead id is a Saleshandy notion, and this path enrols ``prospect_list`` whatever
    # ``tool`` says. Then PRD-081 GE-R9(b) (verify C4(c)): the same suppression and open opt-out
    # re-check as the Saleshandy path, of exactly the list this path enrols, every approved person by
    # address and by name plus domain, before the vendor is asked anything (campaign state, copy, block
    # list or the enrol request).
    first = (
        ed._expiry_refusal(draft)
        or _lead_id_refusal(adapter, draft)
        or ed._suppression_refusal(draft, ledgers, cfg, enrolled="prospect_list")
    )
    if first is not None:
        return first, False

    noun = phrase(adapter.PROVIDER, "noun")
    refusal = ed._lane_refusal(draft, ledgers, cfg) or ed._load_refusal(draft, ledgers, cfg)
    if refusal:
        return refusal, True
    campaign_id = draft["sequence_id"]
    state = await adapter.campaign_state(campaign_id)
    if isinstance(state, str):
        return f"could not read the campaign from {noun}: {state}", False
    if not adapter.is_non_sending(state):
        return (
            f"{phrase(adapter.PROVIDER, 'campaign')} {campaign_id!r} in {noun} is not in a paused "
            f"or draft state, so nothing was enrolled. Pause it in {noun}, then run the pack again."
        ), False
    live = await adapter.campaign_copy(campaign_id)
    if isinstance(live, str):
        return f"could not read the campaign's copy from {noun}: {live}", False
    copy_ref = _copy_refusal(live, draft.get("steps") or [], noun, adapter.comparable_content)
    if copy_ref is None and (gap := adapter.missing_tag(live)) is not None:
        copy_ref = f"in {noun}, {gap}. Put it back, then run the pack again."
    return copy_ref, False


def _save_continuation_draft(cfg: Any, ledgers: Any, draft: dict, settled_emails: set[str]) -> None:
    continuation = narrow_continuation(draft, settled_emails)
    if not continuation or not continuation.get("prospect_list"):
        return
    try:
        profile = getattr(ledgers, "profile", "default")
        pending_dir = cfg.content_root / profile / "prospects" / "sequences" / ".pending"
        pending_dir.mkdir(parents=True, exist_ok=True)
        run_id = (draft.get("card_ids") or ["unknown"])[0]
        cont_path = pending_dir / f"{run_id}.enroll-continuation.json"
        import json as _json

        cont_path.write_text(_json.dumps(continuation, indent=2), encoding="utf-8")
        log.info(
            "Wrote continuation draft to %s (%d leads remaining)",
            cont_path,
            len(continuation["prospect_list"]),
        )
    except Exception:
        log.exception("Failed to write continuation draft")


async def dispatch_adapter_enrollment(
    cfg: Any, ledgers: Any, *, draft: dict, dry_run: bool = False, intents: Any = None
) -> Any:
    """Enroll exactly the approved list into the draft's vendor, or refuse. Never raises."""
    from agent import email_dispatch as ed

    provider = str(draft.get("provider") or "").strip().casefold()
    outcome = ed.EnrollDispatchOutcome
    cls = get_adapter_class(provider)
    api_key = getattr(cfg, f"{provider}_api_key", None)
    if cls is None or not api_key:
        return outcome(ok=False, status="not_configured")
    if dry_run:
        return outcome(ok=False, status="dry_run")
    adapter = cls(api_key=api_key, limiter=getattr(cfg, "sequencer_limiter", None))
    noun = phrase(provider, "noun")

    try:
        refusal, from_records = await _prechecks(adapter, cfg, ledgers, draft)
    except Exception as exc:  # noqa: BLE001 — an unexpected shape refuses, audited, never raises
        log.exception("dispatch_adapter_enrollment: pre-enrollment check failed")
        refusal, from_records = (
            f"could not verify the campaign before enrolling: {type(exc).__name__}",
            False,
        )
    dnc_code: str | None = None
    owed: tuple[str, ...] = ()
    if refusal is None:
        # Last, so the vendor's list is as fresh as it can be when the first request goes out.
        refusal, dnc_code, owed = await adapter_dnc_refusal(adapter, cfg, ledgers, draft)

    store = intents if intents is not None else FileIntentStore(ledgers)
    rows = draft.get("prospect_list") or []
    max_chunk = getattr(adapter, "MAX_ENROLL_ROWS", 400)
    chunks = chunk_prospect_list(rows, max_chunk) or [[]]

    if refusal is not None:
        full = from_records or dnc_code is not None
        raw = safe_detail(refusal if full else f"nothing enrolled — {refusal}")
        is_failure = True
        result = outcome(ok=False, status="enroll_failed", detail=raw, code=dnc_code, owed=owed)
        _audit(
            ledgers,
            draft,
            "enroll_failed",
            raw,
            True,
            dnc_code,
            from_records,
            "not_sent",
            result,
            None,
            None,
            noun,
        )
        return result

    all_claims = []
    settled_emails: set[str] = set()
    last_raw = ""
    last_sent_state: str | None = None
    last_code: str | None = None
    is_failure = False
    first_claim = None
    open_batches: tuple[str, ...] = ()

    for chunk in chunks:
        chunk_draft = {**draft, "prospect_list": chunk}
        chunk_emails = {
            str(v).strip().casefold()
            for r in chunk
            for k, v in r.items()
            if str(k).strip().casefold() in ("email", "work email") and isinstance(v, str)
        }

        claim, chunk_refusal, code, ob = await claim_enrollment(store, chunk_draft, draft["tool"])
        if ob:
            open_batches = ob
        if first_claim is None:
            first_claim = claim

        if chunk_refusal is not None:
            is_failure = True
            last_raw = safe_detail(chunk_refusal)
            last_code = code
            last_sent_state = "unknown" if code == "intent_unknown" else "not_sent"
            _audit(
                ledgers,
                chunk_draft,
                "enroll_failed",
                chunk_refusal,
                True,
                code,
                False,
                last_sent_state,
                outcome(
                    ok=False,
                    status="enroll_failed",
                    code=code,
                    batch_id=claim.batch_id if claim else None,
                ),
                None,
                None,
                noun,
            )
            break

        all_claims.append(claim)
        raw, state_name, before, after = await _enroll_once(adapter, chunk_draft)
        chunk_failure = state_name != "dispatched"
        chunk_sent_state = {"dispatched": "ok", "failed": "not_sent", "unknown": "unknown"}[
            state_name
        ]
        last_raw = safe_detail(raw)  # no per-lead list, no address (PRD-081 verify C-F4)
        last_sent_state = chunk_sent_state

        try:
            await store.record_outcome(claim.batch_id, state_name)
        except Exception:  # noqa: BLE001 — unrecorded stays an open intent, which reads as unknown
            log.exception("Could not record the enrollment outcome; the intent stays open")

        enrolled_part = enrolled_draft(raw, chunk_draft)
        ed._stamp_enrolments(cfg, ledgers, enrolled_part, failed=chunk_failure)

        chunk_result = outcome(
            ok=not chunk_failure,
            status="enrolled" if not chunk_failure else "enroll_failed",
            detail=last_raw,
            batch_id=claim.batch_id,
            sent_state=chunk_sent_state,
        )
        _audit(
            ledgers,
            chunk_draft,
            "enrolled" if not chunk_failure else "enroll_failed",
            raw,
            chunk_failure,
            None,
            False,
            chunk_sent_state,
            chunk_result,
            before,
            after,
            noun,
        )

        settled_emails |= chunk_emails
        if chunk_failure:
            is_failure = True
            break

    _save_continuation_draft(cfg, ledgers, draft, settled_emails)

    event = "enroll_failed" if is_failure else "enrolled"
    return outcome(
        ok=not is_failure,
        status=event,
        detail=last_raw,
        code=last_code,
        batch_id=first_claim.batch_id if first_claim is not None and first_claim.ok else None,
        sent_state=last_sent_state,
        open_batches=open_batches,
    )


async def _enroll_once(adapter: Any, draft: dict) -> tuple[str, str, Any, Any]:
    """Status read, the single enrol request, status read. ``(raw, state, before, after)``."""
    campaign_id = draft["sequence_id"]
    before = await adapter.campaign_state(campaign_id)
    if isinstance(before, str) or not adapter.is_non_sending(before):
        # The campaign moved between the checks and the request: send nothing.
        return (
            "[sequencer-error] campaign state changed before the request — nothing sent",
            "failed",
            before,
            None,
        )
    rows = draft.get("prospect_list") or []
    try:
        with inflight.track("email"), email_context():
            raw = await adapter.enroll(campaign_id, rows)
    except Exception as exc:  # noqa: BLE001 — a provider call never raises out of the dispatcher
        raw = f"[sequencer-error] request failed: {type(exc).__name__}"
    after = await adapter.campaign_state(campaign_id)
    return raw, classify_provider_result(raw, aggregate=True), before, after


def enrolled_draft(raw: str, draft: dict) -> dict:
    """``draft`` narrowed to the people the vendor says were enrolled, for the "who was enrolled" stamp.

    A skipped or failed lead (already elsewhere, blocklisted, rejected) is NOT enrolled and must not be
    recorded as such. Per-lead results are used when the reply has them; otherwise the whole list counts only
    when the reply shows nobody was skipped or failed, and no one is stamped when it cannot tell."""
    import json

    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        return {**draft, "prospect_list": []}
    payload = body.get("payload") if isinstance(body, dict) else None
    counts = payload.get("counts") if isinstance(payload, dict) else {}
    per_lead = (payload or {}).get("results") if isinstance(payload, dict) else None
    if not isinstance(per_lead, list) and isinstance(body, dict):
        per_lead = body.get("per_lead")
    if isinstance(per_lead, list):
        done = {
            str(r.get("email", "")).strip().casefold()
            for r in per_lead
            if isinstance(r, dict)
            and (r.get("outcome") == "dispatched" or r.get("enrolled") is True)
        }
        rows = [
            r
            for r in draft.get("prospect_list") or []
            if any(
                str(k).strip().casefold() == "email" and str(v).strip().casefold() in done
                for k, v in r.items()
            )
        ]
        return {**draft, "prospect_list": rows}
    clean = isinstance(counts, dict) and not counts.get("skipped") and not counts.get("failed")
    return draft if clean else {**draft, "prospect_list": []}


def _raw_status(state: Any) -> Any:
    return state if isinstance(state, str) else getattr(state, "status", None)


def _audit(
    ledgers,
    draft,
    event,
    raw,
    is_failure,
    code,
    from_records,
    sent_state,
    result,
    before,
    after,
    noun,
):
    try:
        row = {
            "event": event,
            "skill": "email-sequence",
            "provider": draft.get("provider"),
            "tool": draft.get("tool"),
            "sequence_id": draft.get("sequence_id"),
            "lead_count": len(draft.get("prospect_list") or draft.get("lead_ids") or []),
            "detail": safe_detail(raw) if is_failure else None,
            "status_before": _raw_status(before),
            "status_after": _raw_status(after),
        }
        if from_records:
            row["reason_code"] = "load_preconditions"
        if code is not None:
            row["reason_code"] = code
        if sent_state is not None:
            row["intent_outcome"] = {
                "ok": "dispatched",
                "not_sent": "failed",
                "unknown": "unknown",
            }[sent_state]
            row["batch_id"] = result.batch_id
        if is_error(raw) and not is_failure:  # pragma: no cover - defensive
            row["detail"] = safe_detail(raw)
        ledgers.append_history(row)
    except Exception:  # noqa: BLE001 — a ledger write must never break the caller
        log.exception("Failed to write enrollment history for %s", noun)
