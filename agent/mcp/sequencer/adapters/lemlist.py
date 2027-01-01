"""The lemlist adapter (API v2, HTTP Basic auth with an empty user and the key as the password).

What makes lemlist different from the other vendors, and what this module does about it:

* **No draft-only create.** A new campaign has no documented default state. ``create_sequence`` pins
  ``autoReview=false`` (so enrolled leads wait in lemlist's review queue instead of launching), reads the
  campaign back, and refuses to go on unless the live read shows a state in ``NON_SENDING_STATES`` AND
  ``autoReview`` is the boolean ``False``. ``is_non_sending`` demands the same pair, by exact type and value.
* **No automatic unsubscribe link or signature.** Every email body staged here carries the vendor's tag for
  each, and ``campaign_copy`` returns the bodies as they are live so the preflight and the enrolment check can
  see both are still there (R14).
* **One lead per request.** There is no batch enrol. ``enroll`` is a sequence of single gated requests under
  the caller's one claim, never retried; a lead whose request has an unknown outcome stops the loop.
* **409 is not success.** A lead that sits in another campaign comes back 409 and is reported as not enrolled.
* **Do-not-contact is ``/v2/unsubscribes/*`` only.** The legacy routes sunset on 2026-11-01.
* **Never launched from here.** The campaign start, lead review/start, resume, re-subscribe, interest marks,
  every send route and deletes are in ``DENIED_ROUTES``; there is no generic API passthrough method.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from agent.mcp.sequencer.adapter import CampaignState, SequencerAdapter, err
from agent.mcp.sequencer.adapters import lemlist_common as c
from agent.mcp.sequencer.adapters.lemlist_enroll import LemlistEnroll
from agent.mcp.sequencer.adapters.lemlist_reads import (
    MAX_READ_PAGES,
    LemlistReads,
    _mailboxes,
)
from agent.mcp.sequencer.adapters.lemlist_staging import LemlistStaging
from agent.mcp.sequencer.adapters.lemlist_staging import (
    email_variant as email_variant,  # noqa: PLC0414
)
from agent.mcp.sequencer.adapters.lemlist_webhooks import WebhooksMixin


class LemlistAdapter(LemlistEnroll, LemlistStaging, LemlistReads, WebhooksMixin, SequencerAdapter):
    PROVIDER = "lemlist"
    BASE_URL = c.BASE_URL
    ALLOWED_ROUTES = c.ALLOWED_ROUTES
    DENIED_ROUTES = c.DENIED_ROUTES
    NON_SENDING_STATES = c.NON_SENDING_STATES
    PINNED_ENROLL_FLAGS = c.PINNED_ENROLL_FLAGS
    REQUESTS_PER_MINUTE = c.REQUESTS_PER_MINUTE
    MAX_ENROLL_ROWS = 100
    MAX_DNC_ADD = 10_000
    _takes_dnc_address = staticmethod(c.is_email)
    SIGNATURE_TAG = c.SIGNATURE_TAG
    REQUIRED_TAGS = (
        ("the mailbox signature", c.SIGNATURE_TAG),
        ("the unsubscribe link", c.UNSUBSCRIBE_PLACEHOLDER),
    )

    # -- auth: Basic, empty user, key as password --------------------------------------------------------
    @staticmethod
    def _basic(key: str) -> str:
        return base64.b64encode(f":{key}".encode()).decode()

    def auth_headers(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Basic {self._basic(key)}"}

    def secrets(self, key: str) -> list[str]:
        """The raw key and its base64 form (the form that actually rides in the header)."""
        return [key, self._basic(key)]

    # -- the gated side ----------------------------------------------------------------------------------
    async def campaign_state(self, campaign_id: str) -> CampaignState | str:
        """The vendor's raw ``status`` and, from the settings route, ``autoReview`` (both untouched; absent if
        not returned). An ``autoReview`` on the plain campaign read is undocumented: it can only refuse."""
        cid = c.valid_id(campaign_id)
        if cid is None:
            return err("campaign_id is not a lemlist campaign id")
        data, failure = await self.request("GET", f"/campaigns/{cid}")
        if failure is not None:
            return failure
        if not isinstance(data, dict):
            return err("unexpected response shape from the campaign")
        settings, failure = await c.campaign_settings(self.request, cid)
        if settings is None:
            return failure or err("the campaign settings are not readable")
        extra = {k: data[k] for k in ("name",) if k in data}
        for group, key in (("automation", "autoReview"), ("general", "sequenceId")):
            block = settings.get(group)
            if isinstance(block, dict) and key in block:
                extra[key] = block[key]
        if data.get("autoReview", False) is not False:
            extra["autoReview"] = data["autoReview"]
        return CampaignState(status=data.get("status"), extra=extra)

    def is_non_sending(self, state: CampaignState) -> bool:
        """Draft or paused (exact lowercase string) AND ``autoReview`` is the boolean ``False``.

        ``0``, ``"false"``, ``None`` or a field the live read did not return all refuse: with auto-review on,
        an enrolled lead launches by itself, and a missing field is not proof it is off."""
        extra = state.extra if isinstance(state.extra, dict) else {}
        return super().is_non_sending(state) and extra.get("autoReview") is False

    def comparable_content(self, content: str) -> str:
        return c.strip_footers(content)

    async def campaign_copy(self, campaign_id: str) -> list[dict] | str:
        """``[{"step_id", "variants": [{"subject", "content"}]}]`` exactly as live, tags included.

        Any step that is not a plain email step, any extra sequence (a branch), or an A/B test that has
        already picked a winner is an error: the copy cannot be compared if it cannot be read in full."""
        cid = c.valid_id(campaign_id)
        if cid is None:
            return err("campaign_id is not a lemlist campaign id")
        seq, failure = await self._main_sequence_id(cid)
        if seq is None:
            return failure or err("no sequence")
        data, failure = await self.request("GET", f"/campaigns/{cid}/sequences")
        if failure is not None:
            return failure
        body = data.get(seq) if isinstance(data, dict) else None
        if not isinstance(body, dict) or len(data) != 1:
            return err(
                "the campaign must have exactly one linear sequence; branches are not supported"
            )
        steps = body.get("steps")
        if not isinstance(steps, list):
            return err("the sequence has no readable steps")
        if all(isinstance(s, dict) and isinstance(s.get("index"), int) for s in steps):
            steps = sorted(steps, key=lambda s: s["index"])
        out = []
        for step in steps:
            variants = await self._step_variants(seq, step)
            if isinstance(variants, str):
                return variants
            out.append({"step_id": step["_id"], "variants": variants})
        return out

    async def _step_variants(self, seq: str, step: Any) -> list[dict] | str:
        sid = c.valid_id(step.get("_id")) if isinstance(step, dict) else None
        if sid is None:
            return err("a step has no usable _id")
        if step.get("type") != "email":
            return err(f"step {sid} is not an email step; only email steps are supported")
        subject, message = step.get("subject", ""), step.get("message")
        if not isinstance(subject, str) or not isinstance(message, str):
            return err(f"step {sid} has no readable subject and message")
        variants = [{"subject": subject, "content": message}]
        ab = step.get("abTest")
        if ab is True:
            b, failure = await self.request("GET", f"/sequences/{seq}/steps/{sid}/ab-test")
            if failure is not None:
                return failure
            if not isinstance(b, dict) or not all(
                isinstance(b.get(k), str) for k in ("subject", "message")
            ):
                return err(f"step {sid} variant B is not readable")
            variants.append({"subject": b["subject"], "content": b["message"]})
        elif ab not in (None, False):
            return err(f"step {sid} has an A/B test with a selected winner; not supported")
        return variants

    async def _postal_addresses(self, copy: list[dict], boxes: list[dict]) -> dict | str:
        """The two postal-address keys, for the mailboxes in the sending pool. The signature belongs to the
        USER, so it is read once per user. It is an address only if every live email sends it."""
        pool = [b for b in boxes if b["inPool"] is True]
        gap = self.signature_gap(copy)
        found: dict[str, str | None] = {}
        for uid in [] if gap else dict.fromkeys(b["userId"] for b in pool):
            data, failure = await self.request("GET", f"/users/{uid}/signature")
            if failure is not None:
                return failure
            inner = data.get("data") if isinstance(data, dict) else None
            text = inner.get("signature") if isinstance(inner, dict) else None
            theirs = isinstance(inner, dict) and inner.get("userId") == uid
            found[uid] = text if theirs and isinstance(text, str) else None
        return {
            "mailbox_postal_address": {b["id"]: found.get(b["userId"]) or None for b in pool},
            "mailbox_postal_address_note": gap,
        }

    async def read_settings(self, campaign_id: str) -> dict | str:
        """The normalised dict (PRD 3.B). ``None`` means not readable, never a pass.

        ``ooo_behaviour`` is lemlist-specific: out-of-office replies reschedule the lead to the return date
        rather than pause it. Whether that satisfies the out-of-office duty is a policy decision (D1) this
        method records and does not make."""
        cid = c.valid_id(campaign_id)
        if cid is None:
            return err("campaign_id is not a lemlist campaign id")
        settings, failure = await c.campaign_settings(self.request, cid)
        if settings is None:
            return failure or err("the campaign settings are not readable")
        copy = await self.campaign_copy(cid)
        if isinstance(copy, str):
            return copy
        pool, failure = await self.request("GET", "/senders", params={"campaignId": cid})
        if failure is not None:
            return failure
        boxes = _mailboxes(pool)
        if isinstance(boxes, str):
            return boxes
        addresses = await self._postal_addresses(copy, boxes)
        if isinstance(addresses, str):
            return addresses
        bodies = [v["content"] for step in copy for v in step["variants"]]
        present = None if not bodies else all(c.UNSUBSCRIBE_PLACEHOLDER in b for b in bodies)
        return {
            "stop_on_reply": _stop_on_reply(settings),
            "unsubscribe_header": None,
            "unsubscribe_present": present,
            **addresses,
            "ooo_behaviour": "reschedules",
        }

    async def dnc_add(self, values: list[str]) -> str:
        """ONE bulk ``POST /v2/unsubscribes/variables`` (gated, never retried). ADD ONLY."""
        clean: list[str] = []
        for raw in values if isinstance(values, list) else []:
            value = raw.strip().casefold() if isinstance(raw, str) else ""
            if not (c.is_email(value) or c.is_domain_entry(value)):
                return err("every value must be an email address or an @domain")
            if value not in clean:
                clean.append(value)
        if not clean or len(clean) > self.MAX_DNC_ADD:
            return err(f"provide between 1 and {self.MAX_DNC_ADD} addresses or @domains")
        data, failure = await self.request(
            "POST", "/v2/unsubscribes/variables", json_body={"values": clean}, gated=True
        )
        return failure if failure is not None else json.dumps(data, ensure_ascii=False)

    async def dnc_values(self) -> set[str] | str:
        """Every unsubscribe entry, casefolded and trimmed. A list that cannot be proven complete is an error."""
        found: set[str] = set()
        for n in range(MAX_READ_PAGES):
            page = await self._unsubscribe_page(n * 100, 100)
            if isinstance(page, str):
                return page
            found.update(entry["value"] for entry in page)
            if len(page) < 100:
                return found
        return err("the unsubscribe list is too long to read completely")


def _stop_on_reply(settings: dict) -> bool | None:
    on_replied = settings.get("onReplied")
    progress = on_replied.get("campaignProgress") if isinstance(on_replied, dict) else None
    return {"stop": True, "continue": False}.get(progress) if isinstance(progress, str) else None
