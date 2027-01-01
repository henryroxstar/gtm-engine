"""Publish settings/draft models, payload-key allow/deny lists and rate defaults.

Split from publish.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlparse

__all__ = [
    "_ALLOWED_PAYLOAD_KEYS",
    "_FORBIDDEN_PAYLOAD_KEYS",
    "_DEFAULT_TIMEOUT_S",
    "_DEFAULT_MAX_PER_HOUR",
    "_DEFAULT_MAX_CHARS",
    "_RATE_WINDOW_S",
    "_DEFAULT_MAX_HORIZON_DAYS",
    "_SCHEDULE_SKEW_S",
    "_CONTROL_SENTINEL_RE",
    "_truthy",
    "_https_ok",
    "PublishSettings",
    "PublishDraft",
]


# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

#: The ONLY keys that may ever appear in the outbound body. Asserted by tests so a
#: future edit that smuggles in an account/route/user field fails CI loudly.
#:
#: ``scheduled_at`` is a TIME, not a destination — it says *when*, never *where*. The
#: server still chooses the account and the provider; which scheduler ultimately
#: receives the post is deliberately not knowable from this process.
_ALLOWED_PAYLOAD_KEYS = frozenset({"post", "media_urls", "scheduled_at"})

#: Field names that MUST NEVER appear in the payload (account/route selectors). The
#: server pins the account; if any of these leak in, that is the vulnerability.
#:
#: The ``channel*``/``profile*`` names were added when scheduling landed: a scheduler
#: names its destinations ``channelId``/``profileIds``, vocabulary the original
#: LinkedIn-only list did not cover. Scheduling is the feature most likely to tempt
#: someone into "just pass the channel through", so the words are denied by name.
_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "account",
        "account_id",
        "social_account",
        "social_account_id",
        "social_accounts",
        "route",
        "user_id",
        "userId",
        "uid",
        "destination",
        "target",
        "platform",
        "channel",
        "channel_id",
        "channelId",
        "channel_ids",
        "channelIds",
        "profile_id",
        "profileId",
        "profile_ids",
        "profileIds",
    }
)

_DEFAULT_TIMEOUT_S = 10.0

_DEFAULT_MAX_PER_HOUR = 5

_DEFAULT_MAX_CHARS = 3000  # LinkedIn post hard cap ≈ 3000.

_RATE_WINDOW_S = 3600.0

#: How far ahead a post may be scheduled. A bound exists so a malformed or injected
#: timestamp cannot park a post years out where no one will review it again.
_DEFAULT_MAX_HORIZON_DAYS = 90

#: Tolerance for "the future" — clock skew between this process and the scheduler.
_SCHEDULE_SKEW_S = 60.0

# Control sentinels the cockpit uses to delimit a publish draft. Any of these
# appearing INSIDE post text are stripped before hashing/sending so scraped
# content cannot forge or nest a gate block.
_CONTROL_SENTINEL_RE = re.compile(r"⟦/?(?:GATE:publish|POST|MEDIA|SCHEDULE|IDENTITY)⟧")


def _truthy(raw: str | None) -> bool:
    """Strict opt-in parse: only ``true``/``1``/``yes``/``on`` (any case) enable."""
    return (raw or "").strip().lower() in {"true", "1", "yes", "on"}


def _https_ok(url: str | None) -> bool:
    """True iff ``url`` is a clean ``https://`` URL with no embedded credentials.

    Stricter than a bare ``startswith`` so the guard is consistent and audit-clean:
      - tolerant of stray whitespace (stripped before checking);
      - scheme compared case-insensitively (``Https://`` is still rejected as
        non-canonical, never silently accepted — fail closed);
      - rejects ``user:pass@host`` URLs so a misconfigured endpoint can't smuggle
        credentials that might leak via a crash dump (auth is bearer-only).
    """
    u = (url or "").strip()
    if not u.lower().startswith("https://"):
        return False
    try:
        parsed = urlparse(u)
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False  # require exact lowercase scheme + a real host
    if parsed.username or parsed.password:
        return False  # no embedded credentials — bearer header only
    return True


# --------------------------------------------------------------------------- #
# Settings (env-sourced; secret stays here, not in agent.config.Config)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PublishSettings:
    """Immutable publish configuration, read once from the environment.

    ``enabled`` defaults to **False** (the kill switch is closed unless a human
    explicitly opens it). A missing URL or secret leaves the capability inert —
    :meth:`LinkedInPublisher.publish` returns ``misconfigured`` and makes no call.
    """

    url: str | None = None
    secret: str | None = None
    enabled: bool = False
    timeout_s: float = _DEFAULT_TIMEOUT_S
    max_per_hour: int = _DEFAULT_MAX_PER_HOUR
    max_chars: int = _DEFAULT_MAX_CHARS
    #: Scheduling gets its OWN opt-in, on top of ``enabled``. Enabling immediate
    #: publish is a human saying "send this, now, while I am here"; it is not consent
    #: for posts to fire days later with nobody watching. Closed by default, and a
    #: scheduled draft with this shut is rejected rather than quietly posted now.
    schedule_enabled: bool = False
    max_horizon_days: int = _DEFAULT_MAX_HORIZON_DAYS

    @classmethod
    def from_env(cls) -> PublishSettings:
        """Build settings from ``HERMES_PUBLISH_*`` env vars (Doppler-injected)."""

        def _int(name: str, default: int) -> int:
            try:
                return int(os.getenv(name, "").strip() or default)
            except ValueError:
                return default

        return cls(
            url=(os.getenv("HERMES_PUBLISH_URL") or "").strip() or None,
            secret=os.getenv("HERMES_PUBLISH_SECRET") or None,
            enabled=_truthy(os.getenv("HERMES_PUBLISH_ENABLED")),
            timeout_s=_DEFAULT_TIMEOUT_S,
            max_per_hour=_int("HERMES_PUBLISH_MAX_PER_HOUR", _DEFAULT_MAX_PER_HOUR),
            max_chars=_int("HERMES_PUBLISH_MAX_CHARS", _DEFAULT_MAX_CHARS),
            schedule_enabled=_truthy(os.getenv("HERMES_SCHEDULE_ENABLED")),
            max_horizon_days=_int("HERMES_SCHEDULE_MAX_HORIZON_DAYS", _DEFAULT_MAX_HORIZON_DAYS),
        )


# --------------------------------------------------------------------------- #
# Draft parsing + content hashing (pure; shared by the cockpit and tests)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PublishDraft:
    """A parsed publish request: the exact post text + optional https media urls.

    ``scheduled_at`` is the optional requested send time (raw, as the brain wrote it —
    validated later by :func:`validate_schedule`, never trusted here).

    ``identity_used`` names which render-identity handles produced the asset this post
    is about (any of ``"soul"``, ``"element"``, ``"voice"``; ``()`` means none) — Phase
    12's disclosure signal, checked by :func:`validate_disclosure`. A trained Soul and a
    cloned voice can legitimately co-occur on the same asset, which is why this is a
    tuple rather than a single enum.
    """

    post: str
    media_urls: tuple[str, ...] = ()
    scheduled_at: str | None = None
    identity_used: tuple[str, ...] = ()
