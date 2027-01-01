"""cockpit.gates — the two human gates' wire vocabulary and handlers.

Gate 1 (plan) and Gate 2 (publish) are the cockpit's permanent human-in-the-loop
approval points. This module owns their sentinels, follow-up directives, the
``callback_data`` prefixes that make up the inline-keyboard wire protocol
(including the ``/voice`` mode prefix — every prefix dispatched by
``on_callback`` lives here, next to its dispatcher), and the handlers that
stage, approve, and cancel gated actions. Publishing remains exactly as locked
in :mod:`agent.publish`: the operator approves the exact bytes, the destination
is pinned server-side, and the brain never holds the secret.
"""

from __future__ import annotations

import html
import json
import logging
from datetime import UTC, datetime

import telegram
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from agent.gate1_buttons import GATE1_CRON_PREFIX
from agent.gate_actions import latest_plan_draft
from agent.ledgers import Ledgers
from agent.publish import (
    approval_hash,
    candidate_disclosure_lines,
    parse_publish_block,
    validate_disclosure,
    validate_post,
    validate_schedule,
)
from agent.reply import content_hash as reply_content_hash
from agent.reply import parse_reply_block, validate_reply
from cockpit import copy, epoch
from cockpit.base import CockpitComponent
from cockpit.cron_gate1 import bind_cron_gate1
from cockpit.limits import _TELEGRAM_MSG_LIMIT
from gtm_core.outcomes import append_outcome

logger = logging.getLogger("cockpit.bot")
# --------------------------------------------------------------------------- #
# Gate 1 (content-plan approval) — conversational gate
# --------------------------------------------------------------------------- #
# The content-plan skill ends its turn with this sentinel when a plan DRAFT is
# waiting for approval. The cockpit detects it in the streamed text, strips it,
# and attaches the Approve / Edit / Reject keyboard. A button press injects a
# follow-up prompt into the SAME persistent session (the brain still remembers
# the draft it just proposed) — no SDK permission-callback machinery needed.
_GATE_PLAN_SENTINEL = "⟦GATE:plan⟧"
_GATE_PLAN_APPROVE = "gate:plan:approve"
_GATE_PLAN_EDIT = "gate:plan:edit"
_GATE_PLAN_REJECT = "gate:plan:reject"
# Follow-up prompts injected on a button press. The brain resolves "the active
# profile" / the ISO week from its system prompt + the conversation context.
_APPROVE_DIRECTIVE = (
    "Approved. Promote the pending content plan draft to the final plan for the active profile: "
    "validate each idea as a ContentItem (status 'planned'), write "
    "content/<active>/plans/<YYYY-WW>-plan.md and the matching <YYYY-WW>-plan.json (the ContentItem[] "
    "machine contract), append a history entry, write the plan run-manifest stage via the ledger CLI, "
    "then confirm exactly what you wrote. Resolve <YYYY-WW> to the current ISO week. "
    "After the plan is written and confirmed, immediately run content-research for all approved items "
    "in the plan, then run content-studio for each researched item — producing a linted LinkedIn draft "
    "for each one. Deliver each draft for review."
)
_APPROVE_DIRECTIVE_RENDER = (
    _APPROVE_DIRECTIVE
    + ' After content-studio finishes, any item with `format: "reel"` is scripted for video — run '
    "`video-script` on it using the studio shotlist as input, then route the approved script through "
    "the creator pack's `short-form-video` render nodes (`render-vertical` and `render-feed`) so it "
    "reaches a rendered asset. Do not leave reel items as text-only assets."
)
_REJECT_DIRECTIVE = (
    "Rejected. Discard the pending content plan draft (delete the .pending draft file) and confirm. "
    "Do not write a final plan."
)
# Edit directive: loaded as a format-string so edit_notes can be injected safely.
_EDIT_DIRECTIVE = (
    "Revise the pending content plan draft per these edit notes. Load the draft from "
    "content/<active>/plans/.pending/<YYYY-WW>.draft.json, update the ContentItem[] per the notes "
    "(angle, hook_direction, key_points, tone, avoid may all change), rewrite the .pending draft, "
    "then re-present the plan for approval ending with the gate marker line exactly: "
    f"{_GATE_PLAN_SENTINEL}\n\nEdit notes: {{edit_notes}}"
)
# --------------------------------------------------------------------------- #
# Gate 2 (publish) — the ONLY outbound-posting path
# --------------------------------------------------------------------------- #
# The content-publish skill ends its turn with ⟦GATE:publish⟧ and a delimited
# block carrying the EXACT post text (+ optional https media). The cockpit parses
# it, re-displays the exact bytes for the operator to approve, and ONLY on an
# explicit Approve press does the Python publisher POST to the account-pinned n8n
# webhook. The agent never makes the HTTP call and never sees the publish secret;
# approval is bound to the content hash so approving one draft can't publish a
# different one. callback_data carries a 16-hex token (Telegram's 64-byte cap).
_GATE_PUBLISH_SENTINEL = "⟦GATE:publish⟧"
_PUB_OK_PREFIX = "pub:ok:"
_PUB_NO_PREFIX = "pub:no:"

# --------------------------------------------------------------------------- #
# Reply gate (inbound-triage) — the reply analogue of the publish gate
# --------------------------------------------------------------------------- #
# The inbound-triage skill ends its turn with ⟦GATE:reply⟧ and a delimited block
# carrying the EXACT reply text (+ optional thread id / display context). The
# cockpit parses it, re-displays the exact bytes for the operator to approve, and
# ONLY on an explicit Approve press does the Python reply sender act — which by
# default STAGES the reply for manual send (no auto-send transport configured) and
# logs a `reply` outcome. The brain never sends and never holds a send secret;
# approval is bound to the reply's content hash. callback_data carries a 16-hex token.
_GATE_REPLY_SENTINEL = "⟦GATE:reply⟧"
_REPLY_OK_PREFIX = "rep:ok:"
_REPLY_NO_PREFIX = "rep:no:"

# Reply-mode toggle (/voice): one-tap buttons set the chat's delivery mode.
_VOICE_MODE_PREFIX = "voice:mode:"

# F4: settle a send whose outcome is unknown. callback_data carries the intent batch id ("b-" + 12 hex).
_INTENT_SENT_PREFIX = "intent:sent:"
_INTENT_NOT_PREFIX = "intent:not:"


def _intent_keyboard(batch_id: str) -> InlineKeyboardMarkup:
    """[It went out] / [It didn't] for an "outcome unknown" send (stamped with the boot epoch)."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    copy.INTENT_SENT_LABEL,
                    callback_data=epoch.stamp(f"{_INTENT_SENT_PREFIX}{batch_id}"),
                ),
                InlineKeyboardButton(
                    copy.INTENT_NOT_LABEL,
                    callback_data=epoch.stamp(f"{_INTENT_NOT_PREFIX}{batch_id}"),
                ),
            ]
        ]
    )


def _draft_has_reel(cfg, profile: str) -> bool:
    """True if the newest pending plan draft contains at least one ContentItem with format reel.

    A malformed draft or missing draft returns False — fail closed, never authorize a render
    hand-off from a draft we cannot positively identify as containing a reel.
    """
    draft_path = latest_plan_draft(cfg, profile)
    if draft_path is None:
        return False
    try:
        items = json.loads(draft_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    if not isinstance(items, list):
        return False
    return any(isinstance(item, dict) and item.get("format") == "reel" for item in items)


def _publish_keyboard(token: str) -> InlineKeyboardMarkup:
    """Approve / Cancel keyboard for a staged publish (token binds to the draft)."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Approve & publish", callback_data=epoch.stamp(f"{_PUB_OK_PREFIX}{token}")
                ),
                InlineKeyboardButton(
                    "❌ Cancel", callback_data=epoch.stamp(f"{_PUB_NO_PREFIX}{token}")
                ),
            ]
        ]
    )


def _reply_keyboard(token: str) -> InlineKeyboardMarkup:
    """Approve / Cancel keyboard for a staged reply (token binds to the draft)."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Approve reply", callback_data=epoch.stamp(f"{_REPLY_OK_PREFIX}{token}")
                ),
                InlineKeyboardButton(
                    "❌ Cancel", callback_data=epoch.stamp(f"{_REPLY_NO_PREFIX}{token}")
                ),
            ]
        ]
    )


def _plan_gate_keyboard() -> InlineKeyboardMarkup:
    """The Gate-1 Approve / Edit / Reject inline keyboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Approve", callback_data=epoch.stamp(_GATE_PLAN_APPROVE)),
                InlineKeyboardButton("✏️ Edit", callback_data=epoch.stamp(_GATE_PLAN_EDIT)),
                InlineKeyboardButton("❌ Reject", callback_data=epoch.stamp(_GATE_PLAN_REJECT)),
            ]
        ]
    )


class GateHandlers(CockpitComponent):
    """Stage, approve, and cancel the two human gates (plan + publish)."""

    async def _finalize_publish_gate(self, placeholder, header: str, raw: str) -> None:
        """Re-display the EXACT post for human approval, then attach Approve/Cancel.

        Prompt-injection defense: the post is treated purely as data. We strip the
        whole gate block from the agent's visible prose, then send a SEPARATE,
        clearly-labelled preview showing the exact bytes that will be sent — so the
        operator approves precisely what gets published. The destination is not in
        the draft at all (the server pins the account), so no scraped/model text can
        redirect it. Approval is bound to the content hash via a short token.
        """
        chat_id = placeholder.chat_id
        profile = self.store.active_profile(chat_id)
        draft = parse_publish_block(raw)

        # Strip the entire gate block from the agent's prose for the cleaned reply.
        visible = raw.split(_GATE_PUBLISH_SENTINEL, 1)[0].strip() or "Drafted a LinkedIn post."
        try:
            await placeholder.edit_text((header + visible)[:_TELEGRAM_MSG_LIMIT])
        except telegram.error.BadRequest as exc:
            if "not modified" not in str(exc).lower():
                logger.debug("publish finalize edit_text BadRequest: %s", exc)

        if draft is None:
            await placeholder.reply_text(
                f"{header}⚠️ A publish gate was emitted but no valid post block was found — "
                "nothing staged. Ask me to redraft."
            )
            return

        # Validate BEFORE staging so the operator never approves invalid content
        # (blank post, over-length, or non-https media) only to have it bounce.
        reason = validate_post(draft.post, draft.media_urls, self._publisher.settings.max_chars)
        if reason is None and draft.scheduled_at and not self._publisher.settings.schedule_enabled:
            # Same rationale as the time check below, applied to the kill switch
            # itself: an operator must never approve a schedule that dispatch will
            # refuse seconds later with `schedule_disabled`. Check this BEFORE
            # validate_schedule so the message names the actual blocker.
            reason = (
                "scheduling is disabled (HERMES_SCHEDULE_ENABLED=false) — "
                "redraft without a schedule, or enable scheduling first"
            )
        if reason is None and draft.scheduled_at:
            # Validate the time at STAGING, not at dispatch: an operator must never
            # approve a slot that will be rejected seconds later, and must never be
            # shown a time that this process would not actually send.
            reason = validate_schedule(
                draft.scheduled_at,
                datetime.now(UTC),
                self._publisher.settings.max_horizon_days,
            )
        if reason is None and draft.identity_used:
            # Phase 12 (§6.2) — EU AI Act Article 50: a post behind a synthetic
            # likeness/voice must carry the profile's disclosure line BEFORE it is
            # staged, same fail-closed-at-staging pattern as the schedule checks
            # above. No configured line at all is a refusal, not a silent pass.
            reason = validate_disclosure(
                draft.post,
                draft.identity_used,
                candidate_disclosure_lines(self.cfg.profiles_root, profile),
            )
        if reason:
            await placeholder.reply_text(
                f"{header}Not staged for publish — {reason}. Ask me to redraft."
            )
            return

        media_line = (
            "\n".join(f"• {html.escape(u)}" for u in draft.media_urls)
            if draft.media_urls
            else "<i>none</i>"
        )
        if draft.scheduled_at:
            when_line = f"<b>Send at:</b> {html.escape(draft.scheduled_at)} (UTC)\n"
            action_line = (
                "Review the <b>exact</b> text above. Approving <b>schedules</b> it as-is to the "
                "one pre-authorized account, to post at the time shown <b>with no further review</b>. "
                "Nothing else is sent."
            )
            title = "⏸ <b>Ready to schedule for LinkedIn</b>"
        else:
            when_line = ""
            action_line = (
                "Review the <b>exact</b> text above. Approving publishes it as-is to the one "
                "pre-authorized account. Nothing else is sent."
            )
            title = "⏸ <b>Ready to publish to LinkedIn</b>"
        # Reaching here with identity_used set means validate_disclosure already
        # passed above — this line confirms it to the operator rather than leaving
        # the disclosure check invisible. Platform AI-content toggles (TikTok/YouTube/
        # IG) are per-post UI switches this system cannot reach — remind, don't claim.
        disclosure_line = (
            "\n🪪 <b>Synthetic likeness/voice: disclosed ✓</b> — remember to flip the "
            "platform's own AI-content toggle too, if it has one.\n"
            if draft.identity_used
            else ""
        )
        preview = (
            f"{header}{title} (account pinned server-side):\n\n"
            f"<b>Post (exact):</b>\n<pre>{html.escape(draft.post)}</pre>\n"
            f"<b>Media:</b>\n{media_line}\n"
            f"{when_line}"
            f"{disclosure_line}\n"
            f"{action_line}"
        )
        # Integrity: the operator must see the FULL exact content before approving.
        # If the preview would be truncated, refuse to stage — never let unseen
        # trailing media/text ride along on an approval. (In practice the linter
        # caps the body well under this; this is the hard backstop.)
        if len(preview) > _TELEGRAM_MSG_LIMIT:
            await placeholder.reply_text(
                f"{header}The post + media is too long to show in full for approval. "
                "Shorten it so the exact content fits one message before publishing — nothing staged."
            )
            return

        # The staged hash binds the approval to everything the operator just saw —
        # including the send time. approval_hash falls back to the content hash when
        # unscheduled, so an ordinary publish stages exactly the same value as before.
        key = approval_hash(draft.post, draft.media_urls, draft.scheduled_at)
        token = key[:16]
        self._pending_publish[token] = {
            "post": draft.post,
            "media_urls": list(draft.media_urls),
            "hash": key,
            "scheduled_at": draft.scheduled_at,
            # Carried through to dispatch time so _do_publish can re-verify disclosure
            # against the brand kit as it stands NOW, not as it stood at staging — an
            # operator could edit BRAND.toml's disclosure line in between.
            "identity_used": list(draft.identity_used),
            "chat_id": chat_id,
            "profile": profile,
            # F1: the exact HTML the operator approved, so a restart can re-present the same bytes.
            "preview": preview,
        }
        sent = await placeholder.reply_text(
            preview,
            parse_mode=ParseMode.HTML,
            reply_markup=_publish_keyboard(token),
        )
        self._root._restart.record_presented("publish", token, chat_id, profile, sent)

    async def _finalize_reply_gate(self, placeholder, header: str, raw: str) -> None:
        """Re-display the EXACT reply for human approval, then attach Approve/Cancel.

        The reply analogue of :meth:`_finalize_publish_gate`. The reply text is treated
        purely as data (it was drafted in response to an untrusted inbound message): the
        gate block is stripped from the agent's visible prose and the exact bytes are
        re-shown in a labelled preview so the operator approves precisely what will be
        logged/sent. Approval is bound to the reply's content hash via a short token.
        """
        chat_id = placeholder.chat_id
        profile = self.store.active_profile(chat_id)
        draft = parse_reply_block(raw)

        visible = raw.split(_GATE_REPLY_SENTINEL, 1)[0].strip() or "Drafted a reply."
        try:
            await placeholder.edit_text((header + visible)[:_TELEGRAM_MSG_LIMIT])
        except telegram.error.BadRequest as exc:
            if "not modified" not in str(exc).lower():
                logger.debug("reply finalize edit_text BadRequest: %s", exc)

        if draft is None:
            await placeholder.reply_text(
                f"{header}A reply gate was emitted but no valid reply block was found — "
                "nothing staged. Ask me to redraft."
            )
            return

        reason = validate_reply(draft.body, self._reply_sender.settings.max_chars)
        if reason:
            await placeholder.reply_text(
                f"{header}Not staged for reply — {reason}. Ask me to redraft."
            )
            return

        to_line = html.escape(draft.to) if draft.to else "<i>the reply thread</i>"
        preview = (
            f"{header}⏸ <b>Ready to reply</b> to {to_line}:\n\n"
            f"<b>Reply (exact):</b>\n<pre>{html.escape(draft.body)}</pre>\n\n"
            "Review the <b>exact</b> text above. Approving logs it and (if an auto-send "
            "transport is configured) sends it as-is. By default nothing auto-sends — you send it."
        )
        if len(preview) > _TELEGRAM_MSG_LIMIT:
            await placeholder.reply_text(
                f"{header}The reply is too long to show in full for approval. "
                "Shorten it so the exact content fits one message — nothing staged."
            )
            return

        key = reply_content_hash(draft.body, draft.thread_id)
        token = key[:16]
        self._pending_reply[token] = {
            "body": draft.body,
            "thread_id": draft.thread_id,
            "to": draft.to,
            "hash": key,
            "chat_id": chat_id,
            "profile": profile,
            "preview": preview,
        }
        sent = await placeholder.reply_text(
            preview,
            parse_mode=ParseMode.HTML,
            reply_markup=_reply_keyboard(token),
        )
        self._root._restart.record_presented("reply", token, chat_id, profile, sent)

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:  # noqa: C901, PLR0912  # one dispatcher per wire prefix; spike D-7 added g1:
        """Drive the Gate-1 round-trip from an inline-keyboard press.

        Always ``answer()`` the callback first so Telegram clears the button's
        spinner. Approve / Reject inject a follow-up directive into the chat's
        persistent session and stream the result; Edit parks the chat so its next
        message becomes the edit notes.
        """
        if not self._is_allowed(update):
            return
        query = update.callback_query
        if query is None:
            return
        # Clearing the spinner is mandatory — an unanswered callback leaves the
        # client hanging for ~30s.
        await query.answer()

        chat_id = update.effective_chat.id  # type: ignore[union-attr]
        header = f"[{self.store.active_profile(chat_id)}] "
        data = query.data
        cron_note = ""
        if data and data.startswith(GATE1_CRON_PREFIX):  # spike D-7: bind the run, fall through
            if (bound := await bind_cron_gate1(self, query, chat_id, data)) is None:
                return
            op, cron_note = bound
            data = _GATE_PLAN_APPROVE if op == "ok" else _GATE_PLAN_REJECT

        if data and data.startswith(_VOICE_MODE_PREFIX):
            await self._root._voice_mode._set_voice_mode(
                query, chat_id, data[len(_VOICE_MODE_PREFIX) :]
            )
        elif data and data.startswith((_INTENT_SENT_PREFIX, _INTENT_NOT_PREFIX)):
            sent = data.startswith(_INTENT_SENT_PREFIX)
            prefix = _INTENT_SENT_PREFIX if sent else _INTENT_NOT_PREFIX
            await self._resolve_intent(query, header, chat_id, data[len(prefix) :], sent=sent)
        elif data and data.startswith(_PUB_OK_PREFIX):
            await self._do_publish(query, chat_id, header, data[len(_PUB_OK_PREFIX) :])
        elif data and data.startswith(_PUB_NO_PREFIX):
            await self._cancel_publish(query, header, data[len(_PUB_NO_PREFIX) :])
        elif data and data.startswith(_REPLY_OK_PREFIX):
            await self._do_reply(query, chat_id, header, data[len(_REPLY_OK_PREFIX) :])
        elif data and data.startswith(_REPLY_NO_PREFIX):
            await self._cancel_reply(query, header, data[len(_REPLY_NO_PREFIX) :])
        elif data == _GATE_PLAN_APPROVE:
            self._root._restart.clear_presented("plan", str(chat_id))
            pending_run, profile = (
                self._pending_gate_run_id.pop(chat_id, None),
                self.store.active_profile(chat_id),
            )
            approved = False
            if pending_run is not None:
                from gtm_core.paths import resolve_content_root
                from gtm_core.style_override import approve_for_run

                c_root = getattr(getattr(self, "cfg", None), "content_root", None)
                r_dir = (c_root or resolve_content_root()) / profile / "video" / "remix"
                for p in sorted(r_dir.glob("*/style-override.json")) if r_dir.is_dir() else ():
                    try:
                        doc = json.loads(p.read_text(encoding="utf-8"))
                        if (
                            doc.get("status") == "requested"
                            and doc.get("run_id") == pending_run
                            and doc.get("plan_sha256")
                        ):
                            approved = (
                                approve_for_run(
                                    pending_run,
                                    profile=profile,
                                    approved_by=f"telegram:{chat_id}",
                                    plan_sha256=doc["plan_sha256"],
                                    content_root=c_root,
                                )
                                is not None
                            )
                            if approved:
                                break
                    except Exception:  # nosec B110
                        pass
            directive = (
                "Approved. Style override approved for this remix run. Proceed with remix script."
                if approved
                else (
                    _APPROVE_DIRECTIVE_RENDER
                    if _draft_has_reel(self.cfg, profile)
                    else _APPROVE_DIRECTIVE
                )
            )
            await self._run_gate_directive(query, chat_id, header, directive + cron_note)
        elif data == _GATE_PLAN_REJECT:
            self._root._restart.clear_presented("plan", str(chat_id))
            self._pending_gate_run_id.pop(chat_id, None)
            self._awaiting_edit.pop(chat_id, None)  # cancel any pending edit
            await self._run_gate_directive(query, chat_id, header, _REJECT_DIRECTIVE + cron_note)
        elif data == _GATE_PLAN_EDIT:
            # Park the chat: the next text message is the edit notes (see on_text).
            self._awaiting_edit[chat_id] = True
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except telegram.error.BadRequest:
                pass
            await query.message.reply_text(  # type: ignore[union-attr]
                f"{header}✏️ Send your edit notes and I'll revise the plan, then re-present it."
            )
        else:
            logger.debug("Unhandled callback_data=%r", data)

    async def _run_gate_directive(self, query, chat_id: int, header: str, directive: str) -> None:
        """Drop the gate keyboard, then stream a gate directive into a fresh reply."""
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except telegram.error.BadRequest:
            pass
        placeholder = await query.message.reply_text(f"{header}…")  # type: ignore[union-attr]
        accumulated = await self._root._delivery._stream_into(
            placeholder, header, chat_id, directive
        )
        if accumulated is None:
            return
        await self._root._delivery._finalize(placeholder, header, accumulated)

    async def _do_publish(self, query, chat_id: int, header: str, token: str) -> None:
        """Approve press: fire the account-pinned publish for the staged draft.

        The draft is popped (so a second click finds nothing — and the publisher's
        idempotency would block a re-send anyway). We recompute the content hash and
        verify it matches what was staged: an approval is bound to its exact draft.
        The HTTP call happens here in Python — the brain is not involved and never
        held the publish secret.
        """
        pending = self._pending_publish.pop(token, None)
        self._root._restart.clear_presented("publish", token)
        if pending is None:
            await query.message.reply_text(  # type: ignore[union-attr]
                f"{header}↩️ That publish was already handled or expired — nothing sent."
            )
            return

        # Integrity check first: a mismatch must not clear the keyboard as if the
        # press had been actioned (same ordering as before the A10 extraction).
        staged = approval_hash(
            pending["post"], tuple(pending["media_urls"]), pending.get("scheduled_at")
        )
        if staged != pending["hash"]:
            logger.warning(  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
                "Publish hash mismatch for token=%s — refusing.", token
            )
            await query.message.reply_text(  # type: ignore[union-attr]
                f"{header}Draft integrity check failed — not published."
            )
            return

        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except telegram.error.BadRequest:
            pass

        # Binding + durable idempotency + disclosure + dispatch + audit all live in
        # the shared helper (A10), so the backend's Gate-2 approval runs the
        # identical sequence — one implementation of "publish exactly the approved
        # bytes". identity_used/disclosure_lines are re-resolved here (not just
        # trusted from the staging-time check above) so an operator edit to
        # BRAND.toml between staging and this approve press is still caught.
        from agent.publish_dispatch import dispatch_approved_publish

        identity_used = tuple(pending.get("identity_used") or ())
        outcome = await dispatch_approved_publish(
            self._publisher,
            Ledgers(self.cfg, pending["profile"]),
            post=pending["post"],
            media_urls=tuple(pending["media_urls"]),
            staged_hash=pending["hash"],
            scheduled_at=pending.get("scheduled_at"),
            identity_used=identity_used,
            disclosure_lines=(
                candidate_disclosure_lines(self.cfg.profiles_root, pending["profile"])
                if identity_used
                else ()
            ),
        )

        # F4: a send whose outcome is unknown (this one, or an earlier one this repeat ran into) is not a
        # dead end — say so in plain words and offer the two answers a human can give.
        open_batch = (
            outcome.batch_id
            if outcome.sent_state == "unknown" and outcome.batch_id
            else (outcome.open_batches[0] if outcome.open_batches else None)
        )
        await query.message.reply_text(  # type: ignore[union-attr]
            f"{header}{outcome.operator_line()}",
            reply_markup=_intent_keyboard(open_batch) if open_batch else None,
        )

    async def _resolve_intent(
        self, query, header: str, chat_id: int, batch_id: str, *, sent: bool
    ) -> None:
        """[It went out] / [It didn't]: settle an unknown send through the same path the CLI uses."""
        from gtm_core.dispatch_intents import FileIntentStore

        profile = self.store.active_profile(chat_id)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except telegram.error.BadRequest:
            pass
        store = FileIntentStore(Ledgers(self.cfg, profile))
        try:
            changed = await store.resolve(
                batch_id, "sent" if sent else "not_sent", actor=f"cockpit:{chat_id}"
            )
        except KeyError:
            changed = {"sent": 0, "released": 0}
        if not (changed["sent"] or changed["released"]):  # nothing was open: already settled
            line = copy.INTENT_ALREADY
        else:
            line = copy.INTENT_SENT_DONE if sent else copy.INTENT_NOT_DONE
        await query.message.reply_text(f"{header}{line}")  # type: ignore[union-attr]

    async def _cancel_publish(self, query, header: str, token: str) -> None:
        """Cancel press: drop the staged draft without sending anything."""
        self._pending_publish.pop(token, None)
        self._root._restart.clear_presented("publish", token)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except telegram.error.BadRequest:
            pass
        await query.message.reply_text(f"{header}Cancelled — nothing sent.")  # type: ignore[union-attr]

    async def _do_reply(self, query, chat_id: int, header: str, token: str) -> None:
        """Approve press: stage (default) or send the reply, then log a `reply` outcome.

        The reply analogue of :meth:`_do_publish`. The draft is popped (double-click safe)
        and its content hash re-verified so an approval is bound to its exact draft. By
        default no send transport is configured, so :meth:`agent.reply.ReplySender.send`
        returns ``staged`` — the operator sends it by hand — and either way a ``reply``
        outcome is recorded by Python, never trusted to the brain.
        """
        pending = self._pending_reply.pop(token, None)
        self._root._restart.clear_presented("reply", token)
        if pending is None:
            await query.message.reply_text(  # type: ignore[union-attr]
                f"{header}↩️ That reply was already handled or expired — nothing sent."
            )
            return

        recomputed = reply_content_hash(pending["body"], pending["thread_id"])
        if recomputed != pending["hash"]:
            logger.warning(  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
                "Reply hash mismatch for token=%s — refusing.", token
            )
            await query.message.reply_text(  # type: ignore[union-attr]
                f"{header}Draft integrity check failed — reply not handled."
            )
            return

        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except telegram.error.BadRequest:
            pass

        result = await self._reply_sender.send(pending["body"], pending["thread_id"])

        # Capture the outcome (learning loop) — a reply outcome regardless of whether the
        # transport sent it or it was staged for manual send; both mean "we replied".
        if result.ok:
            try:
                append_outcome(
                    self.cfg.content_root,
                    pending["profile"],
                    {
                        "channel": "email",
                        "outcome": "reply",
                        "ref": pending["thread_id"] or None,
                        "meta": {"status": result.status, "chars": len(pending["body"])},
                    },
                )
            except Exception:  # noqa: BLE001 — an outcome-log failure must never break the reply
                logger.exception("Failed to write reply outcome for profile=%s", pending["profile"])

        # Audit trail in history.jsonl too (same pattern as publish).
        try:
            Ledgers(self.cfg, pending["profile"]).append_history(
                {
                    "event": "reply_staged" if result.status == "staged" else "reply_sent",
                    "skill": "inbound-triage",
                    "status": result.status,
                    "thread_id": pending["thread_id"] or None,
                    "content_sha256": pending["hash"],
                    "chars": len(pending["body"]),
                }
            )
        except Exception:  # noqa: BLE001 — ledger write must never break the reply
            logger.exception("Failed to write reply history for profile=%s", pending["profile"])

        await query.message.reply_text(f"{header}{result.operator_line()}")  # type: ignore[union-attr]

    async def _cancel_reply(self, query, header: str, token: str) -> None:
        """Cancel press: drop the staged reply without sending anything."""
        self._pending_reply.pop(token, None)
        self._root._restart.clear_presented("reply", token)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except telegram.error.BadRequest:
            pass
        await query.message.reply_text(f"{header}Cancelled — nothing sent.")  # type: ignore[union-attr]
