"""SessionStore — per-chat session registry with per-chat profile binding (no global ACTIVE_PROFILE)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import TYPE_CHECKING

from .. import profiles
from .runtime import AgentSession

if TYPE_CHECKING:  # type hints only
    from ..config import Config

# Keep the pre-split logger name: log routing and filters keyed on "agent.session" must not change.
logger = logging.getLogger("agent.session")


class SessionStore:
    """Per-chat session registry. Each ``chat_id`` binds its own profile.

    There is no global mutable profile: ``active_profile(chat_id)`` falls back to
    ``cfg.default_profile`` until a chat explicitly switches via
    :meth:`switch_profile`. Switching closes and drops the chat's old session so
    the next :meth:`session` call rebuilds it against the new profile.

    A per-store :class:`asyncio.Lock` serialises session creation/teardown so
    concurrent updates for the same chat cannot race two clients into existence.
    """

    #: Reply-delivery modes a chat can select (see :meth:`set_reply_mode`).
    #: ``both`` = text bubble + voice clip (default), ``text`` = text only,
    #: ``voice`` = voice clip only (gates always force text — see the cockpit).
    REPLY_MODES = ("both", "text", "voice")

    def __init__(
        self,
        cfg: Config,
        can_use_tool_factory=None,
        *,
        state=None,
        settings=None,
        notice_sink=None,
    ) -> None:
        self._cfg = cfg
        # F1: durable state (None = exactly the old in-memory behaviour), the COCKPIT_* settings, and an
        # async ``(chat_id, text)`` sink the cockpit uses to tell the operator about a silent reset.
        self._state = state
        if settings is None:
            from ..cockpit_state import CockpitSettings

            settings = CockpitSettings.from_env()
        self._settings = settings
        self._notice_sink = notice_sink
        self._notices: dict[int, list[str]] = {}
        # chat_id -> bound profile name
        self._profiles: dict[int, str] = {}
        # chat_id -> reply-delivery mode (default "both"). Persisted to disk so a
        # cockpit redeploy doesn't silently reset everyone back to "both".
        self._reply_modes: dict[int, str] = {}
        self._load_reply_modes()
        # chat_id -> live AgentSession (created on demand)
        self._sessions: dict[int, AgentSession] = {}
        # Optional factory: chat_id -> can_use_tool callback. The cockpit supplies one so a
        # blocked tool can be surfaced to that specific operator; without it, sessions fall
        # back to the fail-closed headless policy in build_agent_options.
        self._can_use_tool_factory = can_use_tool_factory
        self._lock = asyncio.Lock()

    def _new_session(
        self, profile: str, chat_id: int, *, allow_resume: bool = True
    ) -> AgentSession:
        """Create an :class:`AgentSession`, binding the per-chat permission callback if any.

        With durable state, a session recorded for THIS ``(chat, profile)`` is resumed (F1) unless it has
        been idle too long or run too many turns — in which case the conversation starts fresh and the
        operator is told. The key includes the profile, so a ``/profile`` switch can never resume another
        profile's conversation.
        """
        cb = self._can_use_tool_factory(chat_id) if self._can_use_tool_factory else None
        resume = None
        on_id = None
        if self._state is not None:
            state = self._state
            on_id = lambda sid, c=chat_id, p=profile: state.record_session(c, p, sid)  # noqa: E731
            if allow_resume and self._settings.session_resume:
                decision = state.resume_decision(
                    chat_id,
                    profile,
                    self._settings.session_max_idle_days,
                    self._settings.session_max_turns,
                )
                resume = decision.session_id
                if decision.notice:
                    state.drop_session(chat_id, profile)
                    self._notices.setdefault(chat_id, []).append(decision.notice)
        return AgentSession(self._cfg, profile, can_use_tool=cb, resume=resume, on_session_id=on_id)

    def active_profile(self, chat_id: int) -> str:
        """Return the profile bound to ``chat_id`` (default: ``cfg.default_profile``)."""
        bound = self._profiles.get(chat_id)
        if bound is None and self._state is not None:
            bound = self._state.binding(chat_id)
        return bound or self._cfg.default_profile

    async def _flush_notices(self, chat_id: int) -> None:
        """Deliver any queued silent-reset notices for ``chat_id`` (best-effort, never blocks a turn)."""
        queued = self._notices.pop(chat_id, [])
        if not queued or self._notice_sink is None:
            return
        for text in queued:
            try:
                await self._notice_sink(chat_id, text)
            except Exception:  # noqa: BLE001 — a notice that cannot be delivered must not cost the turn
                logger.debug("could not deliver notice to chat_id=%s", chat_id, exc_info=True)

    def reply_mode(self, chat_id: int) -> str:
        """Return ``chat_id``'s reply-delivery mode (default ``"both"``)."""
        return self._reply_modes.get(chat_id, "both")

    def set_reply_mode(self, chat_id: int, mode: str) -> None:
        """Bind ``chat_id`` to reply-delivery ``mode`` and persist the change.

        Raises:
            ValueError: if ``mode`` is not one of :attr:`REPLY_MODES`.
        """
        if mode not in self.REPLY_MODES:
            raise ValueError(f"unknown reply mode {mode!r}; expected one of {self.REPLY_MODES}")
        self._reply_modes[chat_id] = mode
        self._save_reply_modes()

    def _reply_modes_path(self) -> Path:
        """Durable store for per-chat reply modes (survives cockpit redeploys).

        Lives in the cross-profile ``_system`` area on the persistent content
        volume, beside the costs ledger — reply mode is a per-chat cockpit
        setting, not tenant content, so it is profile-independent and must not
        sit under any one profile's ``content/<active>/`` tree.
        """
        return self._cfg.content_root / "_system" / "cockpit-prefs.json"

    def _load_reply_modes(self) -> None:
        """Populate ``self._reply_modes`` from disk; best-effort, never raises.

        A missing, corrupt, or hand-edited file degrades to the in-memory default
        rather than crashing cockpit startup: unknown modes and non-integer chat
        ids are skipped individually.
        """
        try:
            raw = json.loads(self._reply_modes_path().read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError, OSError):
            return
        modes = raw.get("reply_modes") if isinstance(raw, dict) else None
        if not isinstance(modes, dict):
            return
        for key, mode in modes.items():
            if mode not in self.REPLY_MODES:
                continue
            try:
                self._reply_modes[int(key)] = mode
            except (TypeError, ValueError):
                continue

    def _save_reply_modes(self) -> None:
        """Persist ``self._reply_modes`` atomically; best-effort, never raises.

        A failed write must never break the chat flow — the in-memory value still
        applies for the rest of the process; only cross-restart persistence is
        lost. The temp-file + ``replace`` keeps a concurrent reader from ever
        seeing a half-written file.
        """
        path = self._reply_modes_path()
        payload = {"reply_modes": {str(cid): m for cid, m in self._reply_modes.items()}}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            logger.debug("Could not persist reply modes to %s: %s", path, exc)

    async def switch_profile(self, chat_id: int, name: str) -> None:
        """Bind ``chat_id`` to profile ``name``, tearing down any old session.

        Validates ``name`` via :func:`profiles.profile_dir` (raises ``ValueError``
        on an unknown profile). If the profile actually changed, the existing
        session for the chat is closed and dropped so the next :meth:`session`
        call rebuilds against the new profile's system prompt + MCP config.
        """
        # Validate first — raises ValueError if the profile does not exist.
        profiles.profile_dir(self._cfg.profiles_root, name)

        async with self._lock:
            previous = self.active_profile(chat_id)
            self._profiles[chat_id] = name
            if self._state is not None:
                self._state.set_binding(chat_id, name)
            if previous != name:
                old = self._sessions.pop(chat_id, None)
                if old is not None:
                    await old.close()

    def session(self, chat_id: int) -> AgentSession:
        """Return the chat's session, creating it if absent or if the profile changed.

        NOTE: this is intentionally synchronous (it does not ``connect()``) so it
        can be called from non-async code; the session connects lazily on first
        :meth:`AgentSession.run`. If the bound profile no longer matches the cached
        session's profile, a fresh (disconnected) session is created — the stale
        one is replaced but not closed here (use :meth:`switch_profile` for clean
        teardown; this branch only guards against drift).
        """
        wanted = self.active_profile(chat_id)
        existing = self._sessions.get(chat_id)
        if existing is None or existing.profile != wanted:
            existing = self._new_session(wanted, chat_id)
            self._sessions[chat_id] = existing
        return existing

    async def run(self, chat_id: int, prompt: str) -> AsyncGenerator[str, None]:
        """Run ``prompt`` on ``chat_id``'s session, yielding streamed assistant text.

        The get-or-create runs under the store lock so two concurrent updates for
        the same chat cannot race two ``ClaudeSDKClient``s into existence (PTB
        dispatches each update in its own task). The lock is released before the
        (long) run so it never serialises unrelated chats.
        """
        async with self._lock:
            wanted = self.active_profile(chat_id)
            sess = self._sessions.get(chat_id)
            if sess is None or sess.profile != wanted:
                sess = self._new_session(wanted, chat_id)
                self._sessions[chat_id] = sess
        await self._flush_notices(chat_id)
        started = False
        try:
            async for text in sess.run(prompt):
                started = True
                yield text
        except Exception as exc:
            if started or not self._is_failed_resume(sess, exc):
                raise
            # The CLI has no transcript for the id we asked it to resume (e.g. the volume was lost).
            # Forget the dead id, start a fresh conversation, tell the operator, and replay the prompt.
            logger.warning(
                "resume failed for chat_id=%s profile=%s — starting fresh", chat_id, wanted
            )
            if self._state is not None:
                self._state.drop_session(chat_id, wanted)
            try:
                await sess.close()
            except Exception:  # noqa: BLE001
                logger.debug("closing the failed-resume session raised", exc_info=True)
            async with self._lock:
                sess = self._new_session(wanted, chat_id, allow_resume=False)
                self._sessions[chat_id] = sess
            from ..cockpit_state import NOTICE_FAILED_RESUME

            self._notices.setdefault(chat_id, []).append(NOTICE_FAILED_RESUME)
            await self._flush_notices(chat_id)
            async for text in sess.run(prompt):
                yield text

    @staticmethod
    def _is_failed_resume(sess: AgentSession, exc: BaseException) -> bool:
        """True only for the CLI's own "no transcript for that id" error on a session we asked to resume.

        Anything else (network, auth, a crashed CLI) must NOT make the store forget a good session id.
        """
        return sess.resumed_from is not None and "No conversation found" in str(exc)

    async def interrupt(self, chat_id: int) -> bool:
        """Interrupt the turn running on ``chat_id``'s live session (``/stop``). False if nothing is running.

        Never raises: a session that cannot be interrupted is reported as "nothing to stop".
        """
        sess = self._sessions.get(chat_id)
        if sess is None:
            return False
        try:
            return await sess.interrupt()
        except Exception:  # noqa: BLE001 — a failed interrupt must never become an error for the operator
            logger.warning("interrupt failed for chat_id=%s", chat_id, exc_info=True)
            return False

    async def reset(self, chat_id: int) -> None:
        """Close and drop ``chat_id``'s session (keeps the bound profile).

        The next :meth:`session`/:meth:`run` call rebuilds a fresh session on the
        same profile — useful for clearing conversation state without re-binding.
        """
        async with self._lock:
            sess = self._sessions.pop(chat_id, None)
            if self._state is not None:
                self._state.drop_session(chat_id, self.active_profile(chat_id))
        if sess is not None:
            await sess.close()
