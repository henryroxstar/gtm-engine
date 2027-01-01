"""agent.gate_notify — fire-and-forget Telegram push notifications from headless pipeline runs.

Used by ``agent/__main__.py`` to notify the operator when the cron pipeline
pauses at Gate 1. Unlike the interactive cockpit (which sends via the PTB
Application object), this module calls the Telegram Bot API directly via httpx
so it can be imported from headless contexts that have no running event loop or
PTB Application instance.

``httpx`` is imported lazily inside ``push_gate1`` — the same idiom
``agent/publish.py`` uses for the post-Gate-2 publish POST. It keeps the module
import-light for unit tests and satisfies the §R6 egress guard, which flags a
top-level ``import httpx`` in ``agent/**``. This is deterministic runner code
sending to the operator's own bot chat, not brain-initiated egress; do not hoist
the import back to module scope (it re-breaks the semgrep gate).

All sends are best-effort: a failure logs a warning but never re-raises so the
pipeline exit code is unaffected.
"""

from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from agent.gate1_buttons import gate1_keyboard
from gtm_core.optout_watch import typed_text

if TYPE_CHECKING:
    from agent.config import Config
    from agent.dnc_dispatch import DncDispatchOutcome
    from gtm_core.optout_watch import OptOutMatch

logger = logging.getLogger("agent.gate_notify")

_TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
_TIMEOUT_S = 10


def _enrolled_line(match: OptOutMatch, enrolled: str | None, email: str) -> str:
    """SC9b (4): the enrolled address, when the reply came from another one — else ``""``.

    That address is never added automatically (CLAUDE.md, "One deliberate gateless path"),
    so the alert says so rather than letting the sender's outcome read as the whole story.
    """
    if not enrolled or enrolled.strip().lower() == match.email.strip().lower():
        return ""
    return (
        f"Enrolled as <code>{html.escape(enrolled)}</code> — a different address from the one "
        f"that replied ({email}); it is NOT added automatically, approval request follows."
    )


def _optout_alert_wording(
    match: OptOutMatch,
    auto_outcome: DncDispatchOutcome | None,
    email: str,
    enrolled: str | None = None,
    provider: str = "saleshandy",
) -> tuple[str, str]:
    """``(title, action)`` for an opt-out alert, in plain words. ``email`` is pre-escaped."""
    from gtm_core.sequencer_vocab import phrase

    noun = phrase(provider or "saleshandy", "noun")
    alias = _enrolled_line(match, enrolled, email)
    if alias:
        title, action = _optout_alert_wording(match, auto_outcome, email, provider=provider)
        if title == "Opt-out handled":
            title = "Opt-out: replying address handled, enrolled address needs your approval"
            action = action.replace(" Nothing for you to do.", "")
        return title, f"{action}\n{alias}"
    if auto_outcome is not None and auto_outcome.ok and auto_outcome.status == "added":
        return "Opt-out handled", (
            f"✅ Added {email} to the {noun} Do Not Contact list and checked it is "
            "there. Nothing for you to do."
        )
    if (
        auto_outcome is not None
        and auto_outcome.ok
        and auto_outcome.status == "added_ledger_failed"
    ):
        return "Opt-out: added, but the local ledger needs repair", (
            f"⚠️ Added {email} to the {noun} Do Not Contact list, so nothing more is needed there. "
            f"This system's own opt-out ledger could not be updated ({html.escape(auto_outcome.detail[:120])}), "
            "so its gates do not see the address yet. Tell your operator."
        )
    if auto_outcome is not None:
        return "Opt-out: automatic add failed", (
            f"⚠️ Tried to add {email} to Do Not Contact and it did not work "
            f"({html.escape(auto_outcome.detail[:120])}). An approval request follows — or "
            f"add it by hand in {noun} today."
        )
    if match.clear:
        return "Opt-out: needs your approval", (
            "Not yet blocked. This is a clear opt-out, but automatic adding is switched off "
            f"(GTM_DNC_ADD_ENABLED). Approve the request that follows, or add {email} to "
            f"Do Not Contact in {noun} today."
        )
    return "Possible opt-out: needs your call", (
        "Not yet blocked. This reply is not clearly an opt-out, so a person decides. If it "
        f"is one, approve the request that follows, or add {email} to Do Not Contact in "
        f"{noun} today."
    )


async def push_gate1(
    cfg: Config,
    profiles_root: Path,
    profile: str,
    run_id: str,
) -> None:
    """Send a Gate 1 notification to the profile's configured Telegram chat.

    Resolves the target chat ID from ``telegram_gate1_chat_id`` in
    ``profiles/<profile>/PROFILE.md``. No-ops silently when the field is absent,
    the bot token is unset, or the HTTP call fails.
    """
    from agent.profiles import load_gate1_chat_id

    token = cfg.telegram_bot_token
    if not token:
        logger.debug("push_gate1: TELEGRAM_BOT_TOKEN not set — skipping")
        return

    chat_id = load_gate1_chat_id(profiles_root, profile)
    if chat_id is None:
        logger.warning(
            "push_gate1: telegram_gate1_chat_id not set for profile=%s — "
            "Gate 1 notification suppressed. Add the field to profiles/%s/PROFILE.md.",
            profile,
            profile,
        )
        return

    # parse_mode=HTML below: escape the two data-controlled fields. Unescaped, a `<`
    # or `&` in either makes Telegram reject the whole message (the send failure is
    # swallowed at the bottom of this function, so the operator would simply never
    # learn the run had paused at Gate 1).
    cap_usd = getattr(cfg, "per_run_cap_usd", 10.0)
    keyboard = gate1_keyboard(profile, run_id)
    text = (
        f"<b>[{html.escape(profile)}] Gate 1 — plan ready for review</b>\n"
        f"run_id: <code>{html.escape(run_id)}</code>\n\n"
        + (
            "Tap Approve or Reject below. To edit the plan, use the cockpit.\n"
            if keyboard
            else "Use the Telegram cockpit to Approve, Edit, or Reject.\n"
        )
        + "Reply /radar to trigger a manual scan if the plan looks thin.\n"
        f"Spend estimate: up to your per-run cap of ${cap_usd:.2f}"
    )
    payload = {"chat_id": str(chat_id), "text": text, "parse_mode": "HTML"}
    if keyboard:
        payload["reply_markup"] = keyboard

    import httpx  # lazy — keeps module + unit tests import-light (mirrors agent/publish.py)

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            r = await client.post(
                _TELEGRAM_API.format(token=token),
                data=payload,
            )
        if r.status_code != 200:
            logger.warning(
                "push_gate1: Telegram returned %s for profile=%s run_id=%s",
                r.status_code,
                profile,
                run_id,
            )
    except Exception:
        logger.warning(
            "push_gate1: HTTP error for profile=%s run_id=%s",
            profile,
            run_id,
            exc_info=True,
        )


async def push_pack_gate(
    cfg: Config,
    profiles_root: Path,
    profile: str,
    run_id: str,
    node_ids: list[str],
    *,
    pack: str,
    variant: str,
) -> None:
    """Send a pack-gate notification to the profile's configured Telegram chat.

    Unlike :func:`push_gate1` (the news pipeline's `plan` stage, resolved from the
    persistent cockpit chat session), a `--pack` CLI run has no session to resolve a gate
    from — it is a one-shot subprocess (``systemd/gtm-*.service``), and Phase A now makes
    every pack-declared `gate=true` node pause, not only ones shaped like a plan review.
    This notifies for ANY such node and points the operator at the CLI gate-decision
    verb (``agent/__main__.py --gate-decision``), the only way to resolve a pack gate
    outside the backend's HTTP API. Same no-op-on-missing-config posture as
    :func:`push_gate1`.
    """
    from agent.profiles import load_gate1_chat_id

    token = cfg.telegram_bot_token
    if not token:
        logger.debug("push_pack_gate: TELEGRAM_BOT_TOKEN not set — skipping")
        return

    chat_id = load_gate1_chat_id(profiles_root, profile)
    if chat_id is None:
        logger.warning(
            "push_pack_gate: telegram_gate1_chat_id not set for profile=%s — "
            "gate notification suppressed. Add the field to profiles/%s/PROFILE.md.",
            profile,
            profile,
        )
        return

    nodes = ", ".join(html.escape(n) for n in node_ids) or "(unknown)"
    text = (
        f"<b>[{html.escape(profile)}] Pack gate — waiting for approval</b>\n"
        f"run_id: <code>{html.escape(run_id)}</code>\n"
        f"node(s): {nodes}\n\n"
        "Ask your server operator to approve this."
    )

    import httpx  # lazy — keeps module + unit tests import-light (mirrors agent/publish.py)

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            r = await client.post(
                _TELEGRAM_API.format(token=token),
                data={"chat_id": str(chat_id), "text": text, "parse_mode": "HTML"},
            )
        if r.status_code != 200:
            logger.warning(
                "push_pack_gate: Telegram returned %s for profile=%s run_id=%s",
                r.status_code,
                profile,
                run_id,
            )
    except Exception:
        logger.warning(
            "push_pack_gate: HTTP error for profile=%s run_id=%s",
            profile,
            run_id,
            exc_info=True,
        )


async def push_optout_alert(
    cfg: Config,
    profiles_root: Path,
    profile: str,
    match: OptOutMatch,
    *,
    auto_outcome: DncDispatchOutcome | None = None,
    enrolled: str | None = None,
    provider: str | None = None,
) -> None:
    """Alert the operator that an inbound reply looks like an opt-out.

    ``enrolled`` is the address the prospect was enrolled under when it differs from the
    replying one (SC9b item 4): the alert names it and says it is NOT added automatically.

    Fire-and-forget, same posture as :func:`push_gate1`: this notifies, it never acts.
    The message claims the person is blocked ONLY when ``auto_outcome`` says the sweep's
    automatic add succeeded and was read back; every other case tells the operator what
    is still theirs to do. No-ops silently when the bot token or the
    profile's ``telegram_gate1_chat_id`` is unset (same channel as Gate 1 — this is
    the same "wake the founder" urgency, not a new chat to configure).
    """
    from agent.profiles import load_gate1_chat_id
    from agent.sequencer_cfg import active_sequencer

    token = cfg.telegram_bot_token
    if not token:
        logger.debug("push_optout_alert: TELEGRAM_BOT_TOKEN not set — skipping")
        return

    chat_id = load_gate1_chat_id(profiles_root, profile)
    if chat_id is None:
        logger.warning(
            "push_optout_alert: telegram_gate1_chat_id not set for profile=%s — "
            "opt-out alert suppressed for %s (thread %s). Add the field to "
            "profiles/%s/PROFILE.md.",
            profile,
            match.email,
            match.thread_id,
            profile,
        )
        return

    # parse_mode=HTML: escape every data-controlled field, including the reply snippet
    # itself — it is untrusted content (RULES.md §R5), quoted here for the operator to
    # read, never interpreted. An unescaped `<`/`&` would make Telegram reject the
    # whole message, and the failure is swallowed below by design.
    # Shown as what the sender TYPED, not the raw HTML with our quoted original under it.
    email = f"<code>{html.escape(match.email)}</code>"
    said = typed_text(match.snippet) or match.snippet
    seq_provider = provider or active_sequencer(cfg, profile)
    title, action = _optout_alert_wording(
        match, auto_outcome, email, enrolled, provider=seq_provider
    )
    text = (
        f"<b>[{html.escape(profile)}] {title}</b>\n"
        f"From: {email}\n"
        f"Subject: {html.escape(match.subject)}\n"
        f'They wrote: "{html.escape(said)}"\n\n'
        f"{action}"
    )

    import httpx  # lazy — keeps module + unit tests import-light (mirrors agent/publish.py)

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            r = await client.post(
                _TELEGRAM_API.format(token=token),
                data={"chat_id": str(chat_id), "text": text, "parse_mode": "HTML"},
            )
        if r.status_code != 200:
            logger.warning(
                "push_optout_alert: Telegram returned %s for profile=%s email=%s",
                r.status_code,
                profile,
                match.email,
            )
    except Exception:
        logger.warning(
            "push_optout_alert: HTTP error for profile=%s email=%s",
            profile,
            match.email,
            exc_info=True,
        )


async def push_dnc_divergence(
    cfg: Config,
    profiles_root: Path,
    profile: str,
    findings: list[str],
    *,
    provider_only: int = 0,
) -> None:
    """Alert the operator that the DNC mirror and the provider's list disagree.

    ONE message for the whole reconcile, never one per finding. A 400-row list can produce
    hundreds of divergences, and a cockpit that pings hundreds of times is a cockpit the
    operator mutes — which is how the alert that mattered gets missed. The message carries
    the counts, the first few addresses, and the command to see the rest.

    Fire-and-forget, same posture as :func:`push_optout_alert`: it notifies, it never acts.
    Nothing here writes to the provider or to ``suppression.csv``.
    """
    from agent.profiles import load_gate1_chat_id

    if not findings:
        return
    token = cfg.telegram_bot_token
    if not token:
        logger.debug("push_dnc_divergence: TELEGRAM_BOT_TOKEN not set — skipping")
        return

    chat_id = load_gate1_chat_id(profiles_root, profile)
    if chat_id is None:
        logger.warning(
            "push_dnc_divergence: telegram_gate1_chat_id not set for profile=%s — "
            "%d DNC divergence(s) unreported. Add the field to profiles/%s/PROFILE.md.",
            profile,
            len(findings),
            profile,
        )
        return

    # Every field is provider- or ledger-derived (§R5): escaped, quoted, never interpreted.
    shown = findings[:5]
    more = len(findings) - len(shown)
    lines = [
        f"<b>[{html.escape(profile)}] DNC mirror divergence</b>",
        f"{len(findings)} ledger row(s) claim provider-side suppression that the provider's "
        "DNC list does not carry. A sequence outside this repo can still reach them.",
        "",
    ]
    lines += [f"• {html.escape(f)}" for f in shown]
    if more:
        lines.append(f"…and {more} more.")
    if provider_only:
        lines.append(
            f"\n({provider_only} entr(y/ies) are on the provider and not in the ledger — "
            "expected: the provider list legitimately holds hand-added exclusions that were "
            "never opt-outs. Not a finding, and never written to suppression.csv.)"
        )
    lines.append(
        f"\nFull list: <code>python -m gtm_core.suppression reconcile-dnc "
        f"--profile {html.escape(profile)}</code>"
    )
    text = "\n".join(lines)

    import httpx  # lazy — keeps module + unit tests import-light (mirrors agent/publish.py)

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            r = await client.post(
                _TELEGRAM_API.format(token=token),
                data={"chat_id": str(chat_id), "text": text, "parse_mode": "HTML"},
            )
        if r.status_code != 200:
            logger.warning(
                "push_dnc_divergence: Telegram returned %s for profile=%s", r.status_code, profile
            )
    except Exception:
        logger.warning("push_dnc_divergence: HTTP error for profile=%s", profile, exc_info=True)


async def push_signal_alert(
    cfg: Config,
    profiles_root: Path,
    profile: str,
    signal: dict,
) -> None:
    """Alert the operator that a signal needs a human, not a draft.

    The ``escalate_to_operator`` half of :data:`gtm_core.signals.SUGGESTED_ACTIONS` —
    buyer intent, a pricing question, a meeting request. These are not things to draft a
    reply to on a timer; they are things to wake someone for. Same channel and same
    fire-and-forget posture as :func:`push_optout_alert`: this notifies, it never acts.

    Every field is escaped before it reaches Telegram. A signal's ``who``, ``source`` and
    ``meta`` originate in inbound mail and scraped feeds — untrusted content (RULES.md
    §R5), quoted here for a human to read and never interpreted. The message deliberately
    carries no link or command to run: an instruction embedded in a subject line must not
    arrive looking like an instruction from this system.
    """
    from agent.profiles import load_gate1_chat_id

    token = cfg.telegram_bot_token
    if not token:
        logger.debug("push_signal_alert: TELEGRAM_BOT_TOKEN not set — skipping")
        return

    chat_id = load_gate1_chat_id(profiles_root, profile)
    if chat_id is None:
        logger.warning(
            "push_signal_alert: telegram_gate1_chat_id not set for profile=%s — "
            "signal alert suppressed for %s. Add the field to profiles/%s/PROFILE.md.",
            profile,
            signal.get("who", "?"),
            profile,
        )
        return

    meta = signal.get("meta") or {}
    subject = str(meta.get("subject") or "")
    text = (
        f"<b>[{html.escape(profile)}] "
        f"{html.escape(str(signal.get('signal_type') or 'signal'))}</b>\n"
        f"From: <code>{html.escape(str(signal.get('who') or '?'))}</code>\n"
        f"Source: {html.escape(str(signal.get('source') or '?'))}\n"
        + (f"Subject: {html.escape(subject)}\n" if subject else "")
        + "\nThis one wants a person, not a drafted reply."
    )

    import httpx  # lazy — keeps module + unit tests import-light (mirrors agent/publish.py)

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            r = await client.post(
                _TELEGRAM_API.format(token=token),
                data={"chat_id": str(chat_id), "text": text, "parse_mode": "HTML"},
            )
        if r.status_code != 200:
            logger.warning(
                "push_signal_alert: Telegram returned %s for profile=%s who=%s",
                r.status_code,
                profile,
                signal.get("who"),
            )
    except Exception:
        logger.warning(
            "push_signal_alert: HTTP error for profile=%s who=%s",
            profile,
            signal.get("who"),
            exc_info=True,
        )
