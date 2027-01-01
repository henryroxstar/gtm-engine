"""The one place ``GTM_TRIGGER_JITTER_MAX_S`` is read (PRD-109 ``FS-R1``).

A weekly schedule fires at its local time; with three thousand workspaces all on Monday 09:00 that is
three thousand runs admitted in one instant. Spreading each trigger by a deterministic per-trigger
offset over a quarter hour turns the spike into a ramp without ever moving a schedule to a day its
owner did not ask for — and without any coordination between workers, because the offset is a pure
function of the trigger's id.

This module owns only the CEILING. The offset itself is computed in PostgreSQL
(``trigger_jitter_seconds``, V124) and read back by both callers — ``due_triggers_at`` when it
decides what is due, and ``backend/services/triggers.py`` when it tells a person what comes next —
so the claim and the UI cannot drift apart (test plan §3.4). ``hashtextextended`` is a PostgreSQL
internal with no portable twin; a Python copy of the formula could only ever be checked against the
database, never derived from it, so there is no copy.

Lives here rather than in ``triggers.py`` because ``trigger_loop.py`` needs it too, and
``triggers.py`` is close to its §R10 file-length ceiling.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time

__all__ = ["DEFAULT_TRIGGER_JITTER_MAX_S", "JITTER_MAX_S_CEILING", "trigger_jitter_max_s"]

#: A quarter hour: enough to flatten a 09:00 storm, short enough that "my schedule ran late" is
#: still a quarter of an hour and not a different time of day.
DEFAULT_TRIGGER_JITTER_MAX_S = 900

#: The most spread anyone may configure. Also what keeps ``abs(bigint % n)`` inside an ``int4`` in
#: the SQL, so a nonsense value cannot make the claim raise.
JITTER_MAX_S_CEILING = 86400


def trigger_jitter_max_s() -> int:
    """The configured jitter ceiling, clamped to a whole number of seconds in ``[0, 86400]``.

    Read per call rather than at import, so a test or an operator flipping the variable sees it
    without a restart. An unset or unparseable value is the default; a negative one is 0, which
    means "no spread" and never "wrap the schedule into the previous day".
    """
    raw = os.getenv("GTM_TRIGGER_JITTER_MAX_S")
    if raw is None:
        return DEFAULT_TRIGGER_JITTER_MAX_S
    try:
        return max(0, min(JITTER_MAX_S_CEILING, int(raw)))
    except ValueError:
        return DEFAULT_TRIGGER_JITTER_MAX_S


#: PRD-109 ``FS-R1``: a jittered slot never passes this local time. The claim compares local clock
#: readings, so a jitter that carried a slot past midnight would fire it on the wrong local date,
#: and V065's 15-minute grace would straddle midnight. ``trigger_jitter_seconds`` (V124) applies the
#: same bound in SQL; this is the Python twin, so a caller handing :func:`next_run` an unclamped
#: value cannot make the UI promise a fire time the claim will not honour.
JITTER_LOCAL_CUTOFF = time(23, 43)


def clamp_jitter(local_time: time, jitter_s: int) -> int:
    """``jitter_s`` bounded to the room between ``local_time`` and :data:`JITTER_LOCAL_CUTOFF`."""
    room = (
        datetime.combine(date.min, JITTER_LOCAL_CUTOFF) - datetime.combine(date.min, local_time)
    ).total_seconds()
    return max(0, min(int(jitter_s), int(max(0.0, room))))
