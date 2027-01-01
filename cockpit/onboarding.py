"""cockpit.onboarding — profile creation from Telegram: the ``/onboard`` ingestion, and the
``/wizard`` refusal.

``/onboard`` URL/text ingestion stages a draft for explicit ``/onboard_confirm`` promotion and
does not touch the brain session -- the active profile binding is unaffected until the operator
switches. ``/wizard`` no longer sets anything up (PRD-075 A1-R19, D9): it answers with where to go.
"""

from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.ext import ContextTypes

from cockpit.base import CockpitComponent

logger = logging.getLogger("cockpit.bot")


#: PRD-075 A1-R19 / D9. The wizard wrote `voice.md`, `icp-personas.md` and the rest straight into
#: `profiles/` with no staging, so a stray "yes" overwrote a promoted file. It writes nothing now.
WIZARD_MOVED = "Profile setup moved to Claude Code on the laptop: run the setup skill."


class WizardHandlers(CockpitComponent):
    """``/wizard`` only refuses. It opens no state, asks nothing, and reads no profile."""

    async def cmd_wizard(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """``/wizard`` -- refuse at once and point at the operator's path (the ``setup`` skill)."""
        if not self._is_allowed(update):
            return
        await update.message.reply_text(WIZARD_MOVED)  # type: ignore[union-attr]


class OnboardHandlers(CockpitComponent):
    """URL/text ingestion → staged profile draft → confirm/cancel promotion."""

    async def cmd_onboard(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /onboard <url|text> — ingest and stage a new profile."""
        if not self._is_allowed(update):
            return
        chat = update.effective_chat
        if chat is None:  # the whitelist above already proved a chat is present
            return
        chat_id = chat.id

        args = context.args or []
        source = " ".join(args).strip()
        if not source:
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    "Usage: /onboard <url> or /onboard <pasted text>\n\n"
                    "Example:\n/onboard https://acme.com\n\n"
                    "Other ways to onboard: see docs/onboarding-surfaces.md"
                ),
            )
            return

        cfg = self.cfg
        source_type = (
            "url" if source.startswith("http://") or source.startswith("https://") else "text"
        )

        await context.bot.send_message(
            chat_id=chat_id,
            text=f"Ingesting source ({source_type})... this may take 30-60 seconds.",
        )

        try:
            from agent.onboard import extract, ingest, render, slugify, stage

            raw_text = await asyncio.to_thread(ingest, source, source_type, cfg)
            draft = await extract(raw_text, cfg, source=source, source_type=source_type)
            slug = slugify(draft["company"]["name"])
            files = render(draft)
            draft_id, staged_root = await asyncio.to_thread(
                stage, slug, files, cfg, draft["company"]["name"]
            )

        except (ValueError, RuntimeError) as exc:
            await context.bot.send_message(chat_id=chat_id, text=f"Onboarding failed: {exc}")
            return

        company = draft["company"]
        gaps = draft.get("gaps", [])
        confidence = draft.get("confidence", "unknown")
        gap_text = "\n".join(f"  • {g}" for g in gaps) if gaps else "  _none_"

        summary = (
            f"*Profile draft ready*\n\n"
            f"Company: *{company['name']}*\n"
            f"Slug: `{slug}`\n"
            f"Confidence: {confidence}\n"
            f"Files staged: {len(files)}\n\n"
            f"*Gaps:*\n{gap_text}\n\n"
            f"Draft ID: `{draft_id}`\n\n"
            f"To promote:\n`/onboard_confirm {draft_id} {company['name']}`\n\n"
            f"To discard:\n`/onboard_cancel {draft_id}`"
        )
        await context.bot.send_message(chat_id=chat_id, text=summary, parse_mode="Markdown")

    async def cmd_onboard_confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /onboard_confirm <draft_id> <Company Name> — promote staged profile."""
        if not self._is_allowed(update):
            return
        chat = update.effective_chat
        if chat is None:  # the whitelist above already proved a chat is present
            return
        chat_id = chat.id

        args = context.args or []
        if len(args) < 2:
            await context.bot.send_message(
                chat_id=chat_id,
                text="Usage: /onboard_confirm <draft_id> <Company Name>",
            )
            return

        draft_id = args[0]
        confirmed_name = " ".join(args[1:])

        try:
            import json  # noqa: PLC0415

            from agent.onboard import _staged_root_for_draft_id, promote  # noqa: PLC0415

            staged_root = _staged_root_for_draft_id(draft_id, self.cfg)
            meta = json.loads((staged_root / ".onboard-meta.json").read_text())
            slug = meta["slug"]

            # Tenant safeguard: verify the operator's confirmed name matches the extracted name
            expected_name = meta.get("company_name", "")
            if expected_name and confirmed_name.strip().lower() != expected_name.strip().lower():
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"Company name mismatch.\n"
                        f"Expected: {expected_name}\n"
                        f"Got: {confirmed_name}\n\n"
                        f"Use: /onboard_confirm {draft_id} {expected_name}"
                    ),
                )
                return

            # Minimal draft stub for audit logging (Telegram has no in-memory registry)
            draft_stub = {
                "company": {"name": confirmed_name},
                "source": {},
                "confidence": "unknown",
                "products": [],
                "gaps": [],
            }

            await asyncio.to_thread(promote, slug, draft_id, staged_root, draft_stub, self.cfg)
        except (ValueError, FileNotFoundError) as exc:
            await context.bot.send_message(chat_id=chat_id, text=f"Promote failed: {exc}")
            return

        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"Profile *{slug}* promoted to `profiles/{slug}/`.\n\n"
                f"Use `/profile {slug}` to activate."
            ),
            parse_mode="Markdown",
        )

    async def cmd_onboard_cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /onboard_cancel <draft_id> — discard staged profile."""
        if not self._is_allowed(update):
            return
        chat = update.effective_chat
        if chat is None:  # the whitelist above already proved a chat is present
            return
        chat_id = chat.id

        args = context.args or []
        if not args:
            await context.bot.send_message(
                chat_id=chat_id,
                text="Usage: /onboard_cancel <draft_id>",
            )
            return

        draft_id = args[0]
        try:
            from agent.onboard import _staged_root_for_draft_id, cancel

            staged_root = _staged_root_for_draft_id(draft_id, self.cfg)
            cancel(staged_root)
        except FileNotFoundError as exc:
            await context.bot.send_message(chat_id=chat_id, text=f"Cancel failed: {exc}")
            return

        await context.bot.send_message(
            chat_id=chat_id,
            text=f"Draft `{draft_id}` cancelled.",
            parse_mode="Markdown",
        )
