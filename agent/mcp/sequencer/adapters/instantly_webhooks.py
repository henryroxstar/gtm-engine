"""Instantly webhook registration: list, create, read one, test. Python only, never a brain tool.

Facts (OpenAPI 2.0.0, read 2026-10-30): ``POST /webhooks`` takes ``target_hook_url``, ``event_type``,
optional ``campaign`` (omitted here: one account-level hook per event type), ``name`` and ``headers`` (the
only way to carry a secret: Instantly signs nothing). The reply is the Webhook object; ``status`` is
``1`` active or ``-1`` disabled after delivery failures. Webhooks need a paid plan above Growth: a plan
without them answers 402 or 403, which the executor maps to "webhooks: not on your plan".

Re-enabling a disabled hook is ``POST /webhooks/{id}/resume``, which is on the deny list. A person does it
in Instantly's own UI.
"""

from __future__ import annotations

from typing import Any

from agent.mcp.sequencer.adapter import err
from agent.mcp.sequencer.adapters import hook_common as h
from agent.mcp.sequencer.adapters.instantly_common import fetch_all, is_int, is_uuid, ok

#: Our kind -> the event name Instantly subscribes to. Held equal to the backend's by a test.
HOOK_EVENTS: dict[str, str] = {
    "reply": "reply_received",
    "unsubscribe": "lead_unsubscribed",
    "bounce": "email_bounced",
}


def _enabled(status: Any) -> bool | None:
    """``1`` is active, ``-1`` is the vendor's "disabled after failures". Exact type; anything else is unknown."""
    if is_int(status) and status == 1:
        return True
    if is_int(status) and status == -1:
        return False
    return None


def _normalise(item: Any) -> dict | None:
    if not isinstance(item, dict) or not is_uuid(item.get("id")):
        return None
    url = item.get("target_hook_url")
    if not isinstance(url, str):
        return None
    return {
        "id": item["id"],
        "event_type": h.kind_of(HOOK_EVENTS, item.get("event_type")),
        "target_url": url,
        "enabled": _enabled(item.get("status")),
    }


class WebhooksMixin:
    #: The executor lists before it creates; a vendor that cannot list sets this ``False``.
    CAN_LIST_WEBHOOKS = True

    async def webhooks_list(self) -> list[dict] | str:
        """Every webhook, normalised to ``{id, event_type, target_url, enabled}``, or an error string. A list
        that cannot be proven complete is an error: the planner must never create beside a hook it missed."""
        items, failure = await fetch_all(self, "GET", "/webhooks")  # type: ignore[arg-type]
        if failure is not None:
            return failure
        out = [_normalise(i) for i in items or []]
        if None in out:
            return h.bad_reply("the webhook list")
        return out  # type: ignore[return-value]

    async def webhook_create(self, kind: str, target_url: str, secret: str) -> str:
        """The ONE create request (``gated=True``, never retried). The secret rides in a custom header."""
        problem = h.check_create_args(kind, target_url, secret, HOOK_EVENTS)
        if problem is not None:
            return err(problem)
        body = {
            "name": f"GTM Engine {kind}",
            "target_hook_url": target_url,
            "event_type": HOOK_EVENTS[kind],
            "headers": {h.SECRET_HEADER: secret},
        }
        data, failure = await self.request("POST", "/webhooks", json_body=body, gated=True)  # type: ignore[attr-defined]
        if failure is not None:
            return h.scrubbed(failure, secret)
        hook_id = data.get("id") if isinstance(data, dict) else None
        if not is_uuid(hook_id):
            # The hook may exist: the next listing adopts it. Never register a second one blind.
            return err("request failed: the reply did not carry a webhook id")
        return h.created(kind, hook_id)

    async def webhook_get(self, hook_id: str) -> dict | str:
        """One hook, normalised, or an error string. Reads ``status`` for the health check."""
        if not is_uuid(hook_id):
            return err("hook_id is not a valid Instantly webhook id")
        data, failure = await self.request("GET", f"/webhooks/{hook_id}")  # type: ignore[attr-defined]
        if failure is not None:
            return failure
        return _normalise(data) or h.bad_reply("the webhook read")

    async def webhook_test(self, hook_id: str) -> str:
        """Ask Instantly to send our endpoint a test event ("Send test event" in the setup panel)."""
        if not is_uuid(hook_id):
            return err("hook_id is not a valid Instantly webhook id")
        data, failure = await self.request(  # type: ignore[attr-defined]
            "POST", f"/webhooks/{hook_id}/test", json_body={}, gated=True
        )
        return failure if failure is not None else ok({"tested": True})
