"""A scripted fake Smartlead for the adapter tests: one campaign (42) whose status a test sets, plus the
lists the adapter reads. No network. Every name, address and id is fictional (example.com).
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import quote, quote_plus

import httpx

from agent.mcp.sequencer.adapters.smartlead import SmartleadAdapter
from gtm_core.sequencer_vocab import is_error
from tests.support_sequencer import install_fake

KEY = "sl_canary/9f3a+7c1d=2b&z"
FORMS = (KEY, quote(KEY, safe=""), quote_plus(KEY))
run = asyncio.run
API = "/api/v1"
OPT_OUT = "Please unsubscribe me, remove me from your list."


def js(data, status=200, headers=None):
    return httpx.Response(status, json=data, headers=headers or {})


def mail(i: int) -> str:
    return f"person{i}@example.com"


def slots(days=(1, 2, 3, 4, 5)):
    window = [{"start": {"hour": 9, "minute": 0}, "end": {"hour": 17, "minute": 30}}]
    return [{"day": d, "slots": window if d in days else []} for d in range(7)]


def step_args(subject="Hello", body="<p>Hi</p>", days=1):
    variant = {"payload": {"subject": subject, "content": body}}
    return {
        "sequence_id": "42",
        "step_type": "Email",
        "absolute_days": days,
        "variants": [variant],
    }


def ok_payload(raw: str):
    assert not is_error(raw), raw
    return json.loads(raw)["payload"]


class Vendor:
    """The scripted vendor. ``override[(METHOD, path)]`` swaps in a handler for one route."""

    def __init__(self, status="DRAFTED"):
        self.status = status
        self.steps: list[dict] = []
        self.block: list[dict] = []
        self.inbox: list[dict] = []
        self.stats = [self.stat(1, "mia"), self.stat(2, "mia", unsub=True), self.stat(1, "raj")]
        self.stop = "REPLY_TO_AN_EMAIL"
        self.override: dict = {}
        self.next_id = 500

    @staticmethod
    def stat(step, who, unsub=False):
        return {
            "lead_name": who.title(),
            "lead_email": f"{who}@example.com",
            "sequence_number": step,
            "sent_time": f"2026-10-2{step}T10:00:00.000Z",
            "is_opened": False,
            "is_replied": who == "raj",
            "is_bounced": False,
            "unsub": unsub,
        }

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix(API)
        hook = self.override.get((req.method, path))
        if hook is not None:
            return hook(req)
        body = json.loads(req.content) if req.content else {}
        handler = {
            "/campaigns/create": self.create,
            "/campaigns": self.campaigns,
            "/campaigns/42": self.campaign,
            "/campaigns/42/sequences": self.sequences,
            "/campaigns/42/email-accounts": self.campaign_accounts,
            "/campaigns/42/leads": self.leads,
            "/campaigns/42/analytics": self.analytics,
            "/campaigns/42/statistics": self.statistics,
            "/leads/get-domain-block-list": self.block_page,
            "/leads/add-domain-block-list": self.block_add,
            "/master-inbox/inbox-replies": self.inbox_page,
            "/master-inbox/9001": self.thread,
            "/leads/fetch-categories": self.categories,
            "/email-accounts": self.accounts,
        }.get(path)
        if handler is not None:
            return handler(req, body)
        ok = path in {"/campaigns/42/schedule", "/campaigns/42/settings"}
        return js({"ok": True}) if ok else js({"error": "no such route"}, 404)

    def create(self, req, body):
        return js({"ok": True, "id": 42, "name": body["name"], "created_at": "2026-10-30"})

    def campaigns(self, req, body):
        return js(
            [
                {"id": 42, "name": "Acme test", "status": self.status},
                {"id": 43, "name": "Other", "status": "ACTIVE"},
            ]
        )

    def campaign(self, req, body):
        return js(
            {
                "id": 42,
                "name": "Acme test",
                "status": self.status,
                "stop_lead_settings": self.stop,
                "unsubscribe_text": "Unsubscribe",
            }
        )

    def sequences(self, req, body):
        if req.method == "POST":
            held = []
            for s in body["sequences"]:
                self.next_id += 1
                held.append(self.read_step(s["id"] or self.next_id, s))
            self.steps = held
            return js({"ok": True, "data": held})
        return js({"success": True, "data": self.steps})

    @staticmethod
    def read_step(sid, s):
        variant = {
            "id": sid * 10,
            "variant_name": "Variant A",
            "subject": s["subject"],
            "email_body": s["email_body"],
        }
        return {
            "id": sid,
            "seq_number": s["seq_number"],
            "subject": s["subject"],
            "email_body": s["email_body"],
            "seq_delay_details": s["seq_delay_details"],
            "sequence_variants": [variant],
        }

    def campaign_accounts(self, req, body):
        if req.method == "GET":
            return js([{"id": 7, "from_email": "sales@example.com"}])
        return js({"ok": True})

    def leads(self, req, body):
        return js({"ok": True, "added_count": len(body["lead_list"]), "skipped_count": 0})

    def analytics(self, req, body):
        return js(
            {
                "id": 42,
                "name": "Acme test",
                "sent_count": "120",
                "unique_sent_count": "100",
                "total_count": "150",
                "bounce_count": "6",
                "reply_count": "9",
                "unsubscribed_count": "2",
            }
        )

    def statistics(self, req, body):
        q = req.url.params
        rows = [r for r in self.stats if q.get("email_status") != "unsubscribed" or r["unsub"]]
        off, lim = int(q["offset"]), int(q["limit"])
        return js({"data": rows[off : off + lim], "total_stats": str(len(rows))})

    def block_page(self, req, body):
        off, lim = int(req.url.params["offset"]), int(req.url.params["limit"])
        return js(self.block[off : off + lim])

    def block_add(self, req, body):
        for value in body["domain_block_list"]:
            self.block.append({"id": len(self.block) + 1, "email_or_domain": value})
        return js({"success": True, "message": "added"})

    def inbox_page(self, req, body):
        off, lim = body["offset"], body["limit"]
        return js({"messages": self.inbox[off : off + lim], "total_count": len(self.inbox)})

    def thread(self, req, body):
        outbound = {
            "id": "m1",
            "direction": "outbound",
            "sent_at": "2026-10-20T10:00:00Z",
            "body": "Hi Mia, an unsubscribe link is below.",
        }
        inbound = {
            "id": "m2",
            "direction": "inbound",
            "received_at": "2026-10-21T10:00:00Z",
            "body": OPT_OUT,
        }
        return js(
            {
                "campaign_lead_map_id": "9001",
                "lead": {"id": 77, "email": "mia@example.com"},
                "email_account": {"email": "sales@example.com"},
                "message_history": [outbound, inbound],
            }
        )

    def categories(self, req, body):
        return js([{"id": 1, "name": "Do Not Contact", "sentiment_type": "negative"}])

    def accounts(self, req, body):
        return js(
            [
                {
                    "id": 7,
                    "from_email": "sales@example.com",
                    "password": "smtp-secret-pw",
                    "imap_password": "imap-secret-pw",
                    "is_smtp_success": True,
                    "is_imap_success": True,
                }
            ]
        )


def setup(monkeypatch, status="DRAFTED", key=KEY):
    vendor = Vendor(status)
    return SmartleadAdapter(api_key=key), vendor, install_fake(monkeypatch, vendor)


def boom(message):
    """A handler that raises, with ``message`` (which may carry the request URL) in the exception text."""

    def handler(req):
        raise httpx.ConnectError(f"{message} {req.url}")

    return handler
