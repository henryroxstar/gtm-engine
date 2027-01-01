"""A scripted fake Instantly for the adapter tests: responses per (method, path), no network. Every name,
address and id is fictional (example.com).
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from agent.mcp.sequencer.adapter import RateLimiter
from agent.mcp.sequencer.adapters.instantly import InstantlyAdapter
from tests.support_sequencer import install_fake

KEY = "inst-canary-7Zk2Qp9XvLm4"  # gitleaks:allow - fictional canary fixture
CID = "0a1b2c3d-1111-4222-8333-444455556666"
API = "/api/v2"
run = asyncio.run
MAIL = "sender1@mail.example"
SIGNATURE = "<p>Sam Example<br>Acme Example<br>12 Example Street, London N1 1AA</p>"
TAG = "{{accountSignature}}"


class Free(RateLimiter):
    async def acquire(self, provider: str, cost: int = 1) -> float:
        return 0.0


class Fake:
    """Scripted responses per (method, path under /api/v2). A list is consumed in order; the last repeats."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], list] = {}

    def on(self, method: str, path: str, *responses) -> Fake:
        self.routes[(method, path)] = list(responses)
        return self

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith(API), request.url
        seq = self.routes.get((request.method, request.url.path[len(API) :]))
        if seq is None:
            return httpx.Response(599, json={"unscripted": request.url.path})
        item = seq.pop(0) if len(seq) > 1 else seq[0]
        if callable(item):
            item = item(request)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)


def R(data, status=200, headers=None):
    return httpx.Response(status, json=data, headers=headers or {})


SLEPT: list[float] = []


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """Nothing really waits: every sleep is recorded in ``SLEPT`` (cleared per test) and skipped."""
    SLEPT.clear()

    async def fake_sleep(seconds, *_a, **_k):
        SLEPT.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)


def rig(monkeypatch, fake=None, key=KEY, **kw):
    fake = fake if fake is not None else Fake()
    rec = install_fake(monkeypatch, fake)
    adapter = InstantlyAdapter(api_key=key, **{"limiter": Free(), "emails_limiter": Free(), **kw})
    return adapter, fake, rec


def body(req):
    return json.loads(req.content)


def step(subject="Hello", text="Hi {{firstName}} {{unsubscribe}}", delay=2):
    return {
        "type": "email",
        "delay": delay,
        "delay_unit": "days",
        "variants": [{"subject": subject, "body": text}],
    }


def camp(status=0, steps=None, **kw):
    base = {
        "id": CID,
        "name": "Q1 outreach",
        "status": status,
        "email_list": [MAIL],
        "stop_on_reply": True,
        "insert_unsubscribe_header": True,
        "sequences": [{"steps": steps}] if steps is not None else [],
    }
    return {**base, **kw}


def account(email=MAIL, signature=SIGNATURE, **kw):
    """One ``GET /accounts`` row: every field the vendor requires, plus ``signature``."""
    return {
        "email": email,
        "timestamp_created": "2026-12-01T00:00:00.000Z",
        "timestamp_updated": "2026-12-01T00:00:00.000Z",
        "first_name": "Sam",
        "last_name": "Example",
        "organization": "0a1b2c3d-9999-4222-8333-444455556666",
        "warmup_status": 1,
        "provider_code": 2,
        "setup_pending": False,
        "is_managed_account": False,
        "signature": signature,
        **kw,
    }


def accounts(*rows):
    """``GET /accounts`` honouring the documented comma-separated ``emails`` filter."""

    def reply(request):
        asked = request.url.params.get("emails")
        wanted = {e.strip().casefold() for e in asked.split(",")} if asked else None
        items = [r for r in rows if wanted is None or r["email"].casefold() in wanted]
        return httpx.Response(200, json={"items": items})

    return reply


def slots(days=(1, 2, 3, 4, 5)):
    window = [{"start": {"hour": 9, "minute": 0}, "end": {"hour": 17, "minute": 30}}]
    return [{"day": d, "slots": window if d in days else []} for d in range(7)]


def sched_id():
    out = json.loads(run(rig_free().create_schedule("Weekdays", "America/Detroit", slots())))
    return out["payload"]["id"]


def rig_free():
    return InstantlyAdapter(api_key=KEY, limiter=Free(), emails_limiter=Free())
