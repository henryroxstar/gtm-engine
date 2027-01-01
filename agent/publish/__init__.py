"""LinkedIn publish — the ONLY outbound-posting capability in Hermes.

Architecture (locked; do not widen):
  - Hermes NEVER holds the PostForMe API key and NEVER calls PostForMe directly.
  - Hermes POSTs to ONE dedicated n8n webhook that is **write-only** and has the
    target LinkedIn account **pinned server-side**. The request body Hermes sends
    is EXACTLY ``{"post": <text>, "media_urls": [<https url>, ...]}`` — it carries
    NO account id, NO route selector, NO user id, NO PostForMe field. The server
    chooses the destination; the agent cannot. There is no code path here that can
    add a destination field — :func:`build_payload` is the single payload builder
    and it has no parameter for one. That absence IS the security boundary: even a
    fully prompt-injected agent can only cause one effect — text posted to the one
    pinned account.

Where the secret lives:
  - ``HERMES_PUBLISH_URL`` / ``HERMES_PUBLISH_SECRET`` are read from the env
    (Doppler-injected) by :meth:`PublishSettings.from_env` and held ONLY by the
    cockpit's publisher instance. They are deliberately NOT threaded through
    :class:`agent.config.Config` (which feeds the SDK options builder), keeping the
    publish secret out of the brain's config object. The secret travels only in the
    ``Authorization: Bearer`` header and is never logged, never echoed into chat,
    never written to history/transcript files.
  - This module NEVER accepts or stores a PostForMe API key or a general n8n
    secret. Least privilege: the only secret it knows is the dedicated Hermes one.

Guards (all enforced before any byte leaves the process):
  1. Kill switch  — ``HERMES_PUBLISH_ENABLED`` must be truthy, else no call.
  2. Misconfig    — URL + secret must be present, else no call.
  3. Transport    — URL must be ``https://``; 10s timeout; bearer auth; NO retry.
  4. Validation   — post non-empty & within length; every media url ``https://``.
  5. Idempotency  — a given content hash publishes at most once (optimistic record
                    + rollback on failure ⇒ a double-click cannot double-post).
  6. Rate limit   — at most N publishes/hour (defense in depth).
  7. Result       — never fire-and-forget: the response is captured and a typed
                    :class:`PublishResult` (ok / status / post_id / error) returns.

Pure stdlib + a lazily-imported ``httpx`` (only inside the default transport, so
the module imports — and the unit tests run — without httpx present). No
``datetime.now``/``random`` at import time.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``publish.py`` monolith became this
package; every name it exposed is re-exported here, so ``from agent.publish import X``
and ``agent.publish.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import os as os
import re as re
import time as time
from collections.abc import Awaitable as Awaitable
from collections.abc import Callable as Callable
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from datetime import UTC as UTC
from datetime import datetime as datetime
from datetime import timedelta as timedelta
from pathlib import Path as Path
from urllib.parse import urlparse as urlparse

from gtm_core.publish_hash import approval_hash as _approval_hash
from gtm_core.publish_hash import content_hash as _content_hash
from gtm_core.ssrf_guard import SSRFProhibitedError as SSRFProhibitedError
from gtm_core.ssrf_guard import validate_and_resolve_url as validate_and_resolve_url

from .parse import _IDENTITY_RE as _IDENTITY_RE
from .parse import _MEDIA_RE as _MEDIA_RE
from .parse import _POST_RE as _POST_RE
from .parse import _PUBLISH_GATE as _PUBLISH_GATE
from .parse import _SCHEDULE_RE as _SCHEDULE_RE
from .parse import approval_hash as approval_hash
from .parse import content_hash as content_hash
from .parse import parse_publish_block as parse_publish_block
from .publisher import LinkedInPublisher as LinkedInPublisher
from .publisher import PublishResult as PublishResult
from .publisher import Transport as Transport
from .publisher import _extract_post_id as _extract_post_id
from .publisher import _httpx_transport as _httpx_transport
from .settings import _ALLOWED_PAYLOAD_KEYS as _ALLOWED_PAYLOAD_KEYS
from .settings import _CONTROL_SENTINEL_RE as _CONTROL_SENTINEL_RE
from .settings import _DEFAULT_MAX_CHARS as _DEFAULT_MAX_CHARS
from .settings import _DEFAULT_MAX_HORIZON_DAYS as _DEFAULT_MAX_HORIZON_DAYS
from .settings import _DEFAULT_MAX_PER_HOUR as _DEFAULT_MAX_PER_HOUR
from .settings import _DEFAULT_TIMEOUT_S as _DEFAULT_TIMEOUT_S
from .settings import _FORBIDDEN_PAYLOAD_KEYS as _FORBIDDEN_PAYLOAD_KEYS
from .settings import _RATE_WINDOW_S as _RATE_WINDOW_S
from .settings import _SCHEDULE_SKEW_S as _SCHEDULE_SKEW_S
from .settings import PublishDraft as PublishDraft
from .settings import PublishSettings as PublishSettings
from .settings import _https_ok as _https_ok
from .settings import _truthy as _truthy
from .validate import build_payload as build_payload
from .validate import candidate_disclosure_lines as candidate_disclosure_lines
from .validate import validate_disclosure as validate_disclosure
from .validate import validate_post as validate_post
from .validate import validate_schedule as validate_schedule
