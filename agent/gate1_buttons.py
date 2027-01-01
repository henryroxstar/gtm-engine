"""Gate 1 cron buttons (spike D-7): the Approve / Reject callback codec and its keyboard.

Shared by the pipeline (:mod:`agent.gate_notify` builds the buttons) and the cockpit
(:mod:`cockpit.cron_gate1` parses a press). No I/O here.
"""

from __future__ import annotations

import json
import re

# --------------------------------------------------------------------------- #
# Gate 1 cron buttons (spike D-7)
# --------------------------------------------------------------------------- #
# The cron push runs in the pipeline process, which cannot know the cockpit's boot epoch, so these
# buttons are outside the epoch rule (cockpit.guard). Each one names its run instead, and the
# cockpit proves freshness against that run's manifest and the gate_decided rows. Both fields are a
# closed shape so a button can never name a path, and the whole value fits Telegram's 64-byte cap.
GATE1_CRON_PREFIX = "g1:"
_GATE1_OPS = ("ok", "no")
_GATE1_PROFILE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_GATE1_RUN_RE = re.compile(r"r-\d{8}-[a-z0-9][a-z0-9-]{0,39}")
_CALLBACK_MAX_BYTES = 64


def gate1_callback(op: str, profile: str, run_id: str) -> str | None:
    """``g1:<op>:<profile>:<run_id>``, or ``None`` when any part is out of shape or too long."""
    if op not in _GATE1_OPS:
        return None
    if not (_GATE1_PROFILE_RE.fullmatch(profile) and _GATE1_RUN_RE.fullmatch(run_id)):
        return None
    data = f"{GATE1_CRON_PREFIX}{op}:{profile}:{run_id}"
    return data if len(data.encode()) <= _CALLBACK_MAX_BYTES else None


def parse_gate1_callback(data: str) -> tuple[str, str, str] | None:
    """Inverse of :func:`gate1_callback`: ``(op, profile, run_id)``, or ``None`` if malformed."""
    if not data.startswith(GATE1_CRON_PREFIX):
        return None
    parts = data[len(GATE1_CRON_PREFIX) :].split(":")
    if len(parts) != 3:
        return None
    op, profile, run_id = parts
    return (op, profile, run_id) if gate1_callback(op, profile, run_id) == data else None


def gate1_keyboard(profile: str, run_id: str) -> str | None:
    """The Approve / Reject inline keyboard as Bot API JSON, or ``None`` if the run can't carry one."""
    ok = gate1_callback("ok", profile, run_id)
    no = gate1_callback("no", profile, run_id)
    if ok is None or no is None:
        return None
    row = [
        {"text": "✅ Approve", "callback_data": ok},
        {"text": "❌ Reject", "callback_data": no},
    ]
    return json.dumps({"inline_keyboard": [row]}, ensure_ascii=False)
