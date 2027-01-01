"""LinkedInPublisher — the transport, rate limiting and publish result.

Split from publish.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from gtm_core.ssrf_guard import SSRFProhibitedError, validate_and_resolve_url

from .parse import content_hash
from .settings import _RATE_WINDOW_S, PublishSettings, _https_ok
from .validate import build_payload, validate_post, validate_schedule

__all__ = [
    "PublishResult",
    "Transport",
    "_httpx_transport",
    "LinkedInPublisher",
    "_extract_post_id",
]


# --------------------------------------------------------------------------- #
# Result
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PublishResult:
    """Typed outcome of a publish attempt — never fire-and-forget."""

    ok: bool
    status: str  # published | scheduled | queued | disabled | schedule_disabled | misconfigured | invalid | duplicate | rate_limited | error
    post_id: str | None = None
    error: str | None = None
    scheduled_at: str | None = None
    #: What this result PROVES about whether anything went out (F4): ``ok`` (accepted), ``not_sent``
    #: (a pre-send refusal or an explicit 4xx — nothing was sent) or ``unknown`` (a timeout, connection
    #: error or 5xx AFTER the request may have been written). ``None`` derives it from ``ok``, so every
    #: result constructed before this field existed keeps its meaning.
    sent_state: str | None = None

    def effective_sent_state(self) -> str:
        if self.sent_state is not None:
            return self.sent_state
        return "ok" if self.ok else "not_sent"

    def operator_line(self) -> str:
        """A short, secret-free line to show the operator in Telegram."""
        if self.ok:
            if self.status == "scheduled":
                pid = f" (id: {self.post_id})" if self.post_id else ""
                return (
                    f"🗓️ Scheduled for {self.scheduled_at}{pid}. It will post without further "
                    "review — cancel it in the scheduler if that changes."
                )
            if self.status == "queued":
                return "✅ Queued for LinkedIn — publishing in the background. Verify the post appears on LinkedIn within ~3 minutes."
            pid = f" (post id: {self.post_id})" if self.post_id else ""
            return f"✅ Published to LinkedIn{pid}."
        reasons = {
            "disabled": "🚫 Publishing is disabled (kill switch HERMES_PUBLISH_ENABLED=false).",
            "schedule_disabled": (
                "🚫 Scheduling is disabled (HERMES_SCHEDULE_ENABLED=false). Nothing was sent — "
                "the post was NOT published immediately instead."
            ),
            "misconfigured": "⚠️ Publish endpoint/secret not configured — nothing sent.",
            "invalid": f"⚠️ Not published — {self.error}.",
            "duplicate": "↩️ Already published (idempotent) — not sent again.",
            "rate_limited": "⏳ Rate limit reached — not sent. Try later.",
            "error": (
                f"⚠️ Publish status unknown — {self.error}. It may have gone out; check LinkedIn "
                "before trying again. Not retried."
                if self.sent_state == "unknown"
                else f"❌ Publish failed — {self.error}. Not retried."
            ),
        }
        return reasons.get(self.status, f"❌ Publish failed — {self.error}.")


# Transport: (url, headers, json, timeout) -> (status_code, body). Injectable for tests.
Transport = Callable[..., Awaitable[tuple[int, object]]]


async def _httpx_transport(
    url: str, *, headers: dict, json: dict, timeout: float
) -> tuple[int, object]:
    """Default transport: a single hardened httpx POST (imported lazily).

    ``follow_redirects=False`` is set explicitly (it is also httpx's default since
    0.20): a 3xx from a compromised/misconfigured endpoint must NOT re-send the
    body or the bearer header to a redirect target — it surfaces as a non-2xx
    error instead. Stated explicitly so the guarantee survives a client swap.
    """
    import httpx  # lazy — keeps module + unit tests import-light

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        resp = await client.post(url, headers=headers, json=json)
        try:
            body: object = resp.json()
        except Exception:  # noqa: BLE001 — non-JSON body is still a usable signal
            body = {"raw": resp.text[:500]}
        return resp.status_code, body


# --------------------------------------------------------------------------- #
# Publisher
# --------------------------------------------------------------------------- #


@dataclass
class LinkedInPublisher:
    """Stateful, process-lifetime publisher enforcing every guard.

    Idempotency + rate-limit state is in-memory (resets on container restart). That
    is acceptable: the human approval gate and the server-side account pin are the
    real controls, and a restart-induced re-publish would still require a fresh
    human approval. Construction is side-effect-free (no loop, no I/O), so the
    cockpit can build one at startup and tests can build many.
    """

    settings: PublishSettings
    transport: Transport = _httpx_transport
    _monotonic: Callable[[], float] = time.monotonic
    #: Wall clock, injectable so schedule validation is deterministic under test.
    #: Separate from ``_monotonic`` on purpose: the rate-limit window needs a clock
    #: that cannot jump, a send time needs one that maps to a real calendar moment.
    _now_utc: Callable[[], datetime] = lambda: datetime.now(UTC)  # noqa: E731
    _published: set[str] = field(default_factory=set)
    _window: list[float] = field(default_factory=list)

    def _prune_window(self, now: float) -> None:
        cutoff = now - _RATE_WINDOW_S
        self._window[:] = [t for t in self._window if t > cutoff]

    def _preflight(
        self, post: str, media: tuple[str, ...], scheduled_at: str | None
    ) -> PublishResult | None:
        s = self.settings
        # (1) Kill switch — closed unless explicitly enabled.
        if not s.enabled:
            return PublishResult(ok=False, status="disabled")
        # (1b) Scheduling kill switch — never falls back to publishing immediately.
        if scheduled_at and not s.schedule_enabled:
            return PublishResult(ok=False, status="schedule_disabled", scheduled_at=scheduled_at)
        # (2) Misconfiguration — never call a blank endpoint.
        if not s.url or not s.secret:
            return PublishResult(ok=False, status="misconfigured")
        # (3) Transport hardening — refuse non-https or private/prohibited destination IPs.
        if not _https_ok(s.url):
            return PublishResult(
                ok=False, status="invalid", error="publish URL is not a clean https url"
            )
        try:
            validate_and_resolve_url(s.url)
        except SSRFProhibitedError:
            return PublishResult(
                ok=False, status="invalid", error="publish URL resolves to a prohibited address"
            )
        # (4) Validation — untrusted post/media/time.
        reason = validate_post(post, media, s.max_chars)
        if reason:
            return PublishResult(ok=False, status="invalid", error=reason)
        if scheduled_at:
            reason = validate_schedule(scheduled_at, self._now_utc(), s.max_horizon_days)
            if reason:
                return PublishResult(ok=False, status="invalid", error=reason)
        return None

    async def publish(
        self,
        post: str,
        media_urls: tuple[str, ...] | list[str] = (),
        *,
        is_published: Callable[[str], bool] | None = None,
        scheduled_at: str | None = None,
    ) -> PublishResult:
        """Run all guards, then (if clear) POST exactly ``{post[, media_urls]}``.

        The duplicate/rate records are written SYNCHRONOUSLY before the ``await`` and
        rolled back on any non-2xx or transport error — so two concurrent approvals
        cannot both pass the duplicate check, yet a genuine failure frees the slot
        for a re-approval. There is no retry: a failure is surfaced, not hidden.

        ``is_published`` is an optional DURABLE idempotency predicate (the cockpit passes
        one backed by ``content/<profile>/history.jsonl`` via
        :meth:`agent.ledgers.Ledgers.published_content_hashes`). The in-memory ``_published``
        set only dedupes within a process lifetime; consulting the ledger makes
        "publish at most once" survive a restart/redeploy. It is checked but never written
        here — the cockpit records the durable ``published`` event after a success.
        """
        s = self.settings
        media = tuple(media_urls)

        # (1)–(4) Kill switches, misconfiguration, transport hardening, validation.
        guard = self._preflight(post, media, scheduled_at)
        if guard is not None:
            return guard

        # Idempotency is over CONTENT, not content+time (same bytes at two slots is a double-post).
        key = content_hash(post, media)

        # (5) Idempotency — in-memory within process; durable ledger predicate across restarts.
        if key in self._published or (is_published is not None and is_published(key)):
            return PublishResult(ok=False, status="duplicate")

        # (6) Rate limit — at most N/hour.
        now = self._monotonic()
        self._prune_window(now)
        if len(self._window) >= s.max_per_hour:
            return PublishResult(ok=False, status="rate_limited")

        # Optimistic record (synchronous — no await in between → race-free).
        self._published.add(key)
        self._window.append(now)

        payload = build_payload(post, media, scheduled_at)
        headers = {
            "Authorization": f"Bearer {s.secret}",
            "Content-Type": "application/json",
            "Idempotency-Key": key,  # stable across retries → server may dedupe too
        }
        try:
            status_code, body = await self.transport(
                s.url, headers=headers, json=payload, timeout=s.timeout_s
            )
        except Exception as exc:  # noqa: BLE001 — timeout/connect/etc.; surface, do not retry
            # UNKNOWN, not a plain failure (F4): the request may have been written before the timeout, so
            # the post may be live. Do NOT free the in-process slot either — a repeat must not re-post.
            return PublishResult(
                ok=False,
                status="error",
                error=f"{type(exc).__name__}",
                scheduled_at=scheduled_at,
                sent_state="unknown",
            )

        if 200 <= status_code < 300:
            # A scheduled request that was accepted is "scheduled" whatever the 2xx —
            # reporting it as "published" would tell the operator a post is live when
            # it is only booked, which is the one thing they must not be wrong about.
            # Otherwise 202 = async/queued (webhook responded before the provider did).
            if scheduled_at:
                st = "scheduled"
            else:
                st = "queued" if status_code == 202 else "published"
            return PublishResult(
                ok=True, status=st, post_id=_extract_post_id(body), scheduled_at=scheduled_at
            )

        # Non-2xx. An explicit 4xx proves the server refused it (nothing is live): free the slot. A 5xx or
        # a 408 does not — the server may have acted before failing — so it is UNKNOWN and keeps the slot.
        if 400 <= status_code < 500 and status_code != 408:
            self._rollback(key, now)
            return PublishResult(
                ok=False, status="error", error=f"HTTP {status_code}", sent_state="not_sent"
            )
        return PublishResult(
            ok=False, status="error", error=f"HTTP {status_code}", sent_state="unknown"
        )

    def _rollback(self, key: str, ts: float) -> None:
        """Undo the optimistic idempotency + rate-limit record after a failure."""
        self._published.discard(key)
        try:
            self._window.remove(ts)
        except ValueError:
            pass


def _extract_post_id(body: object) -> str | None:
    """Best-effort post-id pull from a JSON-ish response body (never raises)."""
    if not isinstance(body, dict):
        return None
    for k in ("post_id", "id", "postId"):
        v = body.get(k)
        if isinstance(v, (str, int)):
            return str(v)
    data = body.get("data")
    if isinstance(data, dict):
        return _extract_post_id(data)
    return None
