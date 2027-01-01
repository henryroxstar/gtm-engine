"""lemlist's gated enrol: one request per lead, never retried, one outcome per lead.

A mixin for :class:`~agent.mcp.sequencer.adapters.lemlist.LemlistAdapter`. lemlist has no batch route, so a
multi-lead enrol is a SEQUENCE of single ``POST /campaigns/{id}/leads`` requests under the one claim the
dispatcher took. Each request is ``gated=True`` (so the shared request path sends it once and does not retry
it) and carries every key of ``PINNED_ENROLL_FLAGS`` in its query string.

Outcomes, per lead:

* ``dispatched`` — HTTP 200 with a lead id back: the lead was created in the campaign (it waits in lemlist's
  review queue; nothing launches it from here).
* ``skipped`` — nothing was enrolled by this request: HTTP 400 (lemlist's answer for "already in this
  campaign", though the shared request path does not keep the body, so other 400 causes read the same way)
  and HTTP 409 (the person is in ANOTHER campaign and was NOT added here). Never counted as enrolled.
* ``failed`` — a definite refusal (other 4xx) or a lead that was never sent because its address is malformed.
* ``unknown`` — a timeout, 5xx, 408, redirect or an unreadable 200. The request may have been processed. The
  loop STOPS here: no further lead is sent, so a human resolves this one first.

A 401/402/403/429 also stops the loop (every later lead would get the same answer) but is ``failed``: the
vendor said no.
"""

from __future__ import annotations

import json
from typing import Any

from agent.mcp.sequencer.adapter import err
from agent.mcp.sequencer.adapters.lemlist_common import (
    PINNED_ENROLL_FLAGS,
    http_status,
    is_email,
    valid_id,
)
from gtm_core.sequencer_vocab import NOT_CONFIGURED

#: Statuses after which the rest of the batch would meet the same answer.
_STOP_STATUSES = frozenset({401, 402, 403, 429})

#: Column labels (case-insensitive) mapped to lemlist's lead fields. Any other column is passed through under
#: its own name and lemlist stores it as a custom variable.
_FIELD_ALIASES = {
    "email": "email",
    "first name": "firstName",
    "firstname": "firstName",
    "last name": "lastName",
    "lastname": "lastName",
    "company": "companyName",
    "company name": "companyName",
    "companyname": "companyName",
    "company domain": "companyDomain",
    "companydomain": "companyDomain",
    "job title": "jobTitle",
    "jobtitle": "jobTitle",
    "title": "jobTitle",
    "linkedin url": "linkedinUrl",
    "linkedinurl": "linkedinUrl",
    "phone": "phone",
    "icebreaker": "icebreaker",
    "timezone": "timezone",
}


def lead_field(label: Any) -> str | None:
    """The lead field a column label fills, or ``None`` when it passes through as a custom variable. The
    one reading of a label: the enrolment's suppression re-check reads person labels through it
    (``agent.enroll_suppression``)."""
    return _FIELD_ALIASES.get(str(label).strip().casefold())


def _lead_body(row: Any) -> dict[str, str] | None:
    """The request body for one prospect row, or ``None`` if it has no email column."""
    if not isinstance(row, dict):
        return None
    body: dict[str, str] = {}
    for key, value in row.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        name = lead_field(key) or str(key).strip()
        if name:
            body[name] = str(value).strip()
    if "email" not in body:
        return None
    body["email"] = body["email"].casefold()
    return body


def _classify(data: Any, failure: str | None) -> tuple[str, str, bool]:
    """``(outcome, reason, stop)`` for one request's result."""
    if failure is None:
        ok = isinstance(data, dict) and isinstance(data.get("_id"), str) and data["_id"]
        return ("dispatched", "created", False) if ok else ("unknown", "unreadable_200", True)
    if failure == NOT_CONFIGURED:
        return "failed", "no_api_key", True
    status = http_status(failure)
    if status == 400:
        return "skipped", "http_400: already in this campaign, or rejected", False
    if status == 409:
        return "skipped", "in_another_campaign: not enrolled here", False
    if status in _STOP_STATUSES:
        return "failed", f"http_{status}", True
    if status is not None and 400 <= status < 500 and status != 408:
        return "failed", f"http_{status}", False
    if "refused:" in failure:
        return "failed", "route_refused", True
    return "unknown", failure.removeprefix("[sequencer-error]").strip(), True


class LemlistEnroll:
    #: How a column label is read as a lead field (``agent.enroll_suppression`` reads person labels so).
    lead_field = staticmethod(lead_field)
    request: Any
    campaign_state: Any
    is_non_sending: Any

    async def enroll(self, campaign_id: str, rows: list[dict]) -> str:
        """Enrol ``rows`` one request at a time. Returns a JSON object listing every lead's outcome, or an
        error string when nothing was attempted. Re-reads the campaign first and refuses unless it is still
        draft/paused with auto-review off, so a drifted campaign receives no request at all."""
        cid = valid_id(campaign_id)
        if cid is None:
            return err("campaign_id is not a lemlist campaign id")
        if not isinstance(rows, list) or not rows:
            return err("rows must be a non-empty list of prospect rows")
        state = await self.campaign_state(cid)
        if isinstance(state, str):
            return state
        if not self.is_non_sending(state):
            return err(
                "the campaign is not draft or paused with auto-review off, so nothing was enrolled"
            )
        results: list[dict] = []
        pending: list[tuple[str, dict[str, str]]] = []
        seen: set[str] = set()
        for row in rows:
            body = _lead_body(row)
            email = body["email"] if body else ""
            if body is None or not is_email(body["email"]):
                results.append(
                    {"email": email, "outcome": "failed", "reason": "no_valid_email_column"}
                )
            elif email in seen:
                results.append(
                    {"email": email, "outcome": "skipped", "reason": "duplicate_in_batch"}
                )
            else:
                seen.add(email)
                pending.append((email, body))
        stopped, not_attempted = None, []
        for index, (email, body) in enumerate(pending):
            data, failure = await self.request(
                "POST",
                f"/campaigns/{cid}/leads",
                params=dict(PINNED_ENROLL_FLAGS),
                json_body={**body, **PINNED_ENROLL_FLAGS},
                gated=True,
            )
            outcome, reason, stop = _classify(data, failure)
            item = {"email": email, "outcome": outcome, "reason": reason}
            if outcome == "dispatched":
                item["leadId"] = data["_id"]
            results.append(item)
            if stop:
                stopped = reason
                not_attempted = [e for e, _ in pending[index + 1 :]]
                break
        counts = {k: sum(r["outcome"] == k for r in results) for k in _OUTCOMES}
        return json.dumps(
            {
                "message": "",
                "payload": {
                    "campaignId": cid,
                    "results": results,
                    "counts": counts,
                    "not_attempted": not_attempted,
                    "stopped": stopped,
                    "complete": stopped is None and counts["unknown"] == 0,
                },
            },
            ensure_ascii=False,
        )


_OUTCOMES = ("dispatched", "skipped", "failed", "unknown")
