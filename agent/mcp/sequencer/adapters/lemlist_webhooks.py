"""lemlist webhook registration: list and create. Python only, never a brain tool.

Facts (developer.lemlist.com, read 2026-10-30): ``POST /hooks`` takes ``targetUrl``, an optional ``type``
(the event) and an optional ``secret`` that lemlist stores encrypted, never returns, and echoes back in the
BODY of every call (lemlist signs nothing). ``campaignId`` is a query parameter and is never sent, so a hook
is account-level, one per event type. A ``targetUrl`` can be registered once (409), so the planner gives
each kind its own address. The workspace cap is 200 hooks, **disabled ones included** (``GET /hooks`` keeps
returning a hook carrying ``disabled: true`` after delivery failures). ``GET /hooks`` is a bare array with
no pagination. ``DELETE /hooks/{id}`` stays denied: removing a hook is a person's act in lemlist.
"""

from __future__ import annotations

from typing import Any

from agent.mcp.sequencer.adapter import err
from agent.mcp.sequencer.adapters import hook_common as h

#: Our kind -> the event name lemlist subscribes to. Held equal to the backend's by a test.
HOOK_EVENTS: dict[str, str] = {
    "reply": "emailsReplied",
    "unsubscribe": "entityUnsubscribed",
    "bounce": "emailsBounced",
}


def _normalise(item: Any) -> dict | None:
    if not isinstance(item, dict) or not isinstance(item.get("_id"), str) or not item["_id"]:
        return None
    url = item.get("targetUrl")
    if not isinstance(url, str):
        return None
    disabled = item.get("disabled")
    return {
        "id": item["_id"],
        "event_type": h.kind_of(HOOK_EVENTS, item.get("type")),
        "target_url": url,
        # a hook only carries `disabled` once lemlist has switched it off
        "enabled": disabled is not True,
    }


class WebhooksMixin:
    CAN_LIST_WEBHOOKS = True

    async def webhooks_list(self) -> list[dict] | str:
        """Every hook on the team (campaign hooks and disabled ones included, they count toward the cap),
        normalised to ``{id, event_type, target_url, enabled}``, or an error string."""
        data, failure = await self.request("GET", "/hooks")  # type: ignore[attr-defined]
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return h.bad_reply("the hook list")
        out = [_normalise(i) for i in data]
        if None in out:
            return h.bad_reply("the hook list")
        return out  # type: ignore[return-value]

    async def webhook_create(self, kind: str, target_url: str, secret: str) -> str:
        """The ONE create request (``gated=True``, never retried). The secret rides in the body."""
        problem = h.check_create_args(kind, target_url, secret, HOOK_EVENTS)
        if problem is not None:
            return err(problem)
        body = {"targetUrl": target_url, "type": HOOK_EVENTS[kind], "secret": secret}
        data, failure = await self.request("POST", "/hooks", json_body=body, gated=True)  # type: ignore[attr-defined]
        if failure is not None:
            return h.scrubbed(failure, secret)
        hook_id = data.get("_id") if isinstance(data, dict) else None
        if not isinstance(hook_id, str) or not hook_id:
            # The hook may exist: the next listing adopts it. Never register a second one blind.
            return err("request failed: the reply did not carry a hook id")
        return h.created(kind, hook_id)
