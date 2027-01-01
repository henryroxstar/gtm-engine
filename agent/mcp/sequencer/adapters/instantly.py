"""The Instantly adapter (API v2, Bearer key, integer campaign status).

Staging lives in :mod:`instantly_staging`, reads in :mod:`instantly_reads`, the route table in
:mod:`instantly_routes`; this module holds the class, the gated Python-only side (campaign state and copy
read-back, the compliance-settings read, the ONE enrol request, the ONE do-not-contact add, the block-list
read-back) and the one dedicated limiter.

Facts this adapter rests on (OpenAPI 2.0.0 read 2026-10-30; the live contract test settles the rest):

* ``status`` is read-only. 0 Draft and 2 Paused are the only states enrolment may proceed in, compared by
  exact type and value (``False``, ``0.0``, ``"0"`` are refused). The status a NEW campaign gets is not
  documented, so ``create_sequence`` reads it back and refuses to go on unless it is 0 or 2.
* No ``x-as-workspace`` header is ever sent: ``request`` is the only path to the wire, it sets exactly
  ``Authorization`` / ``Content-Type`` / ``Accept``, and this class adds no headers.
* ``GET /emails`` is limited to 20 calls a minute (workspace-wide, any key); everything else is 100/s and
  6,000/min. The inbox reads wait on a dedicated bucket, per key, shared by every adapter in the process.
  Several processes (a sweep and a brain session) still share the one workspace limit; the shared
  ``(workspace, provider)`` bucket in PRD §3.A closes that, and this class asks it for an
  ``instantly:emails`` bucket through the ``limiter`` seam so it can.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from agent.mcp.sequencer.adapter import (
    CampaignState,
    InProcessLimiter,
    RateLimiter,
    SequencerAdapter,
    enrol_aggregate,
    err,
)
from agent.mcp.sequencer.adapters.instantly_common import (
    SIGNATURE_TAG,
    fetch_all,
    is_email,
    is_int,
    is_uuid,
    key_hash,
    raw_steps,
    read_campaign,
    strip_signature,
)
from agent.mcp.sequencer.adapters.instantly_reads import ReadsMixin
from agent.mcp.sequencer.adapters.instantly_routes import ALLOWED_ROUTES, DENIED_ROUTES
from agent.mcp.sequencer.adapters.instantly_shapes import DNC_MAX_PAGES, dnc_entry
from agent.mcp.sequencer.adapters.instantly_staging import StagingMixin
from agent.mcp.sequencer.adapters.instantly_webhooks import WebhooksMixin

EMAILS_PER_MINUTE = 18  # the vendor allows 20; two are left for a human or another process
MAX_ENROLL_ROWS = 1000
MAX_DNC_VALUES = 1000
#: Mailboxes per account read: half a page, so a filtered reply is never a full page that needs a cursor.
_ACCOUNTS_PER_READ = 50
_EMAIL_BUCKETS: dict[str, InProcessLimiter] = {}
_UNSUBSCRIBE_TAG = re.compile(r"\{\{\s*unsubscribe\s*\}\}", re.IGNORECASE)
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")

#: Saleshandy-style field labels (and Instantly's own names) -> the lead field they fill. Any other label
#: becomes a custom variable under the label as given.
_LEAD_FIELDS = {
    "email": "email",
    "email_address": "email",
    "first_name": "first_name",
    "firstname": "first_name",
    "last_name": "last_name",
    "lastname": "last_name",
    "company": "company_name",
    "company_name": "company_name",
    "job_title": "job_title",
    "title": "job_title",
    "phone": "phone",
    "website": "website",
    "personalization": "personalization",
}


def _label(key: Any) -> str:
    return str(key).strip().casefold().replace(" ", "_").replace("-", "_")


def lead_field(label: Any) -> str | None:
    """The lead field a row label fills, or ``None`` for a custom variable. The one reading of a label:
    the enrolment's suppression re-check reads person labels through it (``agent.enroll_suppression``)."""
    return _LEAD_FIELDS.get(_label(label))


def _lead_from_row(row: Any) -> dict | str:
    """One Instantly lead from a label-keyed row, or a plain-words reason the row cannot be sent."""
    if not isinstance(row, dict):
        return "every row must be an object keyed by field label"
    lead: dict[str, Any] = {}
    custom: dict[str, str] = {}
    for key, value in row.items():
        if not isinstance(value, str):
            return "every row value must be text"
        if not value.strip():
            continue
        field = lead_field(key)
        if field is None:
            name = str(key).strip()
            if not name or len(name) > 64 or name in custom:
                return "a row has an unusable or repeated field label"
            custom[name] = value
        elif field in lead:
            return f"a row fills {field} twice"
        else:
            lead[field] = value.strip()
    if not is_email(lead.get("email")):
        return "every row needs a valid Email"
    if custom:
        lead["custom_variables"] = custom
    return lead


def _enroll_leads(campaign_id: Any, rows: Any) -> tuple[list[dict], list[str]] | str:
    if not is_uuid(campaign_id):
        return "campaign id is not a valid Instantly campaign id"
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ENROLL_ROWS:
        return f"rows must be a list of 1 to {MAX_ENROLL_ROWS} leads"
    leads = [_lead_from_row(r) for r in rows]
    bad = next((lead for lead in leads if isinstance(lead, str)), None)
    if bad is not None:
        return bad
    return leads, [lead["email"] for lead in leads]  # type: ignore[index,misc]


def _enroll_outcome(data: Any, emails: list[str]) -> str:
    """What the vendor says happened to each lead. A reply that cannot say who was enrolled is ``unknown``
    (the request may have gone through), never ``dispatched``."""
    created = data.get("created_leads") if isinstance(data, dict) else None
    uploaded = data.get("leads_uploaded") if isinstance(data, dict) else None
    made = (
        {
            str(c.get("email")).strip().casefold()
            for c in created
            if isinstance(c, dict) and isinstance(c.get("email"), str)
        }
        if isinstance(created, list)
        else set()
    )
    if (
        not is_int(uploaded)
        or not isinstance(created, list)
        or len(created) != uploaded
        or len(made) > len(emails)
    ):
        return err(
            "request failed: the reply did not say who was enrolled (unrecognised response shape)"
        )
    per_lead = [{"email": e, "enrolled": e.casefold() in made} for e in emails]
    enrolled = sum(1 for p in per_lead if p["enrolled"])
    if uploaded > 0 and enrolled == 0:
        # The vendor says it uploaded people but none of the addresses it names is one we sent (it may have
        # normalised them). People may be in: that is unknown, never "nobody was enrolled".
        return err("request failed: the reply did not name any address that was sent")
    keys = ("total_sent", "leads_uploaded", "in_blocklist", "duplicated_leads", "skipped_count")
    counts = {
        k: data[k]
        for k in (*keys, "invalid_email_count", "duplicate_email_count")
        if is_int(data.get(k))
    }
    return enrol_aggregate(
        enrolled,
        len(per_lead) - enrolled,
        extra={
            "status": data.get("status") if isinstance(data.get("status"), str) else None,
            "enrolled": enrolled,
            "not_enrolled": len(per_lead) - enrolled,
            "per_lead": per_lead,
            "counts": counts,
        },
    )


def _block_values(values: Any) -> list[str] | str:
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_DNC_VALUES:
        return f"values must be a list of 1 to {MAX_DNC_VALUES} addresses or domains"
    out: dict[str, None] = {}
    for raw in values:
        value = raw.strip().casefold() if isinstance(raw, str) else ""
        domain = value[1:] if value.startswith("@") else value
        if not (is_email(value) or _DOMAIN.fullmatch(domain)):
            return "every value must be an email address or a domain"
        out[domain if _DOMAIN.fullmatch(domain) and "@" not in domain else value] = None
    return list(out)


class InstantlyAdapter(WebhooksMixin, StagingMixin, ReadsMixin, SequencerAdapter):
    PROVIDER = "instantly"
    BASE_URL = "https://api.instantly.ai/api/v2"
    #: How a row label is read as a lead field (``agent.enroll_suppression`` reads person labels so).
    lead_field = staticmethod(lead_field)
    ALLOWED_ROUTES = ALLOWED_ROUTES
    DENIED_ROUTES = DENIED_ROUTES
    MAX_ENROLL_ROWS = MAX_ENROLL_ROWS
    MAX_DNC_ADD = MAX_DNC_VALUES
    _takes_dnc_address = staticmethod(is_email)
    #: Draft and Paused, as the vendor's integers; compared by exact type and value in ``is_non_sending``.
    NON_SENDING_STATES = frozenset({0, 2})
    PINNED_ENROLL_FLAGS = {
        "skip_if_in_workspace": True,
        "skip_if_in_campaign": True,
        "skip_if_in_list": True,
        "verify_leads_on_import": False,
    }
    REQUESTS_PER_MINUTE = 3000  # half of the vendor's 6,000
    SIGNATURE_TAG = SIGNATURE_TAG
    REQUIRED_TAGS = (("the mailbox signature", SIGNATURE_TAG),)

    def __init__(
        self,
        api_key: str | None = None,
        *,
        limiter: RateLimiter | None = None,
        base_url: str | None = None,
        emails_limiter: RateLimiter | None = None,
    ) -> None:
        super().__init__(api_key, limiter=limiter, base_url=base_url)
        shared = _EMAIL_BUCKETS.setdefault(key_hash(self._key), InProcessLimiter(EMAILS_PER_MINUTE))
        self._emails_limiter = emails_limiter or shared

    async def request(self, method: str, path: str, **kw: Any) -> tuple[Any, str | None]:
        """The base request, preceded by a wait on the 20-a-minute bucket for the inbox route."""
        if isinstance(method, str) and method.upper() == "GET" and path == "/emails":
            for _ in range(8):
                delay = await self._emails_limiter.acquire(f"{self.PROVIDER}:emails")
                if delay <= 0:
                    await self.limiter.acquire(f"{self.PROVIDER}:emails")
                    break
                await asyncio.sleep(min(delay, 10.0))
            else:
                return None, err(
                    "rate limited: the inbox allows 20 reads a minute; try again shortly"
                )
        return await super().request(method, path, **kw)

    # -- the gated, Python-only side -------------------------------------------------------------------
    async def campaign_state(self, campaign_id: str) -> CampaignState | str:
        camp = await read_campaign(self, campaign_id)
        if isinstance(camp, str):
            return camp
        return CampaignState(status=camp.get("status"), extra={"name": camp.get("name")})

    @staticmethod
    def _copy_of(camp: dict) -> list[dict] | str:
        steps = raw_steps(camp)
        if isinstance(steps, str):
            return steps
        out = []
        for n, step in enumerate(steps, start=1):
            variants = step.get("variants") if isinstance(step, dict) else None
            if not isinstance(variants, list) or not all(
                isinstance(v, dict)
                and isinstance(v.get("subject"), str)
                and isinstance(v.get("body"), str)
                for v in variants
            ):
                return err("unexpected response shape: a step's variants could not be read")
            out.append(
                {
                    "step_id": str(n),
                    "variants": [
                        {
                            "subject": v["subject"],
                            "content": v["body"],
                            "disabled": v.get("v_disabled") is True,
                        }
                        for v in variants
                    ],
                }
            )
        return out

    async def campaign_copy(self, campaign_id: str) -> list[dict] | str:
        """Every step and EVERY variant, disabled ones included: an extra variant fails the match."""
        camp = await read_campaign(self, campaign_id)
        return camp if isinstance(camp, str) else self._copy_of(camp)

    def comparable_content(self, content: str) -> str:
        return strip_signature(content)

    async def _signatures(self, mailboxes: list[str]) -> dict[str, str | None] | str:
        """``{address, lower-cased: signature}`` for the mailboxes the vendor returned; one it left out is
        absent. The addresses go in the documented ``emails`` filter: the single-account route would need one
        in the path, which the route check refuses."""
        found: dict[str, str | None] = {}
        for start in range(0, len(mailboxes), _ACCOUNTS_PER_READ):
            batch = ",".join(mailboxes[start : start + _ACCOUNTS_PER_READ])
            rows, failure = await fetch_all(self, "GET", "/accounts", params={"emails": batch})
            if failure is not None:
                return failure
            for row in rows or []:
                if not isinstance(row, dict) or not isinstance(row.get("email"), str):
                    return err("unexpected response shape: an account has no readable email")
                text = row.get("signature")
                found[row["email"].strip().casefold()] = text if isinstance(text, str) else None
        return found

    async def _postal_addresses(self, copy: list[dict], mailboxes: list[str]) -> dict | str:
        """The two postal-address keys. A signature is an address only if every live email sends it."""
        gap = self.signature_gap(copy)
        found = {} if gap else await self._signatures(mailboxes)
        if isinstance(found, str):
            return found
        absent = sum(1 for m in mailboxes if m.strip().casefold() not in found)
        if gap is None and absent:
            gap = f"Instantly did not return {absent} of the campaign's mailboxes"
        return {
            "mailbox_postal_address": {
                m: found.get(m.strip().casefold()) or None for m in mailboxes
            },
            "mailbox_postal_address_note": gap,
        }

    async def read_settings(self, campaign_id: str) -> dict | str:
        """``None`` is "not readable", never a pass. ``unsubscribe_present`` is read from the copy: every
        enabled variant must carry the ``{{unsubscribe}}`` tag (the vendor's own docs for that tag were not
        found, so a body that uses another spelling reads as absent, the safe direction)."""
        camp = await read_campaign(self, campaign_id)
        if isinstance(camp, str):
            return camp
        copy = self._copy_of(camp)
        mailboxes = camp.get("email_list") or []
        if isinstance(copy, str):
            return copy
        if not isinstance(mailboxes, list) or not all(isinstance(m, str) for m in mailboxes):
            return err("unexpected response shape: the campaign's mailbox list could not be read")
        addresses = await self._postal_addresses(copy, mailboxes)
        if isinstance(addresses, str):
            return addresses
        bodies = [v["content"] for s in copy for v in s["variants"] if not v["disabled"]]
        return {
            "stop_on_reply": camp.get("stop_on_reply")
            if isinstance(camp.get("stop_on_reply"), bool)
            else None,
            "unsubscribe_header": camp.get("insert_unsubscribe_header")
            if isinstance(camp.get("insert_unsubscribe_header"), bool)
            else None,
            "unsubscribe_present": all(_UNSUBSCRIBE_TAG.search(b) for b in bodies)
            if bodies
            else None,
            **addresses,
        }

    async def enroll(self, campaign_id: str, rows: list[dict]) -> str:
        """The ONE enrol request. Every pinned flag is in the body; no caller value can change one."""
        prepared = _enroll_leads(campaign_id, rows)
        if isinstance(prepared, str):
            return err(prepared)
        leads, emails = prepared
        # `blocklist_id` is deliberately absent: omitting it leaves the workspace block-list check ON.
        body = {"campaign_id": campaign_id, "leads": leads, **self.PINNED_ENROLL_FLAGS}
        data, failure = await self.request("POST", "/leads/add", json_body=body, gated=True)
        return failure if failure is not None else _enroll_outcome(data, emails)

    async def dnc_add(self, values: list[str]) -> str:
        """The ONE block-list add (single route for one value, bulk route for more). Add only."""
        cleaned = _block_values(values)
        if isinstance(cleaned, str):
            return err(cleaned)
        if len(cleaned) == 1:
            path, body = "/block-lists-entries", {"bl_value": cleaned[0]}
        else:
            path, body = "/block-lists-entries/bulk-create", {"bl_values": cleaned}
        data, failure = await self.request("POST", path, json_body=body, gated=True)
        if failure is not None:
            return failure
        if len(cleaned) == 1:
            valid = isinstance(data, dict) and isinstance(data.get("bl_value"), str)
            summary = {"requested": 1, "valid_count": 1, "invalid_count": 0}
        else:
            valid = (
                isinstance(data, dict)
                and is_int(data.get("valid_count"))
                and is_int(data.get("invalid_count"))
            )
            summary = {
                "requested": len(cleaned),
                "valid_count": data.get("valid_count") if valid else None,
                "invalid_count": data.get("invalid_count") if valid else None,
            }
        if not valid:
            return err(
                "request failed: the reply did not confirm the add (unrecognised response shape)"
            )
        return json.dumps(summary)

    async def dnc_values(self) -> set[str] | str:
        """Every block-list value: lower-cased, trimmed, an address as itself and a domain as ``@domain``.
        An incomplete read is an error string, never a smaller set."""
        entries, failure = await fetch_all(
            self, "GET", "/block-lists-entries", max_pages=DNC_MAX_PAGES
        )
        if failure is not None:
            return failure
        parsed = [dnc_entry(e) for e in entries or []]
        if None in parsed:
            return err("a block-list entry has no readable value; the read is not complete")
        return {key for _kind, key, _raw in parsed}  # type: ignore[misc]
