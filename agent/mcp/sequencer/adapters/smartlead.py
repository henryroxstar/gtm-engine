"""The Smartlead adapter (API v1, ``https://server.smartlead.ai/api/v1``).

**Auth.** The key rides in the ``api_key`` QUERY parameter and nowhere else (``auth_headers`` sends no
``Authorization``). A key in a URL leaks through logs, proxies and exception text, so every string this
adapter returns is scrubbed of the key in its raw, percent-encoded and plus-encoded forms, errors carry a
status code or an exception TYPE and never a message or a URL, ``repr`` names no key, and httpx's INFO URL
logging is switched off by ``adapter.py``.

**Safety shape.** A campaign is created ``DRAFTED``; the only non-sending states are the exact strings
``"DRAFTED"`` and ``"PAUSED"``. The routes that start, resume or stop a campaign, reply to or forward a
message, remove anything from the block list, delete a campaign/lead/mailbox, or change a webhook or an API
key are in ``DENIED_ROUTES`` for every HTTP method (``smartlead_routes.py``). Staging writes first check the
campaign is still ``DRAFTED``/``PAUSED``, so the brain cannot edit the copy of a live campaign after the
operator approved it.

**Sequences are replace-all.** ``POST /campaigns/{id}/sequences`` takes the WHOLE list (``id: null`` creates,
an existing ``id`` updates), so ``add_sequence_step`` is a read-modify-write: it reads the current steps,
appends the new one, writes the full list, then reads the count back. Two concurrent step writes to one
campaign can lose one (last writer wins), and a retry after an unseen success appends a duplicate step;
the dispatcher's copy read-back refuses either before anyone is enrolled.

**Enrol and block-list add** are the two gated writes: each is exactly one ``gated=True`` request, never
retried. A client-level key that cannot reach the block list gets an error naming that; there is NO
admin-key fallback.

Docs contradict themselves in many places; each is marked ``OPEN:`` where it is read, and the conservative
reading is used (see the report that accompanies this module).
"""

from __future__ import annotations

import json
import re
from types import MappingProxyType
from typing import Any
from urllib.parse import quote, quote_plus

from agent.mcp.sequencer.adapter import CampaignState, SequencerAdapter, enrol_aggregate, err
from agent.mcp.sequencer.adapters.smartlead_common import (
    Refuse,
    num_id,
    ok,
    refuse,
    shown,
    tool,
)
from agent.mcp.sequencer.adapters.smartlead_reads import ReadsMixin
from agent.mcp.sequencer.adapters.smartlead_routes import ALLOWED_ROUTES, DENIED_ROUTES
from agent.mcp.sequencer.adapters.smartlead_shapes import (
    MAX_LEADS_PER_REQUEST,
    campaign_obj,
    campaign_status,
    check_days,
    decode_schedule,
    email_variant,
    encode_schedule,
    lead_field,
    lead_from_row,
    parse_schedule,
    parse_steps,
    rewrite_body,
    settings_body,
)
from agent.mcp.sequencer.adapters.smartlead_webhooks import WebhooksMixin
from gtm_core.sequencer_vocab import error_tail

MAX_DNC_PER_REQUEST = 500  # OPEN: the docs state no cap; this is the conservative one
_DNC_EMAIL = re.compile(r"[^@\s,\"']+@[^@\s,\"']+\.[^@\s,\"']+")
_DNC_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?)+")


def _account_ids(value: Any) -> list[int]:
    if not isinstance(value, list) or not value or len(value) > 100:
        refuse("`email_account_ids` must be a list of 1 to 100 mailbox ids")
    return list(dict.fromkeys(int(num_id(i, "email account id")) for i in value))


def _is_dnc_email(text: str) -> bool:
    return len(text) <= 254 and _DNC_EMAIL.fullmatch(text) is not None


def _dnc_entries(values: Any) -> list[str]:
    """Block-list values, trimmed and casefolded; an email or a bare domain, nothing else."""
    if not isinstance(values, list) or not values or len(values) > MAX_DNC_PER_REQUEST:
        refuse(f"give 1 to {MAX_DNC_PER_REQUEST} addresses or domains per request")
    out: list[str] = []
    for raw in values:
        text = raw.strip().casefold().removeprefix("@") if isinstance(raw, str) else ""
        if not (_is_dnc_email(text) or (len(text) <= 254 and _DNC_DOMAIN.fullmatch(text))):
            refuse("a block-list value is not an email address or a domain")
        out.append(text)
    return list(dict.fromkeys(out))


def _reject_reported_failure(data: Any) -> None:
    """A 200 whose body says it failed is not a success. ``unknown``, not ``failed``: the write may have
    partly applied, and a human settles that before any repeat."""
    if isinstance(data, dict) and (
        data.get("success") is False or data.get("ok") is False or data.get("error")
    ):
        refuse("request failed: the vendor reported a failure in a 200 response")


def _enroll_result(data: Any, sent: int) -> str:
    """The shared enrol aggregate from Smartlead's reply. A reply that does not say how many leads were
    uploaded is ``unknown`` (the request may have gone through), never ``dispatched``."""
    # The docs name the count `upload_count`; another page of them shows `added_count`. Either is read;
    # the live contract (L10) settles which one the API sends.
    uploaded = None
    if isinstance(data, dict):
        uploaded = next((data[k] for k in ("upload_count", "added_count") if k in data), None)
    if isinstance(uploaded, bool) or not isinstance(uploaded, int) or not 0 <= uploaded <= sent:
        return err("request failed: the reply did not say how many leads were uploaded")
    return enrol_aggregate(uploaded, sent - uploaded, extra=data)


class SmartleadAdapter(WebhooksMixin, ReadsMixin, SequencerAdapter):
    PROVIDER = "smartlead"
    BASE_URL = "https://server.smartlead.ai/api/v1"
    #: How a row label is read as a lead field (``agent.enroll_suppression`` reads person labels so).
    lead_field = staticmethod(lead_field)
    ALLOWED_ROUTES = ALLOWED_ROUTES
    DENIED_ROUTES = DENIED_ROUTES
    MAX_ENROLL_ROWS = MAX_LEADS_PER_REQUEST
    MAX_DNC_ADD = MAX_DNC_PER_REQUEST
    _takes_dnc_address = staticmethod(_is_dnc_email)
    NON_SENDING_STATES = frozenset({"DRAFTED", "PAUSED"})
    #: Every safety flag, pinned off: a blocked, unsubscribed, community-bounced or already-in-another-
    #: campaign address is skipped by Smartlead. OPEN: field names confirmed on both add-leads pages.
    PINNED_ENROLL_FLAGS = MappingProxyType(
        {
            "ignore_global_block_list": False,
            "ignore_unsubscribe_list": False,
            "ignore_community_bounce_list": False,
            "ignore_duplicate_leads_in_other_campaign": False,
        }
    )
    #: The most conservative of the three limits the docs state (10 per 2 s; 60 per minute; some routes
    #: 10 per minute with a bare 429). The base limiter is per-minute, so the 2-second burst is not enforced.
    REQUESTS_PER_MINUTE = 60

    # -- auth: the key is a query parameter, never a header ----------------------------------------------
    def auth_headers(self, key: str) -> dict[str, str]:
        return {}

    def auth_params(self, key: str) -> dict[str, str]:
        return {"api_key": key}

    def secrets(self, key: str) -> list[str]:
        return [form for form in dict.fromkeys((key, quote(key, safe=""), quote_plus(key))) if form]

    def __repr__(self) -> str:  # pragma: no cover
        return f"<{type(self).__name__} provider={self.PROVIDER}>"

    # -- staging ----------------------------------------------------------------------------------------
    async def _require_staged(self, campaign_id: str) -> None:
        status = campaign_status(await self._req("GET", f"/campaigns/{campaign_id}"))
        if not self.is_non_sending(CampaignState(status=status)):
            refuse(
                f"campaign {campaign_id} is not DRAFTED or PAUSED (status {shown(status)}), so it "
                "was not changed - staging only edits a campaign that is not sending"
            )

    async def _attach(self, campaign_id: str, account_ids: list[int]) -> None:
        body = {"email_account_ids": account_ids}
        await self._req("POST", f"/campaigns/{campaign_id}/email-accounts", json_body=body)

    async def _apply_schedule(self, campaign_id: str, schedule: dict) -> None:
        # OPEN: wrapped `{"schedule": {...days 0-6}}` (reference) vs flat `days_of_the_week` 1-7 (guide).
        await self._req(
            "POST", f"/campaigns/{campaign_id}/schedule", json_body={"schedule": schedule}
        )

    async def _confirm_not_sending(self, campaign_id: str) -> Any:
        try:
            status = campaign_status(await self._req("GET", f"/campaigns/{campaign_id}"))
        except Refuse:
            return (
                None  # created, status unconfirmed: the dispatcher reads it again before enrolling
            )
        if not self.is_non_sending(CampaignState(status=status)):
            refuse(
                f"campaign {campaign_id} was created but its status is {shown(status)}, not "
                "DRAFTED or PAUSED - check it in Smartlead before going further"
            )
        return status

    @tool
    async def create_sequence(
        self, title: str, email_account_ids: list[str] | None = None, schedule_id: str = ""
    ) -> str:
        name = title.strip() if isinstance(title, str) else ""
        if not name or len(name) > 255:
            refuse("title is required (1-255 chars)")
        schedule = (
            decode_schedule(schedule_id) if schedule_id else None
        )  # checked before anything is made
        accounts = _account_ids(email_account_ids) if email_account_ids else []
        made = campaign_obj(await self._req("POST", "/campaigns/create", json_body={"name": name}))
        cid = num_id(made.get("id"), "the new campaign's id")
        try:
            if accounts:
                await self._attach(cid, accounts)
            if schedule:
                await self._apply_schedule(cid, schedule)
        except Refuse as stop:
            refuse(
                f"campaign {cid} was created (not sending) but a follow-up step failed: "
                f"{error_tail(stop.message)}"
            )
        status = await self._confirm_not_sending(cid)
        return ok({"sequenceId": cid, "title": name, "status": status})

    @tool
    async def add_sequence_step(
        self,
        sequence_id: str,
        step_type: str,
        absolute_days: int,
        variants: list[dict],
        priority: str = "",
        assignee_id: str = "",
    ) -> str:
        cid = num_id(sequence_id, "sequence_id")
        if not isinstance(step_type, str) or step_type.strip() != "Email":
            refuse(f"only Email steps are supported on Smartlead (got {shown(step_type)})")
        subject, body = email_variant(variants)
        check_days(absolute_days)
        await self._require_staged(cid)
        current = parse_steps(await self._req("GET", f"/campaigns/{cid}/sequences"))
        write = rewrite_body(current, subject, body, absolute_days)
        await self._req("POST", f"/campaigns/{cid}/sequences", json_body=write)
        held = parse_steps(await self._req("GET", f"/campaigns/{cid}/sequences"))
        if len(held) != len(write["sequences"]):
            refuse(
                f"the step was sent but Smartlead now holds {len(held)} steps, expected "
                f"{len(write['sequences'])} - check the campaign in Smartlead before adding more"
            )
        return ok({"sequenceId": cid, "stepId": str(held[-1]["id"]), "seqNumber": held[-1]["seq"]})

    @tool
    async def add_step_variant(
        self,
        sequence_id: str,
        step_id: str,
        step_type: str,
        payload: dict,
        attachment_ids: list[str] | None = None,
        task_note: str = "",
        absolute_days: int | None = None,
        assignee_id: str = "",
        priority: str = "",
    ) -> str:
        # OPEN: the A/B write body is documented three ways; not staged until the live test picks one.
        refuse("A/B step variants are not staged on Smartlead yet - use one variant per step")

    @tool
    async def create_schedule(
        self, name: str, timezone: str, time_slots: list[dict], is_default: bool = False
    ) -> str:
        if not isinstance(name, str) or not name.strip():
            refuse("name is required")
        schedule = parse_schedule(timezone, time_slots)
        return ok(
            {
                "id": encode_schedule(schedule),
                "name": name.strip()[:255],
                "timezone": schedule["timezone"],
                "virtual": True,
            },
            "Smartlead keeps a schedule per campaign: pass this id to create_sequence or "
            "update_sequence_settings to apply it",
        )

    @tool
    async def update_sequence_settings(
        self, sequence_id: str, settings: list[dict], schedule_id: str = ""
    ) -> str:
        cid = num_id(sequence_id, "sequence_id")
        body = settings_body(settings) if settings else {}
        schedule = decode_schedule(schedule_id) if schedule_id.strip() else None
        if not body and schedule is None:
            refuse("provide a non-empty `settings` list and/or a schedule_id")
        await self._require_staged(cid)
        if body:
            await self._req("POST", f"/campaigns/{cid}/settings", json_body=body)
        if schedule is not None:
            await self._apply_schedule(cid, schedule)
        return ok(
            {"sequenceId": cid, "updated": [*sorted(body), *(["schedule"] if schedule else [])]}
        )

    @tool
    async def add_email_accounts_to_sequence(
        self, sequence_id: str, email_account_ids: list[str]
    ) -> str:
        cid = num_id(sequence_id, "sequence_id")
        accounts = _account_ids(email_account_ids)
        await self._require_staged(cid)
        await self._attach(cid, accounts)
        return ok({"sequenceId": cid, "emailAccountIds": [str(a) for a in accounts]})

    # -- the two gated writes (Python only; NOT tools) ------------------------------------------------------
    @tool
    async def enroll(self, campaign_id: str, rows: list[dict]) -> str:
        """The ONE enrol request: <= 1000 leads, every pinned flag in the body, ``gated=True`` (never retried).
        A larger list is refused whole; the dispatcher splits it, one intent per chunk."""
        cid = num_id(campaign_id, "campaign id")
        if not isinstance(rows, list) or not rows:
            refuse("`rows` must be a non-empty list of prospects")
        if len(rows) > MAX_LEADS_PER_REQUEST:
            refuse(f"at most {MAX_LEADS_PER_REQUEST} leads per request - split the list")
        body = {
            "lead_list": [lead_from_row(r) for r in rows],
            "settings": {**self.PINNED_ENROLL_FLAGS, "return_lead_ids": True},
        }
        data = await self._req("POST", f"/campaigns/{cid}/leads", json_body=body, gated=True)
        _reject_reported_failure(data)
        return _enroll_result(data, len(rows))

    @tool
    async def dnc_add(self, values: list[str]) -> str:
        """The ONE block-list add request (``gated=True``). OPEN: the body is ``{"domain_block_list": [...]}``
        on the reference page and ``{"email": ...}`` / ``{"domain": ...}`` (one value) in the help centre."""
        body = {"domain_block_list": _dnc_entries(values)}
        data = await self._req_block(
            "POST", "/leads/add-domain-block-list", json_body=body, gated=True
        )
        _reject_reported_failure(data)
        return json.dumps(data, ensure_ascii=False)
