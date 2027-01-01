"""Webhook registration helpers shared by the three adapters (Instantly, Smartlead, lemlist).

Webhook registration is a **Python-only** side of an adapter, like ``enroll``: ``webhooks_list`` and
``webhook_create`` are not brain tools and are not in ``TOOL_METHODS``. The planner and executor that call
them live in the webhook services.

Three rules every vendor's create method follows, so they are stated once here:

* **One hook per event type per workspace, never per campaign.** No create method takes a campaign id.
* **One request, never retried** (``gated=True``): a retry after a timeout that actually succeeded would
  register a second hook, and Smartlead cannot list hooks to find the duplicate.
* **The secret is passed in and never comes back out.** A create returns only the vendor's hook id and our
  own event kind: never the target URL (Smartlead's carries the secret), never a header, never a vendor
  body. A failure is an ``[sequencer-error]`` string that carries a status code or an exception type.

The event names each adapter subscribes to are that adapter's own small table (``HOOK_EVENTS``). A contract
test holds each table equal to the corresponding vendor map hook events.

Nothing here builds an HTTP call: every request goes through ``adapter.request``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from agent.mcp.sequencer.adapter import err, redact

#: The three event kinds the engine registers for. Typed here (not imported from the backend).
KINDS: tuple[str, ...] = ("reply", "unsubscribe", "bounce")

#: The header Instantly is told to send the secret in. The receiver reads the same name;
#: a test holds the two equal.
SECRET_HEADER = "x-gtm-webhook-secret"  # nosec B105 -- a header NAME, not a secret

#: The query parameter a vendor without custom headers (Smartlead) carries the secret in.
SECRET_QUERY_PARAM = "secret"  # nosec B105 -- a parameter NAME, not a secret

_SECRET = re.compile(r"[\x21-\x7e]{8,256}")
_HTTP = re.compile(r"\bHTTP (\d{3})\b")
_MAX_URL = 2048


def check_create_args(
    kind: Any, target_url: Any, secret: Any, events: Mapping[str, str]
) -> str | None:
    """The reason a registration request cannot be built, or ``None``. Checked before any request."""
    if not isinstance(kind, str) or kind not in events:
        return "kind must be one of reply, unsubscribe or bounce"
    if (
        not isinstance(target_url, str)
        or not target_url.startswith("https://")
        or len(target_url) > _MAX_URL
        or any(ch.isspace() or ord(ch) < 0x21 for ch in target_url)
    ):
        return "target_url must be an https address"
    if not isinstance(secret, str) or not _SECRET.fullmatch(secret):
        return "the webhook secret must be 8 to 256 printable characters with no spaces"
    return None


def kind_of(events: Mapping[str, str], vendor_event: Any) -> str | None:
    """Our kind for a vendor event name (exact, casefolded), or ``None`` for an event that is not ours."""
    if not isinstance(vendor_event, str):
        return None
    wanted = vendor_event.strip().casefold()
    return next((k for k, name in events.items() if name.casefold() == wanted), None)


def created(kind: str, hook_id: str | None) -> str:
    """The success envelope of a create: our kind and the vendor's hook id, nothing else."""
    return json.dumps(
        {"message": "OK", "payload": {"id": hook_id, "event_type": kind}}, ensure_ascii=False
    )


def http_status(failure: str) -> int | None:
    """The status in a ``[sequencer-error] HTTP 402`` string, else ``None``."""
    hit = _HTTP.search(failure)
    return int(hit.group(1)) if hit else None


def scrubbed(text: str, secret: str) -> str:
    """``text`` with the webhook secret taken out in every form (the API key is the adapter's own job)."""
    return redact(text, [secret]) if isinstance(secret, str) else text


def bad_reply(what: str) -> str:
    return err(f"unexpected response shape from {what}")
