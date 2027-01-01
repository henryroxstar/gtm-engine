"""The JSON read/write helpers both cockpit stores share — :mod:`agent.cockpit_state` and :mod:`agent.cockpit_pending`.

Split out so neither store imports the other at module top. ``cockpit_state`` re-exports ``cockpit_pending`` on
its last line; while ``cockpit_pending`` also took these helpers from ``cockpit_state``, a cold
``import agent.cockpit_pending`` crashed on the cycle (``tests/contracts/test_sibling_modules_import_cold.py``).
Both import from here instead, and ``cockpit_state`` re-exports every name so its importers are unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import UTC, datetime
from pathlib import Path

from gtm_core.minischema import validate

logger = logging.getLogger("agent.cockpit_state")

# Operator-facing strings for the pending store (contract: asserted verbatim in tests/unit/test_cockpit_state.py)
NOTICE_CORRUPT_PENDING = (
    "I couldn't read my saved approvals — anything waiting may need to be re-run; check the plan"
)
NOTICE_FOREIGN_PENDING = (
    "I ignored a saved approval that did not belong to the profile it was stored under"
)

_STR_MAP = {"type": "object", "additionalProperties": {"type": "string"}}


def _utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> datetime:
    return datetime.now(UTC)


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _read(path: Path, schema: dict) -> tuple[dict | None, str]:
    """Return ``(data, status)``; status is ``ok`` | ``missing`` | ``corrupt``. Never raises."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        logger.warning("cockpit state unreadable: %s", path.name)
        return None, "corrupt"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        logger.warning("cockpit state is not valid JSON/UTF-8: %s", path.name)
        return None, "corrupt"
    errors = validate(data, schema)
    if errors:
        logger.warning("cockpit state failed its schema (%s): %s", path.name, errors[0])
        return None, "corrupt"
    return data, "ok"
