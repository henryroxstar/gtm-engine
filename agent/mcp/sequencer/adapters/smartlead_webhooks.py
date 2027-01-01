"""Smartlead webhook registration: create only. Python only, never a brain tool.

Facts (api.smartlead.ai, read 2026-10-30): ``POST /webhook/create`` takes ``webhook_url``,
``association_type`` and ``event_type_map`` (``{"EMAIL_REPLY": true}``). Smartlead documents **no custom
header and no signing secret**, so the secret rides in the webhook address as ``?secret=`` and this method
refuses an address that does not carry it (an unauthenticated hook is worse than none). Smartlead documents
no account-level LIST (only a per-campaign one), so ``CAN_LIST_WEBHOOKS`` is ``False`` and the ledger alone
says which hooks exist.

``association_type: "user"`` is account-level. Smartlead says a User-level webhook takes priority over
Client- and Campaign-level ones, so a customer who already runs per-campaign hooks for another tool stops
getting them to that tool. That is the vendor's rule and an open question for the live run (L8).

A hook the vendor stops is re-enabled by a person in Smartlead's UI. ``/webhook/update``, ``/webhook/delete``
and every campaign-level webhook route stay on the deny list.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

from agent.mcp.sequencer.adapter import err, not_supported
from agent.mcp.sequencer.adapters import hook_common as h
from agent.mcp.sequencer.adapters.smartlead_common import tool

#: Our kind -> the event name Smartlead subscribes to. Held equal to the backend's by a test.
HOOK_EVENTS: dict[str, str] = {
    "reply": "EMAIL_REPLY",
    "unsubscribe": "LEAD_UNSUBSCRIBED",
    "bounce": "EMAIL_BOUNCE",
}


def _carries_secret(target_url: str, secret: str) -> bool:
    values = parse_qs(urlsplit(target_url).query).get(h.SECRET_QUERY_PARAM, [])
    return values == [secret]


class WebhooksMixin:
    CAN_LIST_WEBHOOKS = False

    @tool
    async def webhooks_list(self) -> list[dict] | str:
        """Smartlead has no account-level list; the executor reads the ledger instead."""
        return not_supported(self, "listing account-level webhooks")  # type: ignore[arg-type]

    @tool
    async def webhook_create(self, kind: str, target_url: str, secret: str) -> str:
        """The ONE create request (``gated=True``, never retried). Returns the vendor's id and our kind only."""
        problem = h.check_create_args(kind, target_url, secret, HOOK_EVENTS)
        if problem is not None:
            return err(problem)
        if not _carries_secret(target_url, secret):
            return err("the Smartlead webhook address must carry the secret as ?secret=")
        body = {
            "name": f"GTM Engine {kind}",
            "webhook_url": target_url,
            "association_type": "user",
            "event_type_map": {HOOK_EVENTS[kind]: True},
        }
        data, failure = await self.request(  # type: ignore[attr-defined]
            "POST", "/webhook/create", json_body=body, gated=True
        )
        if failure is not None:
            return h.scrubbed(failure, secret)
        if not isinstance(data, dict) or data.get("ok") is False or data.get("error"):
            return err("request failed: the vendor reported a failure in a 200 response")
        return h.created(kind, _hook_id(data.get("id")))


def _hook_id(value: Any) -> str | None:
    """The id as text. A 2xx without one is still a created hook: with no list to adopt it from, recording
    it (with no id) is what stops a second registration."""
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    text = str(value).strip()
    return text if text.isdigit() and len(text) <= 18 else None
