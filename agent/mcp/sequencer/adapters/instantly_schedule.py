"""Instantly keeps a campaign's schedule INSIDE the campaign (``campaign_schedule``); it has no schedule
resource. So ``create_schedule`` makes no request: it validates the Saleshandy-shaped ``time_slots`` and
returns a self-describing schedule id (``sched1:<url-safe base64 of the Instantly schedule>``) that
``create_sequence`` / ``update_sequence_settings`` decode and fold into the campaign body.

Why the id carries the schedule instead of the adapter remembering it: the stdio server builds a fresh
adapter per tool call and may be restarted between calls, so process memory cannot be the store. The id is
decoded and RE-VALIDATED field by field before use (a forged id can only ever yield a valid schedule), and it
is only ever used as a request body value, never as a path.

Two vendor facts this encodes, both left for the live contract test to settle (see the build report):

* ``days`` is keyed ``"0"``..``"6"``. The vendor's own example (0-4 true, 5-6 false) reads as a working week,
  so key 0 is taken to be MONDAY. The Saleshandy-shaped input numbers Sunday 0 .. Saturday 6.
* ``timezone`` must be one of the 102 zones in the vendor schema. It lacks ``America/New_York``,
  ``Europe/London``, ``Asia/Singapore`` and ``UTC``; a zone outside the list is refused rather than
  replaced by a guessed equivalent (the operator can pick one, e.g. ``America/Detroit`` for US Eastern).
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

SCHEDULE_ID_PREFIX = "sched1:"
_MAX_ID_LEN = 4000
_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")

TIMEZONES: frozenset[str] = frozenset(
    (
        "Etc/GMT+12", "Etc/GMT+11", "Etc/GMT+10", "America/Anchorage", "America/Dawson",
        "America/Creston", "America/Chihuahua", "America/Boise", "America/Belize", "America/Chicago",
        "America/Bahia_Banderas", "America/Regina", "America/Bogota", "America/Detroit",
        "America/Indiana/Marengo", "America/Caracas", "America/Asuncion", "America/Glace_Bay",
        "America/Campo_Grande", "America/Anguilla", "America/Santiago", "America/St_Johns",
        "America/Sao_Paulo", "America/Argentina/La_Rioja", "America/Araguaina", "America/Godthab",
        "America/Montevideo", "America/Bahia", "America/Noronha", "America/Scoresbysund",
        "Atlantic/Cape_Verde", "Africa/Casablanca", "America/Danmarkshavn", "Europe/Isle_of_Man",
        "Atlantic/Canary", "Africa/Abidjan", "Arctic/Longyearbyen", "Europe/Belgrade", "Africa/Ceuta",
        "Europe/Sarajevo", "Africa/Algiers", "Africa/Windhoek", "Asia/Nicosia", "Asia/Beirut",
        "Africa/Cairo", "Asia/Damascus", "Europe/Bucharest", "Africa/Blantyre", "Europe/Helsinki",
        "Europe/Istanbul", "Asia/Jerusalem", "Africa/Tripoli", "Asia/Amman", "Asia/Baghdad",
        "Europe/Kaliningrad", "Asia/Aden", "Africa/Addis_Ababa", "Europe/Kirov", "Europe/Astrakhan",
        "Asia/Tehran", "Asia/Dubai", "Asia/Baku", "Indian/Mahe", "Asia/Tbilisi", "Asia/Yerevan",
        "Asia/Kabul", "Antarctica/Mawson", "Asia/Yekaterinburg", "Asia/Karachi", "Asia/Kolkata",
        "Asia/Colombo", "Asia/Kathmandu", "Antarctica/Vostok", "Asia/Dhaka", "Asia/Rangoon",
        "Antarctica/Davis", "Asia/Novokuznetsk", "Asia/Hong_Kong", "Asia/Krasnoyarsk", "Asia/Brunei",
        "Australia/Perth", "Asia/Taipei", "Asia/Choibalsan", "Asia/Irkutsk", "Asia/Dili",
        "Asia/Pyongyang", "Australia/Adelaide", "Australia/Darwin", "Australia/Brisbane",
        "Australia/Melbourne", "Antarctica/DumontDUrville", "Australia/Currie", "Asia/Chita",
        "Antarctica/Macquarie", "Asia/Sakhalin", "Pacific/Auckland", "Etc/GMT-12", "Pacific/Fiji",
        "Asia/Anadyr", "Asia/Kamchatka", "Etc/GMT-13", "Pacific/Apia",
    )
)  # fmt: skip


def _hhmm(point: Any) -> str | None:
    if not isinstance(point, dict):
        return None
    hour, minute = point.get("hour"), point.get("minute", 0)
    for part, top in ((hour, 23), (minute, 59)):
        if type(part) is not int or not 0 <= part <= top:
            return None
    return f"{hour:02d}:{minute:02d}"


def _entry(name: str, start: str, end: str, tz: str, days: set[int]) -> dict:
    return {
        "name": name,
        "timing": {"from": start, "to": end},
        "days": {str(k): k in days for k in range(7)},
        "timezone": tz,
    }


def build_schedule(name: Any, timezone: Any, time_slots: Any) -> dict | str:
    """The Instantly ``campaign_schedule`` for Saleshandy-shaped input, or a plain-words reason it cannot be."""
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        return "name is required (1-100 characters)"
    if not isinstance(timezone, str) or timezone.strip() not in TIMEZONES:
        return (
            f"timezone {str(timezone)[:40]!r} is not one Instantly accepts; pick one of its supported "
            "zones (for example America/Detroit for US Eastern, Asia/Brunei for Singapore time)"
        )
    if not isinstance(time_slots, list) or len(time_slots) != 7:
        return "time_slots must be exactly 7 entries (one per day of the week, 0=Sunday)"
    windows: dict[tuple[str, str], set[int]] = {}
    seen: set[int] = set()
    for item in time_slots:
        day = item.get("day") if isinstance(item, dict) else None
        slots = item.get("slots") if isinstance(item, dict) else None
        if type(day) is not int or not 0 <= day <= 6 or day in seen or not isinstance(slots, list):
            return "each time_slots entry needs a distinct day 0-6 and a slots list"
        seen.add(day)
        if len(slots) > 1:
            return "Instantly takes one sending window per day; give each day at most one slot"
        for slot in slots:
            start = _hhmm(slot.get("start")) if isinstance(slot, dict) else None
            end = _hhmm(slot.get("end")) if isinstance(slot, dict) else None
            if start is None or end is None or start >= end:
                return "each slot needs a start before its end, as {hour, minute} within one day"
            windows.setdefault((start, end), set()).add((day - 1) % 7)
    if not windows:
        return "at least one day needs a sending window"
    label = name.strip()
    entries = [
        _entry(label if n == 0 else f"{label} ({n + 1})", s, e, timezone.strip(), days)
        for n, ((s, e), days) in enumerate(sorted(windows.items()))
    ]
    return {"schedules": entries}


_BAD_ID = "the schedule id is not a schedule this adapter made"


def _clean(schedule: Any) -> dict | str:
    """Rebuild a schedule from its validated fields only, whatever shape came in."""
    entries = schedule.get("schedules") if isinstance(schedule, dict) else None
    if not isinstance(entries, list) or not 1 <= len(entries) <= 7:
        return _BAD_ID
    out = []
    for entry in entries:
        timing = entry.get("timing") if isinstance(entry, dict) else None
        days = entry.get("days") if isinstance(entry, dict) else None
        if not (isinstance(timing, dict) and isinstance(days, dict)):
            return _BAD_ID
        start, end, name = timing.get("from"), timing.get("to"), entry.get("name")
        ok = (
            isinstance(name, str)
            and 1 <= len(name) <= 120
            and entry.get("timezone") in TIMEZONES
            and isinstance(start, str)
            and isinstance(end, str)
            and _HHMM.fullmatch(start) is not None
            and _HHMM.fullmatch(end) is not None
            and start < end
            and set(days) == {str(k) for k in range(7)}
            and all(type(v) is bool for v in days.values())
            and any(days.values())
        )
        if not ok:
            return _BAD_ID
        out.append(
            {
                "name": name,
                "timing": {"from": start, "to": end},
                "days": {k: days[k] for k in sorted(days)},
                "timezone": entry["timezone"],
            }
        )
    return {"schedules": out}


def encode_schedule_id(schedule: dict) -> str:
    raw = json.dumps(schedule, separators=(",", ":"), sort_keys=True).encode()
    return SCHEDULE_ID_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_schedule_id(schedule_id: Any) -> dict | str:
    """The validated ``campaign_schedule`` a ``create_schedule`` id stands for, or why it is unusable."""
    if (
        not isinstance(schedule_id, str)
        or not schedule_id.startswith(SCHEDULE_ID_PREFIX)
        or len(schedule_id) > _MAX_ID_LEN
    ):
        return "schedule_id must be an id returned by create_schedule"
    body = schedule_id[len(SCHEDULE_ID_PREFIX) :]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        return _clean(json.loads(raw))
    except (ValueError, UnicodeDecodeError):
        return "schedule_id must be an id returned by create_schedule"
