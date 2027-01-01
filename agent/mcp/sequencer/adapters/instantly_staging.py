"""The staging half of the Instantly adapter: build a campaign in a NON-SENDING state, never start it.

Instantly keeps a campaign's steps INSIDE the campaign, so ``add_sequence_step`` / ``add_step_variant`` read
the campaign, extend its ``sequences[0].steps`` and PATCH it back. ``status`` is read-only on the vendor side
(the PATCH schema has no such field), and every edit below first requires the campaign to be Draft or Paused:
it refuses to rewrite copy on a campaign that could be sending.

A step is addressed by its 1-based position as a string ("1", "2" ...): Instantly steps have no ids.

Validation lives in small functions that return the checked value or a plain-words reason (a ``str``), so
each tool method has one place where it turns a reason into an error string.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent.mcp.sequencer.adapter import CampaignState, err
from agent.mcp.sequencer.adapters.instantly_common import (
    clean_steps,
    is_email,
    is_int,
    is_uuid,
    ok,
    patch_campaign,
    raw_steps,
    read_campaign,
    with_signature,
)
from agent.mcp.sequencer.adapters.instantly_schedule import (
    build_schedule,
    decode_schedule_id,
    encode_schedule_id,
)

#: A conservative daily cap for a freshly staged campaign. A person raises it in Instantly before they start it.
DEFAULT_DAILY_LIMIT = 30
MAX_VARIANTS = 26
MAX_DELAY_DAYS = 366

#: The settings ``update_sequence_settings`` may write, with their exact types. Anything else is refused, so
#: this call can never reach a field outside this list (and ``status`` is not in the vendor's PATCH schema).
_BOOL_SETTINGS = (
    "stop_on_reply",
    "stop_on_auto_reply",
    "insert_unsubscribe_header",
    "open_tracking",
    "link_tracking",
    "text_only",
    "first_email_text_only",
    "stop_for_company",
)
_INT_SETTINGS = ("daily_limit", "email_gap", "random_wait_max")
_READ_SETTINGS = (*_BOOL_SETTINGS, *_INT_SETTINGS)
_EMAIL_ONLY = "Instantly campaigns hold email steps only; this step type is not supported"


def parse_variant(raw: Any) -> dict | str:
    """``{subject, body}`` from a Saleshandy-shaped email variant (``{payload: {subject, content}}`` or flat).
    The body gains the signature tag: Instantly sends no mailbox signature, so no postal address, without it."""
    inner = raw.get("payload") if isinstance(raw, dict) else None
    payload = inner if isinstance(inner, dict) else raw
    if not isinstance(payload, dict):
        return "a variant must be an object with a subject and content"
    subject, content = payload.get("subject"), payload.get("content")
    if not isinstance(subject, str) or not subject.strip():
        return "a variant needs a non-empty subject"
    if not isinstance(content, str) or not content.strip():
        return "a variant needs non-empty content (the HTML body goes in `content`)"
    if str(payload.get("preheader") or "").strip():
        return (
            "Instantly has no preheader field, so a variant with one cannot be staged as approved"
        )
    return {"subject": subject, "body": with_signature(content)}


def _is_email_step(step_type: Any) -> bool:
    return isinstance(step_type, str) and step_type.strip().casefold() == "email"


def _new_campaign_body(title: Any, mailboxes: Any, schedule_id: Any) -> dict | str:
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 255:
        return "title is required (1-255 characters)"
    if not schedule_id:
        return "Instantly needs a schedule: call create_schedule first and pass its id"
    schedule = decode_schedule_id(schedule_id)
    if isinstance(schedule, str):
        return schedule
    chosen = mailboxes or []
    if not isinstance(chosen, list) or not all(is_email(m) for m in chosen):
        return "email_account_ids must be a list of mailbox email addresses"
    body: dict[str, Any] = {
        "name": title.strip(),
        "campaign_schedule": schedule,
        "daily_limit": DEFAULT_DAILY_LIMIT,
        "stop_on_reply": True,
        "stop_on_auto_reply": False,  # an out-of-office reply must not end the prospect
        "insert_unsubscribe_header": True,
        "open_tracking": False,
        "link_tracking": False,
    }
    if chosen:
        body["email_list"] = list(dict.fromkeys(chosen))
    return body


def _step_inputs(step_type: Any, absolute_days: Any, variants: Any) -> list[dict] | str:
    if not _is_email_step(step_type):
        return _EMAIL_ONLY
    if not is_int(absolute_days) or not 1 <= absolute_days <= 999:
        return "absolute_days must be a whole number from 1 to 999"
    if not isinstance(variants, list) or not 1 <= len(variants) <= MAX_VARIANTS:
        return f"variants must be a list of 1 to {MAX_VARIANTS} email variants"
    parsed = [parse_variant(v) for v in variants]
    reason = next((p for p in parsed if isinstance(p, str)), None)
    if reason is not None:
        return reason
    return [p for p in parsed if not isinstance(p, str)]


def _variant_inputs(
    step_type: Any, step_id: Any, payload: Any, extras: tuple
) -> tuple[dict, int] | str:
    attachments, absolute_days = extras
    if not _is_email_step(step_type):
        return _EMAIL_ONLY
    if attachments:
        return "Instantly variants cannot carry attachments through this adapter"
    if absolute_days is not None:
        return "a variant has no day of its own in Instantly; the day belongs to the step"
    variant = parse_variant(payload)
    if isinstance(variant, str):
        return variant
    if not isinstance(step_id, str) or not step_id.isascii() or not step_id.isdigit():
        return "step_id is the step's position, e.g. '1' (from add_sequence_step)"
    return variant, int(step_id)


def _settings_body(settings: Any, schedule_id: Any) -> dict | str:
    if not isinstance(settings, list) or (not settings and not schedule_id):
        return "provide a non-empty `settings` list and/or a schedule_id"
    body: dict[str, Any] = {}
    for entry in settings:
        entry = entry if isinstance(entry, dict) else {}
        name = next((entry[k] for k in ("name", "key", "code") if k in entry), None)
        value = entry.get("value")
        if name in _BOOL_SETTINGS and type(value) is bool:
            body[name] = value
        elif (
            name in _INT_SETTINGS and is_int(value) and value >= (1 if name == "daily_limit" else 0)
        ):
            body[name] = value
        else:
            return (
                "each setting is {name, value} with name one of "
                + ", ".join(_READ_SETTINGS)
                + " and a true/false or whole-number value to match"
            )
    if schedule_id:
        schedule = decode_schedule_id(schedule_id)
        if isinstance(schedule, str):
            return schedule
        body["campaign_schedule"] = schedule
    return body


def _delay_from_days(steps: list[dict], absolute_days: int) -> int | str:
    """The wait after the current last step so the new step lands on ``absolute_days``, or a reason it can't."""
    day = 1  # the first email goes on day 1
    for step in steps[:-1]:
        delay = step["delay"]
        if step["delay_unit"] != "days" or delay != int(delay):
            return "the campaign's earlier waits are not whole days; add this step in Instantly"
        day += int(delay)
    gap = absolute_days - day
    if not 1 <= gap <= MAX_DELAY_DAYS:
        return f"absolute_days must be {day + 1} or later, within {MAX_DELAY_DAYS} days of the previous step"
    return gap


def _steps_of(camp: dict) -> list[dict] | str:
    found = raw_steps(camp)
    return clean_steps(found) if isinstance(found, list) else found


def _append_step(steps: list[dict], absolute_days: int, variants: list[dict]) -> list[dict] | str:
    """``steps`` plus a new last step landing on ``absolute_days``, or a plain-words reason it can't."""
    if not steps:
        if absolute_days != 1:
            return "the first step must be day 1: Instantly sends it when a lead starts"
    else:
        gap = _delay_from_days(steps, absolute_days)
        if isinstance(gap, str):
            return gap
        steps[-1]["delay"] = gap
    return [*steps, {"type": "email", "delay": 0, "delay_unit": "days", "variants": variants}]


class StagingMixin:
    """Mixed into :class:`InstantlyAdapter`; every method returns a JSON string or an error string."""

    if TYPE_CHECKING:
        # Host surface: every concrete adapter mixes this into a SequencerAdapter subclass.
        async def request(
            self,
            method: str,
            path: str,
            *,
            params: dict[str, Any] | None = None,
            json_body: Any = None,
            gated: bool = False,
        ) -> tuple[Any, str | None]: ...
        def is_non_sending(self, state: CampaignState) -> bool: ...

    async def _editable(self, campaign_id: Any) -> dict | str:
        """The campaign, only if it is in a non-sending state."""
        camp = await read_campaign(self, campaign_id)
        if isinstance(camp, str):
            return camp
        if not self.is_non_sending(CampaignState(status=camp.get("status"))):
            return err(
                f"refusing to edit: the campaign's status is {camp.get('status')!r}, "
                "not Draft or Paused. Nothing was changed."
            )
        return camp

    async def _edit_steps(self, campaign_id: Any, change: Any) -> tuple[Any, str | None]:
        """Read the editable campaign's steps, apply ``change(steps) -> (steps, result) | str``, PATCH them."""
        camp = await self._editable(campaign_id)
        if isinstance(camp, str):
            return None, camp
        steps = _steps_of(camp)
        if isinstance(steps, str):
            return None, steps
        changed = change(steps)
        if isinstance(changed, str):
            return None, err(changed)
        new_steps, result = changed
        done = await patch_campaign(self, campaign_id, {"sequences": [{"steps": new_steps}]})
        return (result, None) if isinstance(done, dict) else (None, done)

    # -- schedule ----------------------------------------------------------------------------------------
    async def create_schedule(
        self,
        name: str,
        timezone: str,
        time_slots: list[dict],
        is_default: bool = False,
    ) -> str:
        built = build_schedule(name, timezone, time_slots)
        if isinstance(built, str):
            return err(built)
        return ok(
            {
                "id": encode_schedule_id(built),
                "name": name.strip(),
                "timezone": timezone.strip(),
                "storedInCampaign": True,
            },
            "Schedule checked. Instantly stores it inside the campaign: pass this id to create_sequence",
        )

    # -- campaign ----------------------------------------------------------------------------------------
    async def create_sequence(
        self,
        title: str,
        email_account_ids: list[str] | None = None,
        schedule_id: str = "",
    ) -> str:
        body = _new_campaign_body(title, email_account_ids, schedule_id)
        if isinstance(body, str):
            return err(body)
        created, failure = await self.request("POST", "/campaigns", json_body=body)
        if failure is not None:
            return failure
        campaign_id = created.get("id") if isinstance(created, dict) else None
        if not is_uuid(campaign_id):
            return err("unexpected response shape: the new campaign has no readable id")
        # The vendor does not document the status a new campaign gets, so read it back, freshly.
        live = await read_campaign(self, campaign_id)
        if isinstance(live, str):
            return err(
                f"campaign {campaign_id} was created but its status could not be read back; check it"
            )
        if not self.is_non_sending(CampaignState(status=live.get("status"))):
            return err(
                f"campaign {campaign_id} was created but its status is {live.get('status')!r}, "
                "not Draft or Paused. Do not continue; check it in Instantly."
            )
        return ok(
            {"sequenceId": campaign_id, "title": body["name"], "status": live.get("status")},
            "Campaign created in a non-sending state",
        )

    async def add_sequence_step(
        self,
        sequence_id: str,
        step_type: str,
        absolute_days: int,
        variants: list[dict],
        priority: str = "",
        assignee_id: str = "",
    ) -> str:
        parsed = _step_inputs(step_type, absolute_days, variants)
        if isinstance(parsed, str):
            return err(parsed)

        def change(steps: list[dict]) -> tuple[list[dict], dict] | str:
            added = _append_step(steps, absolute_days, parsed)
            if isinstance(added, str):
                return added
            return added, {
                "sequenceId": sequence_id,
                "stepId": str(len(added)),
                "variants": len(parsed),
            }

        result, failure = await self._edit_steps(sequence_id, change)
        return failure if failure is not None else ok(result, "Step added")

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
        checked = _variant_inputs(step_type, step_id, payload, (attachment_ids, absolute_days))
        if isinstance(checked, str):
            return err(checked)
        variant, position = checked

        def change(steps: list[dict]) -> tuple[list[dict], dict] | str:
            if not 1 <= position <= len(steps):
                return f"the campaign has no step {step_id}"
            if len(steps[position - 1]["variants"]) >= MAX_VARIANTS:
                return f"a step holds at most {MAX_VARIANTS} variants"
            steps[position - 1]["variants"].append(variant)
            count = len(steps[position - 1]["variants"])
            return steps, {"sequenceId": sequence_id, "stepId": step_id, "variantCount": count}

        result, failure = await self._edit_steps(sequence_id, change)
        return failure if failure is not None else ok(result, "Variant added")

    async def add_email_accounts_to_sequence(
        self, sequence_id: str, email_account_ids: list[str]
    ) -> str:
        if not isinstance(email_account_ids, list) or not email_account_ids:
            return err("email_account_ids must be a non-empty list of mailbox email addresses")
        if not all(is_email(m) for m in email_account_ids):
            return err("email_account_ids must be a non-empty list of mailbox email addresses")
        camp = await self._editable(sequence_id)
        if isinstance(camp, str):
            return camp
        existing = camp.get("email_list") or []
        if not isinstance(existing, list) or not all(isinstance(m, str) for m in existing):
            return err("unexpected response shape: the campaign's mailbox list could not be read")
        merged = {m.casefold(): m for m in existing}
        for mailbox in email_account_ids:
            merged.setdefault(mailbox.casefold(), mailbox)
        done = await patch_campaign(self, sequence_id, {"email_list": list(merged.values())})
        if isinstance(done, str):
            return done
        return ok({"sequenceId": sequence_id, "emailAccounts": len(merged)}, "Mailboxes attached")

    # -- settings ----------------------------------------------------------------------------------------
    async def get_sequence_settings(self, sequence_id: str, code: int | None = None) -> str:
        if code is not None:
            return err(
                "setting codes are Saleshandy's; read Instantly settings by leaving code empty"
            )
        camp = await read_campaign(self, sequence_id)
        if isinstance(camp, str):
            return camp
        shown = {name: camp.get(name) for name in _READ_SETTINGS}
        shown.update(
            status=camp.get("status"),
            campaign_schedule=camp.get("campaign_schedule"),
            email_list=camp.get("email_list"),
        )
        return ok(shown)

    async def update_sequence_settings(
        self,
        sequence_id: str,
        settings: list[dict],
        schedule_id: str = "",
    ) -> str:
        body = _settings_body(settings, schedule_id)
        if isinstance(body, str):
            return err(body)
        camp = await self._editable(sequence_id)
        if isinstance(camp, str):
            return camp
        done = await patch_campaign(self, sequence_id, body)
        if isinstance(done, str):
            return done
        return ok({"sequenceId": sequence_id, "updated": sorted(body)}, "Settings updated")
