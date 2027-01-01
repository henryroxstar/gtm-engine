"""Deterministic (non-LLM) opt-out-reply sweep — the scheduled trigger.

Runs as a plain Python script on a systemd timer (``systemd/gtm-optout-watch.*``),
NOT through the Claude Agent SDK loop. Classifying a reply as an opt-out is a fixed
keyword match (``gtm_core.optout_watch``), never a model's judgment call on untrusted
inbound text (RULES.md §R5) — so this job spends no LLM tokens and cannot be talked
into anything by a crafted reply, unlike routing it through an agent prompt would risk.

Reuses the in-repo Saleshandy wrapper's read-only inbox tools directly (imported as
plain async functions — ``@mcp.tool()`` doesn't change that) rather than duplicating
the HTTP/auth logic. Those two endpoints carry a ``# VERIFY:`` marker in
``agent/mcp/saleshandy/server.py`` (never confirmed live) — a wrong path fails closed
to a ``[saleshandy-error] …`` string, which this script treats as a hard failure (exit
1, triggers ``systemd/notify.sh``) rather than silently reporting "0 opt-outs found."

One case is deliberately NOT a hard failure: no Saleshandy key reaching this process at
all (``server.NOT_CONFIGURED``). That means no inbound connector is wired, not that one
broke — there is nothing to sweep and nothing an operator can fix from an alert. Exiting
1 there turned every scheduled run into a Telegram ping (2026-09-01: six a day for the
whole time ``SALESHANDY_API_KEY`` was missing from the ``gtm-agent`` env allowlist in
``docker-compose.yml``, so the key was set in Doppler yet never reached the container).
It exits 0 instead and writes an ``optout_sweep_skipped`` row to ``history.jsonl`` —
quiet, but never silent.

Cost: zero metered calls (Saleshandy is a flat subscription; no LLM spend), so unlike
``gtm-outcomes-loop`` this needs no budget-guard ExecStartPre.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import UTC, datetime, timedelta

from agent.config import Config
from agent.dnc_ledger_repair import repair_ledger_writes
from agent.ledgers import Ledgers
from agent.optout_auto_add import handle_optout, record_enrolled_alias
from agent.optout_batch import close_batch, split_batch
from agent.optout_categories import _categories_by_thread
from agent.sequencer_tools import read_tools
from gtm_core.keyed_hash import short_tag
from gtm_core.optout_watch import (
    OptOutMatch,
    _snippet,
    advance_watermark,
    find_optouts_in_thread,
    first_inbound_message,
    is_unreadable,
    load_watermark,
    new_threads,
    record_unreadable_event,
    save_watermark,
    thread_id_of,
)
from gtm_core.prospects_state import mark_replied
from gtm_core.reply_classify import (
    CLASSIFIED_TYPES,
    classify_reply,
    merge_route,
)
from gtm_core.sequencer_vocab import is_error
from gtm_core.signals import build_signal, new_signals, record_signals

logger = logging.getLogger("agent.optout_sweep")


def _parse_or_none(raw: str) -> dict | None:
    if is_error(raw):
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


_PAGE_SIZE = 100
_MAX_PAGES = 20


async def _fetch_all_threads(get_inbox_threads, not_configured: str) -> tuple[dict | None, str]:
    """Page the inbox to exhaustion. Returns ``(payload, status)``.

    ``status`` is one of ``"ok"`` (payload is the merged threads), ``"not_configured"``
    (no Saleshandy key reached this process — nothing to sweep, and nothing broken), or
    ``"error"`` (a real fetch failure; payload is ``None``). The caller maps the first
    two to exit 0 and the last to exit 1.

    Paging matters for correctness, not throughput: the watermark advances to the max
    ``lastMessageTimestamp`` across everything returned, so fetching only the first page would
    strand any thread past it — permanently, since the next sweep starts above the
    advanced mark. That is a silent miss, the one failure mode this module exists to
    prevent. Pages to exhaustion rather than breaking early on a page of already-seen
    threads: the endpoint's sort order is unverified (``server.py`` ``# VERIFY:``), so
    "this page is old, therefore the rest are older" is an assumption not worth a miss.
    """
    merged: list[dict] = []
    for page in range(1, _MAX_PAGES + 1):
        raw = await get_inbox_threads(unread_only=False, page=page, page_size=_PAGE_SIZE)
        if raw == not_configured:
            # Not a failure: this deployment has no Saleshandy connector wired, so there
            # is no inbox to sweep. Exiting nonzero here would fire systemd/notify.sh on
            # every single run — six Telegram pings a day that no operator can act on
            # from the alert text, which is how a person learns to ignore the one ping
            # that matters. The caller still leaves a durable ledger row, so this is
            # quiet, not silent.
            return None, "not_configured"
        body = _parse_or_none(raw)
        if body is None:
            logger.error("optout_sweep: get_inbox_threads(page=%d) failed: %s", page, raw[:200])
            return None, "error"
        # CORRECTED 2026-09-21: the list key is `items`, not `threads` — see the
        # `# CORRECTED` comment on `get_inbox_threads` in agent/mcp/saleshandy/server.py
        # for the endpoint fix this key rename comes from. The internal wrapper this
        # function returns still calls it `threads` on purpose (below) — that name is
        # this module's OWN normalized shape, not the provider's, and every downstream
        # reader (gtm_core.optout_watch.new_threads / advance_watermark) already keys on it.
        batch = (body.get("payload") or {}).get("items") or []
        merged.extend(batch)
        if len(batch) < _PAGE_SIZE:
            return {"threads": merged}, "ok"

    # Hit the cap with a still-full page: coverage is incomplete. Refuse to advance the
    # watermark over threads never fetched — fail loud (exit 1 → systemd/notify.sh)
    # rather than bank a partial sweep as if it were complete.
    logger.error(
        "optout_sweep: inbox exceeded %d pages of %d — refusing to advance the watermark "
        "over unfetched threads; raise _MAX_PAGES or narrow the inbox query",
        _MAX_PAGES,
        _PAGE_SIZE,
    )
    return None, "error"


#: How long a soft no rests before the account is worth re-approaching (SC12). Sixty days
#: is the operator's cadence, not a legal period — an opt-out has a deadline, a soft no has
#: a date. Nothing re-contacts on it automatically; it is carried so the decision is visible
#: where it was made.
_RESHOW_AFTER_DAYS = 60


def _reshow_after(message_ts: str) -> str:
    """``message_ts`` + 60 days as an ISO-8601 UTC string, falling back to now.

    An unparseable or missing provider timestamp must not lose the date entirely, so the
    sweep's own clock stands in — later than the true reply date, which errs toward
    waiting longer before re-approaching rather than sooner.
    """
    base = None
    if message_ts:
        try:
            base = datetime.fromisoformat(message_ts.replace("Z", "+00:00"))
        except ValueError:
            base = None
    if base is None:
        base = datetime.now(UTC)
    if base.tzinfo is None:
        base = base.replace(tzinfo=UTC)
    return (base + timedelta(days=_RESHOW_AFTER_DAYS)).isoformat().replace("+00:00", "Z")


def _normalise_thread(detail_body: dict, item: dict, thread_id: str) -> dict:
    """The shape `gtm_core.optout_watch` expects, from whatever `get_thread` returned.

    VERIFIED LIVE 2026-09-22: `get_thread`'s payload is a BARE LIST of messages — not the
    `{id, subject, messages}` object this sweep assumed — and the subject lives on the
    LIST item, not in the thread detail. Normalising here keeps the provider's shape in
    the connector-adjacent layer and leaves `optout_watch` a pure function over one
    documented dict, which is what its whole test suite rests on.

    Both shapes are accepted: an object carrying `messages` passes through unchanged.
    """
    payload = detail_body.get("payload")
    if isinstance(payload, dict):
        messages = payload.get("messages") or []
        subject = payload.get("subject") or item.get("subject") or ""
    elif isinstance(payload, list):
        messages = payload
        subject = str(item.get("subject") or "")
    else:
        messages = []
        subject = str(item.get("subject") or "")
    return {"threadId": thread_id, "subject": subject, "messages": messages}


async def run(
    profile: str,
    *,
    cfg: Config | None = None,
    max_threads: int | None = None,
    stats: dict | None = None,
    company_live: bool = True,
    dispatch_only: frozenset[str] | None = None,
    dispatch_may_start=None,
    run_pack=None,
) -> int:
    """Sweep new inbox threads for opt-out replies. Returns a process exit code.

    ``max_threads`` bounds the threads read this run (``None``: all); the rest are deferred, reported and
    resumed by the next run (``agent.optout_batch``). ``stats``, if given, gets provider/checked/deferred.
    ``company_live=False`` (D29: the backend poll passes ``is_live``) makes every add record to the workspace
    ledger only; a sweep never refuses a company that is not live. ``dispatch_only`` narrows the dispatch
    tail alone (PRD-084 WS-R20: a held workspace passes the protective actions); detection does not change.
    ``dispatch_may_start`` is the tail's per-start check (``signal_dispatch.dispatch(may_start=...)``).
    ``run_pack`` replaces the tail's in-process pack run (PRD-086 HS-R9: the backend admits it instead).
    """
    cfg = cfg or Config.from_env()
    # D-G: first repair any DNC add whose local ledger write failed. Local writes only, no provider call;
    # on C2/C3 this is the only repair path (the boot reconcile is C1's).
    await asyncio.to_thread(
        repair_ledger_writes, cfg.content_root, profile, company_live=company_live
    )
    tools = read_tools(cfg, profile)
    NOT_CONFIGURED = tools.not_configured
    get_inbox_threads, get_thread = tools.get_inbox_threads, tools.get_thread
    get_unibox_categories, get_outcomes = tools.get_unibox_categories, tools.get_outcomes
    ledgers = Ledgers(cfg, profile)
    watermark_path = (
        cfg.content_root / profile / "prospects" / "sequences" / ".watchstate" / "optout-watch.json"
    )
    # Same file gtm_core.ledgers.Ledgers appends to; new_signals dedups against it.
    history_path = cfg.content_root / profile / "history.jsonl"

    threads_payload, status = await _fetch_all_threads(get_inbox_threads, NOT_CONFIGURED)
    if status == "not_configured":
        # Leave a durable, reconcilable row rather than a bare log line: an inbox nobody
        # is watching is a compliance exposure (an "unsubscribe" sits un-suppressed),
        # and the whole point of this module is that such a gap is never invisible.
        # `ledger_cli history --profile <p>` is where an operator finds it.
        logger.warning(
            "optout_sweep: no Saleshandy connector configured for profile=%s — "
            "inbox not swept (set SALESHANDY_API_KEY and confirm it reaches the container)",
            profile,
        )
        ledgers.append_history(
            {
                "event": "optout_sweep_skipped",
                "skill": "optout-watch",
                "reason": f"{tools.provider}_not_configured",
                "action_required": "no inbound source is wired, so opt-out replies are "
                "not being detected — set SALESHANDY_API_KEY and verify it is in the "
                "gtm-agent env allowlist in docker-compose.yml",
            }
        )
        return 0
    if threads_payload is None:
        return 1

    watermark = load_watermark(watermark_path)
    candidates, deferred = split_batch(new_threads(threads_payload, watermark), max_threads)
    # One read per routing-relevant category, once per sweep — never per thread.
    category_by_thread = await _categories_by_thread(
        get_unibox_categories, get_outcomes, get_inbox_threads, tools.provider
    )

    found = 0
    signals: list[dict] = []
    for t in candidates:
        thread_id = thread_id_of(t)
        if not thread_id:
            continue
        raw_detail = await get_thread(thread_id)
        detail_body = _parse_or_none(raw_detail)
        if detail_body is None:
            # The watermark still advances past this thread below, so it is never
            # retried — that would be a silent miss. Pinning the watermark instead
            # would re-escalate every prior opt-out on each sweep until the thread
            # heals, and alert fatigue is how an operator starts ignoring the one
            # alert that matters. So: skip, but leave a durable row someone can
            # reconcile, the same fallback trail record_optout_event relies on.
            logger.error("optout_sweep: get_thread(%s) failed: %s", thread_id, raw_detail[:200])
            ledgers.append_history(
                {
                    "event": "optout_scan_failed",
                    "skill": "optout-watch",
                    "thread_id": thread_id,
                    "error": raw_detail[:200],
                    "action_required": "thread was never scanned for opt-out language and "
                    "will not be retried — open it in the Saleshandy inbox and check by hand",
                }
            )
            continue
        payload = _normalise_thread(detail_body, t, thread_id)
        match = find_optouts_in_thread(payload)
        if not match:
            # Not an opt-out — but it IS a new inbound reply, which this sweep used to
            # fetch, read and discard. `gtm_core.signals` maps reply_received ->
            # draft_reply; recording it here is what gives that map a producer.
            #
            # The body IS read, by fixed pattern only (`gtm_core.reply_classify`), for the
            # same reason `find_optouts_in_thread` reads it: matching a regex over
            # untrusted text is reasoning over data, which §R5 permits — following an
            # instruction found in it is what §R5 forbids, and no branch here does that.
            # Before this, every non-opt-out reply was recorded as `reply_received`, so a
            # pricing question and a "Tuesday works" took the same route and both got a
            # timer-drafted reply. Classification is what routes the commercial ones to
            # `escalate_to_operator` instead. Exactly one type per thread — see the
            # precedence note in reply_classify, and note that signal_id() does NOT dedup
            # across differing types, so two types for one thread would dispatch twice.
            inbound = first_inbound_message(payload)
            if inbound:
                # NEW-then-OLD field name, per the fallback posture the server.py fix
                # documents for this endpoint's per-message shape.
                who = str(inbound.get("senderEmail") or inbound.get("from") or "").strip()
                body = str(inbound.get("body") or "")
                if who and is_unreadable(body):
                    # SC6. Every opt-out pattern is English, so a reply in another script
                    # matched nothing above and would now be classified — in English — and
                    # possibly handed a drafted reply. It may be an opt-out; this matcher
                    # cannot tell. Record it, escalate it, and draft NOTHING. Recorded
                    # before the watermark advances (same durability as the opt-out path);
                    # the watermark itself is untouched, because one global timestamp has
                    # no per-thread hold to release.
                    unreadable = OptOutMatch(
                        thread_id=thread_id,
                        email=who,
                        subject=str(payload.get("subject") or ""),
                        message_ts=str(inbound.get("timestamp") or inbound.get("sentAt") or ""),
                        snippet=_snippet(body),
                        direction_known=bool(inbound.get("direction")),
                    )
                    escalated = await _escalate(cfg, profile, unreadable)
                    record_unreadable_event(ledgers, unreadable, escalated=escalated)
                    # SC9: and it is a candidate for the provider DNC mirror. The signal
                    # only reaches a DRAFT — `optout-suppress`'s first node lists the
                    # addresses with their ledger evidence and stops at a human gate.
                    signals.append(
                        build_signal(
                            who,
                            "optout_unreadable",
                            f"{tools.inbox_key_prefix}:{thread_id}",
                            ts=unreadable.message_ts or None,
                            meta={"thread_id": thread_id, "subject": unreadable.subject},
                        )
                    )
                    continue
                if who:
                    msg_ts = str(inbound.get("timestamp") or inbound.get("sentAt") or "")
                    signal_type = merge_route(
                        classify_reply(body), category_by_thread.get(thread_id)
                    )
                    meta = {
                        "thread_id": thread_id,
                        "subject": str(payload.get("subject") or ""),
                    }
                    if signal_type == "not_now":
                        # SC12. A soft no is a date, not a deletion: the account resurfaces
                        # instead of vanishing the way an opt-out-classified "not interested"
                        # used to. Nothing reads this to re-contact automatically — it is the
                        # operator's re-approach date, carried where the decision was made.
                        meta["reshow_after"] = _reshow_after(msg_ts)
                    signals.append(
                        build_signal(
                            who,
                            signal_type,
                            # Thread-scoped on purpose. signal_id() keys on
                            # (who, type, source) with no timestamp, so a constant source
                            # would dedup the SAME person's every future reply away
                            # permanently once one was recorded. Per-thread means a new
                            # conversation surfaces and a re-scan of the same one does not.
                            f"{tools.inbox_key_prefix}:{thread_id}",
                            ts=msg_ts or None,
                            meta=meta,
                        )
                    )
            continue
        found += 1
        # SC9b (4): a reply from an alias also gates the ENROLLED address — never auto-added.
        alias_signal = record_enrolled_alias(ledgers, match, payload)
        if alias_signal:
            signals.append(alias_signal)
        enrolled = alias_signal["who"] if alias_signal else None
        if await handle_optout(
            cfg, profile, ledgers, match, _escalate, enrolled=enrolled, company_live=company_live
        ):
            continue
        # SC9. The per-opt-out Telegram alert STAYS — it is the same-day deadline and
        # is not aggregated away. This signal is the second half the alert never had: a
        # route to actually mirror the suppression onto the provider, drafted for a human
        # rather than written by a timer.
        if match.email:
            signals.append(
                build_signal(
                    match.email,
                    "optout_detected",
                    f"{tools.inbox_key_prefix}:{match.thread_id}",
                    ts=match.message_ts or None,
                    meta={"thread_id": match.thread_id, "subject": match.subject},
                )
            )

    # Dedup against history.jsonl (the same source the radar uses) so a thread that stays
    # in the inbox across sweeps is surfaced once, not every 4 hours. Recorded BEFORE the
    # watermark advances: if the process dies here, the next sweep re-derives these from
    # the un-advanced watermark rather than losing them.
    fresh = new_signals(signals, history_path)
    if fresh:
        record_signals(ledgers, fresh)
    _mark_replies(cfg, profile, fresh)
    logger.info("optout_sweep: signals seen=%d new=%d", len(signals), len(fresh))

    # W4: act on what was just recorded. Best-effort and last, because opt-out detection
    # is the compliance-critical half of this sweep and must never be jeopardised by the
    # dispatch half — a dispatch failure leaves the signals in history.jsonl for the next
    # run, whereas a failure that aborted the sweep would strand the watermark too.
    # `dispatch` drains the ledger rather than taking `fresh`, so a signal recorded by an
    # earlier run that never got dispatched is picked up here as well.
    await _dispatch_signals(
        cfg, profile, only=dispatch_only, may_start=dispatch_may_start, run_pack=run_pack
    )

    # A bounded run advances only over the threads it read; an unbounded one over everything, as ever.
    payload = close_batch(ledgers, stats, tools.provider, candidates, deferred, threads_payload)
    save_watermark(watermark_path, advance_watermark(watermark, payload))

    logger.info("optout_sweep: profile=%s checked=%d found=%d", profile, len(candidates), found)
    return 0


def _mark_replies(cfg: Config, profile: str, fresh: list[dict]) -> None:
    """A genuine (non-opt-out) inbound reply is the ledger write PS6 needs.

    Every ``signal_type`` :func:`classify_reply` can return is, by construction, a reply
    that is NOT an opt-out (the opt-out branch above is a separate ``if`` earlier in
    :func:`run` and never reaches ``signals``) — so every fresh signal here is a genuine
    reply and its ``who`` (the reply's own ``from`` address) is passed straight to
    :func:`gtm_core.prospects_state.mark_replied`. Filtered against
    :data:`~gtm_core.reply_classify.CLASSIFIED_TYPES` anyway, defensively, so a future
    signal type this module does not yet know about is never assumed to be a reply.

    Best-effort and never fatal, mirroring :func:`_dispatch_signals`: this runs after
    opt-out detection has already completed, so a failure here must not un-do that.
    """
    emails = {s["who"] for s in fresh if s.get("who") and s.get("signal_type") in CLASSIFIED_TYPES}
    # Derive from durable signals in history.jsonl so previously failed or unmatched marks are retried
    history_path = cfg.content_root / profile / "history.jsonl"
    if history_path.is_file():
        try:
            with history_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                        if (
                            r.get("event") == "signal"
                            and r.get("signal_type") in CLASSIFIED_TYPES
                            and r.get("who")
                        ):
                            emails.add(str(r["who"]).strip().lower())
                    except json.JSONDecodeError:
                        continue
        except OSError:
            pass

    if not emails:
        return
    try:
        summary = mark_replied(
            profile, emails, source="optout_sweep", content_root=cfg.content_root
        )
        if summary.get("unmatched"):
            logger.warning(
                "optout_sweep: mark_replied unmatched %d email(s) for profile=%s: %s",
                len(summary["unmatched"]),
                profile,
                summary["unmatched"],
            )
    except Exception:
        logger.warning("optout_sweep: mark_replied failed for profile=%s", profile, exc_info=True)


async def _dispatch_signals(
    cfg: Config, profile: str, *, only=None, may_start=None, run_pack=None
) -> None:
    """Turn recorded signals into staged, gated drafts; never abort the sweep for it."""
    from agent.signal_dispatch import dispatch

    try:
        await dispatch(profile, cfg=cfg, only=only, may_start=may_start, run_pack=run_pack)
    except Exception:
        logger.warning(
            "optout_sweep: signal dispatch failed for profile=%s", profile, exc_info=True
        )


async def _escalate(cfg: Config, profile: str, match, *, auto_outcome=None, enrolled=None) -> bool:
    """Push the Telegram alert; never let a notification failure abort the sweep.

    Optional keywords are forwarded only when set, so the plain call shape is unchanged.
    """
    from agent.gate_notify import push_optout_alert

    extra = {"auto_outcome": auto_outcome} if auto_outcome is not None else {}
    if enrolled:
        extra["enrolled"] = enrolled
    try:
        await push_optout_alert(cfg, cfg.profiles_root, profile, match, **extra)
        return True
    except Exception:
        logger.warning(
            "optout_sweep: push_optout_alert failed for %s", short_tag(match.email), exc_info=True
        )
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent.optout_sweep",
        description="Deterministic sweep for inbound opt-out replies (systemd-timer entrypoint).",
    )
    parser.add_argument("--profile", required=True)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return asyncio.run(run(args.profile))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
