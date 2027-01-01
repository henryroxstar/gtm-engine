"""Pure request-shaping and response-reading for the Smartlead staging side: campaign status, steps, the
virtual schedule id, the settings allowlist, and a lead row. No I/O and no key: everything here takes data
and returns data (or raises :class:`Refuse`), so it is tested without a transport.

Every vendor shape here is the CONSERVATIVE reading of docs that disagree with themselves; each place is
marked ``OPEN:`` and listed in the adapter's report for the live-contract script to settle.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Callable
from typing import Any

from agent.mcp.sequencer.adapters.smartlead_common import (
    count,
    list_of,
    refuse,
    shown,
)

MAX_COPY = 50_000
MAX_DELAY_DAYS = 365
MAX_LEADS_PER_REQUEST = 1000  # vendor docs read 2026-12-24 (was 400); a larger list is a 400 reply
MAX_CUSTOM_FIELDS = 200

# -- campaign status ---------------------------------------------------------------------------------------


def campaign_obj(data: Any) -> dict:
    """The campaign object whether the reply is flat or wrapped in ``data`` (the docs show both)."""
    inner = data.get("data") if isinstance(data, dict) else None
    obj = inner if isinstance(inner, dict) else data
    if not isinstance(obj, dict):
        refuse("unexpected response shape from Smartlead")
    return obj


def campaign_status(data: Any) -> Any:
    """The vendor's RAW status value, or ``None`` when absent or when a flat and a wrapped copy disagree.
    The raw value is returned untouched (type matters to ``is_non_sending``)."""
    if not isinstance(data, dict):
        return None
    candidates = [data] + ([data["data"]] if isinstance(data.get("data"), dict) else [])
    found = [c["status"] for c in candidates if "status" in c]
    if not found:
        return None
    first = found[0]
    return first if all(type(x) is type(first) and x == first for x in found) else None


# -- steps (email only) ------------------------------------------------------------------------------------


def _text(value: Any, what: str, *, required: bool) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or len(value) > MAX_COPY or (required and not value.strip()):
        refuse(f"{what} is missing or unreadable")
    return value


def email_variant(variants: Any) -> tuple[str, str]:
    """``(subject, body)`` of the ONE variant a Smartlead step takes through this adapter.

    OPEN: the A/B body shape is documented three ways (``seq_variants``, ``variants`` with
    ``variant_distribution``, ``sequence_variants`` on read), so more than one variant is refused rather
    than guessed. A preheader has no Smartlead field and is refused rather than silently dropped.
    """
    if not isinstance(variants, list) or len(variants) != 1 or not isinstance(variants[0], dict):
        refuse("a Smartlead step takes exactly one variant here (A/B variants are not staged)")
    raw = variants[0]
    inner = raw.get("payload")
    payload = inner if isinstance(inner, dict) else raw
    if str(payload.get("preheader") or "").strip():
        refuse("Smartlead has no preheader field - remove the preheader from the step")
    body = next((payload[k] for k in ("content", "email_body", "body") if k in payload), None)
    return _text(payload.get("subject"), "subject", required=False), _text(
        body, "body", required=True
    )


def _delay(row: dict, position: int) -> int:
    """Days to wait before this step. The first step never waits. OPEN: the read name is ``delayInDays`` on
    one page and ``delay_in_days`` on the others, and the sample reply omits it entirely."""
    if position == 0:
        return 0
    details = row.get("seq_delay_details")
    sources = [details] if isinstance(details, dict) else []
    for source in (*sources, row):
        for key in ("delay_in_days", "delayInDays"):
            days = count(source.get(key))
            if days is not None:
                return days
    refuse("a step's delay cannot be read, so the steps cannot be safely rewritten")


def parse_steps(data: Any) -> list[dict]:
    """Existing steps ordered by ``seq_number``: ``{id, seq, subject, body, variants, row}`` where
    ``variants`` is the distinct ``(subject, body)`` pairs (top level first). Unreadable -> refuse.
    The delay is read only when steps are rewritten (:func:`rewrite_body`), never to compare copy."""
    rows = list_of(data, "data", "sequences")
    steps: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            refuse("a step in Smartlead's reply is unreadable")
        seq = count(row.get("seq_number"))
        sid = count(row.get("id"))
        if seq is None or sid is None:
            refuse("a step in Smartlead's reply has no readable id or seq_number")
        subject = _text(row.get("subject"), "a step's subject", required=False)
        body = _text(row.get("email_body"), "a step's body", required=False)
        pairs = [(subject, body)]
        for var in row.get("sequence_variants") or row.get("seq_variants") or []:
            if not isinstance(var, dict):
                refuse("a variant in Smartlead's reply is unreadable")
            pair = (
                _text(var.get("subject"), "a variant's subject", required=False),
                _text(var.get("email_body"), "a variant's body", required=False),
            )
            if pair not in pairs:
                pairs.append(pair)
        steps.append(
            {"id": sid, "seq": seq, "subject": subject, "body": body, "variants": pairs, "row": row}
        )
    steps.sort(key=lambda s: s["seq"])
    return steps


def copy_of(steps: list[dict]) -> list[dict]:
    """``campaign_copy``'s shape: ``[{"step_id", "variants": [{"subject", "content"}]}]``."""
    return [
        {
            "step_id": str(s["id"]),
            "variants": [{"subject": sub, "content": body} for sub, body in s["variants"]],
        }
        for s in steps
    ]


def check_days(absolute_days: Any) -> int:
    """The day a step runs, checked before any request is made. Day 1 is the first step."""
    if isinstance(absolute_days, bool) or not isinstance(absolute_days, int) or absolute_days < 1:
        refuse("absolute_days must be a whole number of 1 or more")
    return absolute_days


def rewrite_body(steps: list[dict], subject: str, body: str, absolute_days: Any) -> dict:
    """The FULL sequences body for ``POST /campaigns/{id}/sequences``: every existing step (with its id, so
    an upsert updates in place and a replace-all keeps it) plus the new step with ``id: null``.

    The write is documented as "create or update" and described as replace-all, so a one-step POST would
    either duplicate or destroy the others: read-modify-write is the only safe form. A step with more than
    one distinct variant cannot be re-sent faithfully and is refused rather than flattened.
    OPEN: the body is ``{"sequences": [...]}`` on the reference page and a bare array in the research note.
    """
    check_days(absolute_days)
    if not steps and absolute_days != 1:
        refuse("the first step runs on day 1 (Smartlead sends it as soon as a lead starts)")
    day = 1
    out: list[dict] = []
    for position, step in enumerate(steps):
        if len(step["variants"]) != 1:
            refuse(f"step {step['seq']} has A/B variants, which this adapter cannot re-send intact")
        wait = _delay(step["row"], position)
        day += wait
        out.append(_step_body(step["id"], step["seq"], step["subject"], step["body"], wait))
    delay = 0 if not steps else absolute_days - day
    if delay < 0 or delay > MAX_DELAY_DAYS:
        refuse(f"absolute_days {absolute_days} gives a delay outside 0-{MAX_DELAY_DAYS} days")
    seq = max((s["seq"] for s in steps), default=0) + 1
    out.append(_step_body(None, seq, subject, body, delay))
    return {"sequences": out}


def _step_body(sid: int | None, seq: int, subject: str, body: str, delay: int) -> dict:
    return {
        "id": sid,
        "seq_number": seq,
        "subject": subject,
        "email_body": body,
        "seq_delay_details": {"delay_in_days": delay},
    }


# -- the virtual schedule ----------------------------------------------------------------------------------
# Smartlead's schedule belongs to ONE campaign (POST /campaigns/{id}/schedule); the shared tool
# ``create_schedule`` has no campaign argument. The tool therefore validates and returns a self-describing
# id, and the id is applied when a campaign is created or its settings updated. Stateless by design: the
# server builds a fresh adapter per call.

_SCHEDULE_PREFIX = "slsched1."
_TZ_RE = re.compile(r"[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+){0,2}")
_HM_RE = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")


def _hm(point: Any) -> str:
    hour = point.get("hour") if isinstance(point, dict) else None
    minute = point.get("minute", 0) if isinstance(point, dict) else None
    if (
        not isinstance(hour, int)
        or isinstance(hour, bool)
        or not isinstance(minute, int)
        or isinstance(minute, bool)
        or not (0 <= hour <= 23 and 0 <= minute <= 59)
    ):
        refuse("a time slot's start or end is not a valid hour and minute")
    return f"{hour:02d}:{minute:02d}"


def parse_schedule(timezone: Any, time_slots: Any) -> dict:
    """Seven day entries -> ``{timezone, days, start_hour, end_hour}``. Smartlead sends in ONE window on
    every sending day, so slots that differ between days, or two windows in a day, are refused rather than
    widened to a window nobody approved."""
    tz = timezone.strip() if isinstance(timezone, str) else ""
    if not _TZ_RE.fullmatch(tz):
        refuse("timezone must be an IANA name such as Europe/London")
    if not isinstance(time_slots, list) or len(time_slots) != 7:
        refuse("time_slots must be exactly 7 entries (one per day-of-week)")
    windows: dict[int, tuple[str, str]] = {}
    for entry in time_slots:
        day = entry.get("day") if isinstance(entry, dict) else None
        if isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6 or day in windows:
            refuse("time_slots days must be the numbers 0-6, each once")
        slots = entry.get("slots") or []
        if not slots:
            continue
        if not isinstance(slots, list) or len(slots) != 1 or not isinstance(slots[0], dict):
            refuse("Smartlead sends in one window per day; give each sending day exactly one slot")
        windows[day] = (_hm(slots[0].get("start")), _hm(slots[0].get("end")))
    if not windows or len(set(windows.values())) != 1:
        refuse("Smartlead needs at least one sending day and the same window on every sending day")
    start, end = next(iter(windows.values()))
    if start >= end:
        refuse("the sending window must end after it starts")
    return {"timezone": tz, "days": sorted(windows), "start_hour": start, "end_hour": end}


def encode_schedule(schedule: dict) -> str:
    raw = json.dumps(schedule, sort_keys=True, separators=(",", ":")).encode()
    return _SCHEDULE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_schedule(schedule_id: Any) -> dict:
    """The schedule an id from :func:`encode_schedule` carries, re-validated field by field."""
    if (
        not isinstance(schedule_id, str)
        or not schedule_id.startswith(_SCHEDULE_PREFIX)
        or len(schedule_id) > 600
    ):
        refuse("schedule_id is not a schedule made by create_schedule on this sequencer")
    token = schedule_id[len(_SCHEDULE_PREFIX) :]
    try:
        raw = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    except (binascii.Error, ValueError):
        refuse("schedule_id is not readable")
    ok = isinstance(raw, dict) and set(raw) == {"timezone", "days", "start_hour", "end_hour"}
    days = raw.get("days") if ok else None
    valid = (
        ok
        and isinstance(raw["timezone"], str)
        and _TZ_RE.fullmatch(raw["timezone"])
        and isinstance(days, list)
        and days
        and all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in days)
        and len(set(days)) == len(days)
        and all(
            isinstance(raw[k], str) and _HM_RE.fullmatch(raw[k]) for k in ("start_hour", "end_hour")
        )
        and raw["start_hour"] < raw["end_hour"]
    )
    if not valid:
        refuse("schedule_id is not a valid schedule")
    return {k: raw[k] for k in ("timezone", "days", "start_hour", "end_hour")}


# -- settings (an allowlist; every value type-checked) ------------------------------------------------------


def _bool(v: Any) -> bool:
    if type(v) is not bool:
        refuse("a boolean setting must be true or false")
    return v


def _int_in(lo: int, hi: int):
    def check(v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            refuse(f"a numeric setting must be a whole number from {lo} to {hi}")
        return v

    return check


def _track(v: Any) -> list[str]:
    # DONT_TRACK_REPLY_TO_AN_EMAIL is never accepted: it would blind the reply detection that stops a
    # sequence. OPEN: the write tokens are DONT_TRACK_* on the reference and DONT_* in its prose and GET.
    allowed = {"DONT_TRACK_EMAIL_OPEN", "DONT_TRACK_LINK_CLICK"}
    if not isinstance(v, list) or not all(isinstance(x, str) and x in allowed for x in v):
        refuse("track_settings may only list DONT_TRACK_EMAIL_OPEN and DONT_TRACK_LINK_CLICK")
    return list(dict.fromkeys(v))


def _stop(v: Any) -> str:
    # Only the stop-on-reply value: any other stop condition could weaken the reply stop.
    # OPEN: the write page lists CLICK_ON_A_LINK / OPEN_AN_EMAIL; GET and prose list REPLY_TO_AN_EMAIL.
    if v != "REPLY_TO_AN_EMAIL":
        refuse("stop_lead_settings may only be REPLY_TO_AN_EMAIL")
    return v


def _text_setting(v: Any) -> str:
    if not isinstance(v, str) or len(v) > 5000:
        refuse("a text setting must be a string of at most 5000 characters")
    return v


def _ooo(v: Any) -> dict:
    keys: dict[str, Callable[[Any], bool | int]] = {
        "ignoreOOOasReply": _bool,
        "autoReactivateOOO": _bool,
        "autoCategorizeOOO": _bool,
    }
    keys["reactivateOOOwithDelay"] = _int_in(0, 365)
    if not isinstance(v, dict) or not v or not set(v) <= set(keys):
        refuse("out_of_office_detection_settings has an unknown or missing key")
    return {k: keys[k](val) for k, val in v.items()}


_SETTINGS: dict[str, Any] = {
    "track_settings": _track,
    "stop_lead_settings": _stop,
    "unsubscribe_text": _text_setting,
    "send_as_plain_text": _bool,
    "force_plain_text": _bool,
    "enable_ai_esp_matching": _bool,
    "auto_pause_domain_leads_on_reply": _bool,
    "domain_level_rate_limit": _bool,
    "add_unsubscribe_tag": _bool,
    "follow_up_percentage": _int_in(0, 100),
    "max_leads_per_day": _int_in(0, 100_000),
    "min_time_between_emails": _int_in(0, 10_000),
    "out_of_office_detection_settings": _ooo,
}


def settings_body(entries: Any) -> dict:
    """``[{"code": <field>, "value": ...}]`` -> the settings body, allowlisted and type-checked. A key that is
    not on the list (``status``, ``client_id``, ``name``...) is refused by name."""
    if not isinstance(entries, list) or not entries:
        refuse("provide a non-empty `settings` list and/or a schedule_id")
    body: dict[str, Any] = {}
    for entry in entries:
        name = (
            next((entry[k] for k in ("code", "name", "key") if k in entry), None)
            if isinstance(entry, dict)
            else None
        )
        if not isinstance(name, str) or "value" not in entry:
            refuse("each setting must be {code: <field name>, value: <value>}")
        if name not in _SETTINGS:
            refuse(f"setting {shown(name)!r} is not one this adapter will change")
        if name in body:
            refuse(f"setting {name!r} is given twice")
        body[name] = _SETTINGS[name](entry["value"])
    return body


# -- a lead row --------------------------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_LEAD_FIELDS = {
    "email": "email",
    "first_name": "first_name",
    "last_name": "last_name",
    "company_name": "company_name",
    "company": "company_name",
    "phone_number": "phone_number",
    "phone": "phone_number",
    "website": "website",
    "location": "location",
    "linkedin_profile": "linkedin_profile",
    "linkedin_url": "linkedin_profile",
    "company_url": "company_url",
}


def lead_field(label: Any) -> str | None:
    """The lead field a row label fills, or ``None`` for a custom field. The one reading of a label: the
    enrolment's suppression re-check reads person labels through it (``agent.enroll_suppression``)."""
    return _LEAD_FIELDS.get(re.sub(r"[\s\-]+", "_", str(label).strip().casefold()))


def lead_from_row(row: Any) -> dict:
    """A flat label-keyed prospect row -> a Smartlead lead. Known labels map to fields, the rest become
    ``custom_fields``. No usable email, an ambiguous label or a nested value refuses the WHOLE batch:
    nothing is sent for a list that cannot be read in full."""
    if not isinstance(row, dict):
        refuse("a prospect row is not an object")
    lead: dict[str, Any] = {}
    custom: dict[str, str] = {}
    for key, value in row.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if isinstance(value, dict | list):
            refuse("a prospect row has a nested value")
        field = lead_field(key)
        if field is None:
            custom[str(key).strip()[:100]] = str(value)
        elif field in lead:
            refuse("a prospect row names the same field twice")
        else:
            lead[field] = str(value).strip()
    email = lead.get("email", "")
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        refuse("a prospect row has no usable email address")
    if len(custom) > MAX_CUSTOM_FIELDS:
        refuse(f"a prospect row has more than {MAX_CUSTOM_FIELDS} custom fields")
    return {**lead, "custom_fields": custom} if custom else lead
