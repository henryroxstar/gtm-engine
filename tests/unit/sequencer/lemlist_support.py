"""Shared fake lemlist for the lemlist adapter tests: a scripted vendor behind httpx's MockTransport.

All names, addresses and ids are fictional (example.com).
"""

# ruff: noqa: F401
from __future__ import annotations

import asyncio
import base64
import json
import re

import httpx
import pytest

from agent.mcp.sequencer import adapter as adapter_mod
from agent.mcp.sequencer.adapter import CampaignState, route_verdict
from agent.mcp.sequencer.adapters import get_adapter_class
from agent.mcp.sequencer.adapters import lemlist_common as c
from agent.mcp.sequencer.adapters.lemlist import LemlistAdapter
from gtm_core.sequencer_stats_read import figures, sequence_rows
from tests.support_sequencer import Recorder, install_fake

KEY = "lemKEY-canary-9f3a7c1d2b"  # gitleaks:allow - fictional canary fixture
B64 = base64.b64encode(f":{KEY}".encode()).decode()
UNSUB = c.UNSUBSCRIBE_FOOTER
SIG = c.SIGNATURE_BLOCK
SIGNATURE = "<p>Sam Example<br>Acme Example<br>12 Example Street, London N1 1AA</p>"
MISSING = object()
run = asyncio.run


def adapter() -> LemlistAdapter:
    return LemlistAdapter(api_key=KEY)


def camp(status="draft", **kw):
    """``GET /campaigns/{id}`` as documented 2026-12-24: no ``autoReview``, ``sequenceId`` or reply rule."""
    return {"_id": "cam_1", "name": "Acme test", "status": status, "senders": [], **kw}


def camp_settings(auto=False, progress="stop", **kw):
    """``GET /campaigns/{id}/settings`` as documented 2026-12-24, trimmed to what the adapter reads."""
    return {
        "campaignId": "cam_1",
        "general": {"sequenceId": "seq_1", "addUnsubscribeLink": True},
        "automation": {} if auto is MISSING else {"autoReview": auto},
        "onReplied": {} if progress is MISSING else {"campaignProgress": progress},
        **kw,
    }


def step(sid="stp_1", delay=0, index=0, **kw):
    return {
        "_id": sid,
        "type": "email",
        "delay": delay,
        "index": index,
        "subject": "Hi",
        "message": "Body" + SIG + UNSUB,
    } | kw


def signature(html=SIGNATURE, uid="usr_1"):
    """``GET /users/{userId}/signature`` as documented; an unset signature is an empty string."""
    plain = re.sub(r"<[^>]+>", " ", html).strip()
    return {"data": {"userId": uid, "signature": html, "plainTextSignature": plain}}


SEQ = {"seq_1": {"_id": "seq_1", "steps": [step()]}}
SENDERS = {
    "data": {
        "senders": [
            {
                "userId": "usr_1",
                "name": "Sam Example",
                "email": "sam@example.com",
                "channels": [
                    {
                        "type": "email",
                        "id": "mbx_1",
                        "label": "sam@example.com",
                        "esp": "google",
                        "inPool": True,
                    },
                    {"type": "linkedin", "id": "usr_1"},
                ],
            }
        ]
    }
}
STATS = {
    "nbLeads": 10,
    "nbLeadsReached": 8,
    "nbLeadsUnsubscribed": 1,
    "messagesSent": 20,
    "delivered": 18,
    "replied": 2,
    "messagesBounced": 2,
}
REPLY = {
    "_id": "act_1",
    "type": "emailsReplied",
    "contactId": "ctc_1",
    "leadEmail": "pat@example.com",
    "campaignId": "cam_1",
    "createdAt": "2026-10-01T10:00:00Z",
    "sequenceStep": 1,
}
INBOX = {
    "data": [
        {
            "_id": "m1",
            "sender": "pat@example.com",
            "recipient": "sam@example.com",
            "body": "Please stop emailing me",
            "sentAt": "2026-10-01T10:00:00Z",
        }
    ],
    "pagination": {"nextPage": None},
}


def world(status="draft", auto=False):
    """A fake lemlist. ``st`` is mutable so the pause route can change what the next read says."""
    st = {"status": status, "auto": auto}

    def pause(_r):
        st["status"] = "paused"
        return httpx.Response(200, json={"_id": "cam_1", "state": "paused"})

    routes = {
        ("GET", "/campaigns"): [camp("running"), camp("draft") | {"_id": "cam_2", "name": "Other"}],
        ("GET", "/campaigns/cam_1"): lambda _r: httpx.Response(200, json=camp(st["status"])),
        ("GET", "/campaigns/cam_1/settings"): lambda _r: httpx.Response(
            200, json=camp_settings(st["auto"])
        ),
        ("POST", "/campaigns"): {"_id": "cam_1", "sequenceId": "seq_1", "state": "running"},
        ("PATCH", "/campaigns/cam_1"): {"stopOnEmailReplied": True},
        ("POST", "/campaigns/cam_1/pause"): pause,
        ("GET", "/campaigns/cam_1/sequences"): {
            "seq_1": {"_id": "seq_1", "steps": [step(abTest=True)]}
        },
        ("POST", "/sequences/seq_1/steps"): {"_id": "stp_2", "type": "email"},
        ("GET", "/sequences/seq_1/steps/stp_1/ab-test"): {
            "subject": "B",
            "message": "B body" + SIG + UNSUB,
        },
        ("POST", "/sequences/seq_1/steps/stp_2/ab-test"): {"stepId": "stp_2"},
        ("PATCH", "/sequences/seq_1/steps/stp_2/ab-test"): {"stepId": "stp_2"},
        ("POST", "/schedules"): {"_id": "skd_1"},
        ("POST", "/campaigns/cam_1/schedules/skd_1"): {"scheduleId": "skd_1"},
        ("GET", "/senders"): SENDERS,
        ("GET", "/users/usr_1/signature"): signature(),
        ("POST", "/campaigns/cam_1/senders"): {"data": {}},
        ("GET", "/v2/campaigns/cam_1/stats"): STATS,
        ("GET", "/v2/unsubscribes/variables"): [
            {"_id": "u1", "value": " Stop@Example.COM ", "source": "api"}
        ],
        ("POST", "/v2/unsubscribes/variables"): {"ok": True},
        ("GET", "/activities"): [REPLY],
        ("GET", "/inbox/ctc_1"): INBOX,
        ("POST", "/campaigns/cam_1/leads"): {"_id": "lea_1"},
        ("GET", "/hooks"): [],
        ("POST", "/hooks"): {"_id": "hoo_1", "targetUrl": "https://hooks.example.test/h"},
    }
    return routes, st


def fake(monkeypatch, routes):
    """Install (once per test) a fake lemlist and point it at ``routes``; returns a FRESH recorder.

    ``routes``: ``{(METHOD, path-after-/api): body | (status, body) | callable(request)}``. The shared
    ``install_fake`` stacks if called twice in one test (the first handler would win), so it is installed
    once and later calls only swap the routes and the recorder.
    """
    state = getattr(monkeypatch, "_lemlist", None)
    rec = Recorder()
    if state is None:
        state = {}

        def handler(req):
            state["rec"].requests.append(req)
            hit = state["routes"].get((req.method, req.url.path.removeprefix("/api")))
            if hit is None:
                return httpx.Response(404, text="no such route")
            if callable(hit):
                return hit(req)
            status, body = hit if isinstance(hit, tuple) else (200, hit)
            return httpx.Response(status, json=body)

        state.update(routes=routes, rec=rec)
        install_fake(monkeypatch, handler)
        monkeypatch._lemlist = state
    state.update(routes=routes, rec=rec)
    return rec


ROWS = [
    {
        "Email": f"lead{i}@example.com",
        "First Name": f"Lead{i}",
        "Company": "Acme Example",
        "Why Now": "hiring",
    }
    for i in range(1, 4)
]


def body_of(req):
    return json.loads(req.content)


def mock(monkeypatch, overrides=None):
    routes, st = world()
    routes.update(overrides or {})
    return fake(monkeypatch, routes), st
