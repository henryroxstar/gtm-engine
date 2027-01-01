"""lemlist staging tools: build a campaign that cannot send.

A mixin for :class:`~agent.mcp.sequencer.adapters.lemlist.LemlistAdapter`. Three rules hold everywhere here:

* **Email steps only.** LinkedIn, call, SMS and WhatsApp step types are refused before any request.
* **Every email body carries the signature tag and the unsubscribe placeholder.** lemlist adds neither the
  mailbox signature (the postal address) nor an unsubscribe link by itself.
* **Nothing here can launch.** The campaign is created with ``autoReview`` pinned to ``false`` (so added
  leads wait in lemlist's review queue), then read back; if the live read does not show a non-sending state
  with ``autoReview`` the boolean ``False``, the tool returns an error and the rest of the build stops.
  ``update_sequence_settings`` accepts a short list of named flags and nothing else, so it cannot set
  ``autoReview`` or the AI interest scoring.

``sequence_id`` in every tool is the lemlist CAMPAIGN id; the main sequence id lemlist needs is looked up.
"""

from __future__ import annotations

from typing import Any

from agent.mcp.sequencer.adapter import err
from agent.mcp.sequencer.adapters.lemlist_common import (
    SETTABLE_CAMPAIGN_FLAGS,
    campaign_settings,
    envelope,
    valid_id,
    with_footers,
)

_BODY_KEYS = ("content", "body", "message")


def email_variant(variant: Any) -> tuple[str, str] | str:
    """``(subject, body)`` from ``{payload:{subject, content}}`` or the flat form, or an error."""
    if not isinstance(variant, dict):
        return err("each variant must be an object")
    raw_inner = variant.get("payload")
    inner = raw_inner if isinstance(raw_inner, dict) else variant
    subject = inner.get("subject")
    body = next((inner[k] for k in _BODY_KEYS if isinstance(inner.get(k), str)), None)
    if not isinstance(subject, str) or not subject.strip() or not body or not body.strip():
        return err("an email variant needs a subject and a body (`content`)")
    return subject, body


def _step_inputs(
    sequence_id: Any, step_type: Any, absolute_days: Any, variants: Any
) -> tuple[str, list[tuple[str, str]]] | str:
    """Validated ``(campaign_id, [(subject, body)])`` for ``add_sequence_step``, or an error."""
    cid = valid_id(sequence_id)
    if cid is None:
        return err("sequence_id is required (a lemlist campaign id)")
    if not _is_email_step(step_type):
        return err("lemlist is email-only here: LinkedIn, call, SMS and WhatsApp steps are refused")
    if isinstance(absolute_days, bool) or not isinstance(absolute_days, int) or absolute_days < 1:
        return err("absolute_days must be a whole number from 1")
    if not isinstance(variants, list) or not 1 <= len(variants) <= 2:
        return err("variants must hold one email variant, or two for an A/B test")
    parsed = [email_variant(v) for v in variants]
    bad = next((p for p in parsed if isinstance(p, str)), None)
    return bad if bad is not None else (cid, parsed)  # type: ignore[return-value]


def _is_email_step(step_type: Any) -> bool:
    return isinstance(step_type, str) and step_type.strip().casefold() == "email"


class LemlistStaging:
    request: Any
    campaign_state: Any
    is_non_sending: Any

    async def _require_staged(self, campaign_id: str) -> str | None:
        """``None`` when the campaign is draft or paused with auto-review off; otherwise the refusal. Every
        staging write checks this first, so the brain cannot add a step, a mailbox or a setting to a campaign
        that is already sending (it would reach leads already in it, ungated)."""
        state = await self.campaign_state(campaign_id)
        if isinstance(state, str):
            return state
        if not self.is_non_sending(state):
            return err(
                "refusing to edit: the campaign is not draft or paused with auto-review off. "
                "Nothing was changed."
            )
        return None

    async def _main_sequence_id(self, campaign_id: str) -> tuple[str | None, str | None]:
        """``(sequence_id, None)`` or ``(None, error)``."""
        settings, failure = await campaign_settings(self.request, campaign_id)
        if settings is None:
            return None, failure
        general = settings.get("general")
        seq = valid_id(general.get("sequenceId")) if isinstance(general, dict) else None
        return (
            (seq, None)
            if seq is not None
            else (None, err("the campaign has no readable sequenceId"))
        )

    async def create_sequence(
        self, title: str, email_account_ids: list[str] | None = None, schedule_id: str = ""
    ) -> str:
        """Create a campaign with ``autoReview=false`` and prove it cannot send before returning."""
        if not isinstance(title, str) or not title.strip():
            return err("title is required")
        data, failure = await self.request(
            "POST", "/campaigns", json_body={"name": title.strip(), "autoReview": False}
        )
        if failure is not None:
            return failure
        cid = valid_id(data.get("_id")) if isinstance(data, dict) else None
        if cid is None:
            return err(
                "lemlist did not return the new campaign's id; check lemlist for a stray campaign"
            )
        state = await self.campaign_state(cid)
        if isinstance(state, str) or not self.is_non_sending(state):
            # A draft/paused campaign needs no pause. Anything else, an unreadable one included, gets one
            # safe attempt, then a re-read.
            _, failure = await self.request("POST", f"/campaigns/{cid}/pause")
            if failure is None:
                state = await self.campaign_state(cid)
            elif not isinstance(state, str):
                state = failure
        if isinstance(state, str):
            return err(
                f"campaign {cid} was created but could not be read back ({state}); not used. "
                "Delete it in lemlist"
            )
        if not self.is_non_sending(state):
            return err(
                f"campaign {cid} was created but lemlist does not show it as draft or paused with "
                "auto-review off, so it was not used. Check it in lemlist and delete it there"
            )
        if schedule_id and schedule_id.strip():
            attached = await self._attach_schedule(cid, schedule_id.strip())
            if attached is not None:
                return attached
        if email_account_ids:
            attached = await self.add_email_accounts_to_sequence(cid, email_account_ids)
            if attached.startswith("[sequencer-error]"):
                return attached
        return envelope(
            {
                "sequenceId": cid,
                "campaignId": cid,
                "title": title.strip(),
                "status": state.status,
                "autoReview": False,
            }
        )

    async def _attach_schedule(self, campaign_id: str, schedule_id: str) -> str | None:
        sid = valid_id(schedule_id)
        if sid is None:
            return err("schedule_id is not a lemlist schedule id")
        _, failure = await self.request("POST", f"/campaigns/{campaign_id}/schedules/{sid}")
        return failure

    async def add_sequence_step(
        self,
        sequence_id: str,
        step_type: str,
        absolute_days: int,
        variants: list[dict],
        priority: str = "",
        assignee_id: str = "",
    ) -> str:
        """Add an email step. ``absolute_days`` is the day number in the sequence (1 = first day); lemlist
        stores the gap since the previous step, so the gap is computed from the steps already there. A second
        variant becomes variant B of an A/B test; more than two is refused."""
        checked = _step_inputs(sequence_id, step_type, absolute_days, variants)
        if isinstance(checked, str):
            return checked
        cid, parsed = checked
        if (refusal := await self._require_staged(cid)) is not None:
            return refusal
        seq, failure = await self._main_sequence_id(cid)
        if seq is None:
            return failure or err("no sequence")
        delay = await self._gap_days(cid, seq, absolute_days)
        if isinstance(delay, str):
            return delay
        (subject, body), *rest = parsed  # type: ignore[misc]
        data, failure = await self.request(
            "POST",
            f"/sequences/{seq}/steps",
            json_body={
                "type": "email",
                "delay": delay,
                "subject": subject,
                "message": with_footers(body),
            },
        )
        if failure is not None:
            return failure
        step_id = valid_id(data.get("_id")) if isinstance(data, dict) else None
        if rest:
            if step_id is None:
                return err("the step was created but its id was not returned; variant B not added")
            made = await self.add_step_variant(
                cid, step_id, "email", {"subject": rest[0][0], "content": rest[0][1]}
            )
            if made.startswith("[sequencer-error]"):
                return made
        return envelope(
            {"stepId": step_id, "sequenceId": cid, "delay": delay, "variants": len(parsed)}
        )

    async def _gap_days(self, campaign_id: str, seq: str, absolute_days: int) -> int | str:
        """Days since the previous step so that this one lands on ``absolute_days``."""
        data, failure = await self.request("GET", f"/campaigns/{campaign_id}/sequences")
        if failure is not None:
            return failure
        body = data.get(seq) if isinstance(data, dict) else None
        steps = body.get("steps") if isinstance(body, dict) else None
        if not isinstance(steps, list):
            return err("could not read the existing steps to place the new one")
        total = 0
        for step in steps:
            delay = step.get("delay") if isinstance(step, dict) else None
            if isinstance(delay, bool) or not isinstance(delay, int):
                return err("an existing step has no readable delay")
            total += delay
        gap = absolute_days - 1 - total
        return (
            gap
            if gap >= (1 if steps else 0)
            else err(
                f"day {absolute_days} is on or before the last step (day {total + 1}); steps are appended"
            )
        )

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
        """Create variant B of a step (lemlist allows one) and fill it. Needs lemlist's Email Pro plan."""
        cid, sid = valid_id(sequence_id), valid_id(step_id)
        if cid is None or sid is None:
            return err("sequence_id and step_id are required")
        if not _is_email_step(step_type):
            return err("lemlist is email-only here: only an email variant can be added")
        if attachment_ids or task_note or absolute_days is not None:
            return err("attachments, task notes and day overrides are not supported on lemlist")
        parsed = email_variant(payload)
        if isinstance(parsed, str):
            return parsed
        refusal = await self._require_staged(cid)
        seq, failure = (None, refusal) if refusal else await self._main_sequence_id(cid)
        if seq is None:
            return failure or err("no sequence")
        _, failure = await self.request("POST", f"/sequences/{seq}/steps/{sid}/ab-test")
        if failure is not None:
            return failure
        data, failure = await self.request(
            "PATCH",
            f"/sequences/{seq}/steps/{sid}/ab-test",
            json_body={"subject": parsed[0], "message": with_footers(parsed[1])},
        )
        if failure is not None:
            return err(f"variant B was created but not filled ({failure}); the copy will not match")
        return envelope(data)

    async def create_schedule(
        self, name: str, timezone: str, time_slots: list[dict], is_default: bool = False
    ) -> str:
        """lemlist schedules are one daily window on chosen weekdays, so ``time_slots`` must describe
        exactly that: every active day has one slot and the slot is the same on every active day."""
        if not isinstance(name, str) or not name.strip():
            return err("name is required")
        if not isinstance(timezone, str) or not timezone.strip():
            return err("timezone is required (IANA identifier)")
        window = _single_window(time_slots)
        if isinstance(window, str):
            return window
        start, end, weekdays = window
        data, failure = await self.request(
            "POST",
            "/schedules",
            json_body={
                "name": name.strip(),
                "timezone": timezone.strip(),
                "start": start,
                "end": end,
                "weekdays": weekdays,
            },
        )
        if failure is not None:
            return failure
        sched = valid_id(data.get("_id")) if isinstance(data, dict) else None
        if sched is None:
            return err("lemlist did not return the schedule's id")
        return envelope({"id": sched, "name": name.strip(), "timezone": timezone.strip()})

    async def add_email_accounts_to_sequence(
        self, sequence_id: str, email_account_ids: list[str]
    ) -> str:
        """Attach mailboxes (ids as ``list_email_accounts`` returns them) to the campaign's sender pool.
        Needs lemlist's Email Pro plan."""
        cid = valid_id(sequence_id)
        if cid is None:
            return err("sequence_id is required (a lemlist campaign id)")
        if not isinstance(email_account_ids, list) or not email_account_ids:
            return err("email_account_ids must be a non-empty list")
        by_user: dict[str, list[dict]] = {}
        for raw in email_account_ids:
            user, _, mailbox = raw.partition("|") if isinstance(raw, str) else ("", "", "")
            if valid_id(user) is None or not mailbox:
                return err(
                    "an email account id must be the `<userId>|<mailboxId>` list_email_accounts gives"
                )
            by_user.setdefault(user, []).append({"type": "email", "id": mailbox})
        senders = [{"userId": u, "channels": ch} for u, ch in by_user.items()]
        if (refusal := await self._require_staged(cid)) is not None:
            return refusal
        data, failure = await self.request(
            "POST", f"/campaigns/{cid}/senders", json_body={"senders": senders}
        )
        return failure if failure is not None else envelope(data)

    async def update_sequence_settings(
        self, sequence_id: str, settings: list[dict], schedule_id: str = ""
    ) -> str:
        """Set named flags (``[{"key": "stopOnEmailReplied", "value": true}]``) and/or attach a schedule.
        Only the keys in ``SETTABLE_CAMPAIGN_FLAGS`` are accepted, and only as booleans."""
        cid = valid_id(sequence_id)
        if cid is None:
            return err("sequence_id is required (a lemlist campaign id)")
        has_schedule = isinstance(schedule_id, str) and bool(schedule_id.strip())
        if not (isinstance(settings, list) and settings) and not has_schedule:
            return err("provide a non-empty `settings` list and/or a schedule_id")
        body: dict[str, bool] = {}
        for item in settings if isinstance(settings, list) else []:
            key = item.get("key") if isinstance(item, dict) else None
            if key not in SETTABLE_CAMPAIGN_FLAGS:
                return err(f"setting {key!r} is not one lemlist staging may change")
            if not isinstance(item.get("value"), bool):
                return err(f"setting {key} must be true or false")
            body[key] = item["value"]
        if (refusal := await self._require_staged(cid)) is not None:
            return refusal
        result: Any = {}
        if body:
            result, failure = await self.request("PATCH", f"/campaigns/{cid}", json_body=body)
            if failure is not None:
                return failure
        if has_schedule:
            failure = await self._attach_schedule(cid, schedule_id.strip())
            if failure is not None:
                return failure
        return envelope(result)


def _single_window(time_slots: Any) -> tuple[str, str, list[int]] | str:
    if not isinstance(time_slots, list) or len(time_slots) != 7:
        return err("time_slots must be exactly 7 entries (one per day-of-week)")
    windows: set[tuple[str, str]] = set()
    days: list[int] = []
    for entry in time_slots:
        day = entry.get("day") if isinstance(entry, dict) else None
        slots = entry.get("slots") if isinstance(entry, dict) else None
        if isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6:
            return err("each time_slots entry needs a day from 0 (Sunday) to 6")
        if not isinstance(slots, list):
            return err("each time_slots entry needs a `slots` list")
        if not slots:
            continue
        if len(slots) != 1:
            return err("lemlist schedules allow one window per day")
        try:
            s, e = slots[0]["start"], slots[0]["end"]
            windows.add(
                (f"{s['hour']:02d}:{s['minute']:02d}", f"{e['hour']:02d}:{e['minute']:02d}")
            )
        except (KeyError, TypeError, ValueError):
            return err("a slot needs start and end as {hour, minute}")
        days.append(7 if day == 0 else day)
    if not days:
        return err("time_slots has no active day")
    if len(windows) != 1:
        return err("lemlist needs the same window on every active day")
    start, end = windows.pop()
    return start, end, sorted(days)
