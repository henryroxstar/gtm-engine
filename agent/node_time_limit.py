"""A wall-clock limit on one graph node (C23, PRD-080 BL-R16, finding N-08).

A node is one SDK turn, and inside that turn a tool call can hang: an MCP server that never answers,
a connector stuck mid-handshake, a transport that stops without closing. Nothing inside the turn
times that out, so until now the node — and with it its concurrency slot under the profile lock and
the run itself — stayed in flight for as long as the worker lived. A cost cap cannot see this (a
hung call spends nothing) and a cancel could not reach it (the node is outside the session store).
A **wall-clock** limit is the one bound that holds regardless of what the node is waiting on; it
protects the slot, not the budget.

The limit is read like the other per-run limits (``max_subagents`` in
``content/<profile>/settings.json``, :mod:`agent.subagent_limit`): ``node_time_limit_s``, default
:data:`DEFAULT_S`, clamped to ``MIN_S..MAX_S``. A missing, corrupt, zero, negative, boolean, non-finite or
non-numeric value is the default — **never unlimited**. The runner (:class:`agent.pipeline.PipelineRunner`)
applies it to every node and fails a node that overruns with ``error = "node_time_limit: <N>s"``.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any

logger = logging.getLogger(__name__)

#: Generous by design: a research node that fans out to helpers legitimately runs for many minutes.
DEFAULT_S = 1800
#: Below this a healthy node would be cut off mid-turn; a smaller value in settings is read as this.
MIN_S = 60
#: Above this a "limit" no longer bounds anything an operator would wait for.
MAX_S = 7200


def resolve_node_time_limit_s(cfg: Any, profile: str) -> float:
    """The profile's ``node_time_limit_s`` clamped to ``MIN_S..MAX_S``; anything unusable is :data:`DEFAULT_S`.

    Read as defensively as :func:`agent.subagent_limit.resolve_max`: a missing or corrupt file falls
    back to the default (with a warning when it exists but cannot be read), never to unlimited.
    """
    try:
        from gtm_core.paths import _safe_segment

        path = cfg.content_root / _safe_segment(profile, "profile") / "settings.json"
        if not path.is_file():
            return DEFAULT_S
        stored = json.loads(path.read_text(encoding="utf-8"))
        raw = stored.get("node_time_limit_s") if isinstance(stored, dict) else None
    except Exception:  # noqa: BLE001 — a bad settings file must not stop a run or lift the limit
        logger.warning("node_time_limit_s unreadable for profile %r; using %d", profile, DEFAULT_S)
        return DEFAULT_S
    # `json.loads` accepts NaN and Infinity; NaN compares False against everything, so it would
    # slip through both the `<= 0` check and the clamp — non-finite is non-numeric here.
    if (
        isinstance(raw, bool)
        or not isinstance(raw, int | float)
        or not math.isfinite(raw)
        or raw <= 0
    ):
        return DEFAULT_S
    return min(max(raw, MIN_S), MAX_S)
