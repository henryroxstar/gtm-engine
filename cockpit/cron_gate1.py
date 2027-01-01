"""Spike D-7: resolve a press on a cron Gate 1 button (``g1:``) to a plan-gate decision.

Split out of :mod:`cockpit.gates` (file-length ratchet, docs/RULES.md §R10); the dispatcher there
calls :func:`bind_cron_gate1` and falls through to its existing plan approve / reject branches.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from agent.gate1_buttons import parse_gate1_callback
from agent.ledgers import Ledgers
from agent.profiles import load_gate1_chat_id
from agent.run_ids import is_journey_run_id
from cockpit import copy
from gtm_core.freeze_marker import weekly_frozen_by


async def bind_cron_gate1(gates, query, chat_id: int, data: str) -> tuple[str, str] | None:
    """Resolve a cron Gate 1 press (spike D-7) to a plan-gate action, or refuse it.

    Freshness comes from the ledger, not the boot epoch: the run's plan stage must still be
    ``awaiting_approval`` and no ``gate_decided`` row may exist for it. If the chat is on another
    profile, a fresh press switches it to the run's profile, but only when that profile's
    ``telegram_gate1_chat_id`` names this chat (several profiles can alert one chat, and the alert
    came from that field); otherwise it is refused and nothing is rebound. A stale press never
    switches. On success this records one content-free ``gate_decided`` row and returns
    ``(op, directive note)``.
    """
    parsed = parse_gate1_callback(data)
    if parsed is None:
        await query.message.reply_text(copy.GATE1_CRON_UNREADABLE)
        return None
    op, profile, run_id = parsed
    # PRD-104 OP-R3: a moved profile's weekly gates are decided in the app. Only a journey run id is
    # exempt (an id this does not recognise is not one), and a refusal rebinds and writes nothing.
    if not is_journey_run_id(run_id) and weekly_frozen_by(gates.cfg.content_root, profile):
        await query.message.reply_text(copy.GATE1_CRON_MOVED.format(profile=profile))
        return None
    switch = gates.store.active_profile(chat_id) != profile
    if switch and load_gate1_chat_id(gates.cfg.profiles_root, profile) != chat_id:
        await query.message.reply_text(copy.GATE1_CRON_WRONG_PROFILE.format(profile=profile))
        return None
    plan_stage = None
    manifest = gates.cfg.content_root / profile / "runs" / f"{run_id}.json"
    try:
        stages = json.loads(manifest.read_text(encoding="utf-8")).get("stages") or []
        plan_stage = next(
            (s for s in stages if isinstance(s, dict) and s.get("name") == "plan"), None
        )
    except (OSError, ValueError, AttributeError):
        plan_stage = None
    ledgers = Ledgers(gates.cfg, profile)
    already = any(
        r.get("event") == "gate_decided" and r.get("run_id") == run_id
        for r in ledgers.iter_history()
    )
    if plan_stage is None or plan_stage.get("status") != "awaiting_approval" or already:
        await query.message.reply_text(copy.GATE1_CRON_NOT_WAITING)
        return None
    if switch:
        try:
            await gates.store.switch_profile(chat_id, profile)
        except ValueError:
            await query.message.reply_text(copy.GATE1_CRON_WRONG_PROFILE.format(profile=profile))
            return None
        await query.message.reply_text(copy.GATE1_CRON_SWITCHED.format(profile=profile))
    ledgers.append_history(
        {
            "event": "gate_decided",
            "kind": "plan",
            "decision": "approve" if op == "ok" else "reject",
            "via": "telegram",
            "run_id": run_id,
            "presented_at": plan_stage.get("ended") or plan_stage.get("started"),
            "decided_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    )
    gates._pending_gate_run_id[chat_id] = run_id
    note = f" This decision is for run_id {run_id} (profile {profile})."
    return op, note
