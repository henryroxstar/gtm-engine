# ruff: noqa: F403, F405
"""The lemlist adapter: class data, auth, route allowlist and deny list, hostile paths, non-sending
state, retry policy and the key canary. Expectations are typed out here, not derived from the adapter.
"""

from __future__ import annotations

from tests.unit.sequencer.lemlist_support import *

# ── the class data ──────────────────────────────────────────────────────────────────────────────────────


def test_class_data_and_registration():
    cls = LemlistAdapter
    assert get_adapter_class("lemlist") is cls
    assert cls.PROVIDER == "lemlist" and cls.BASE_URL == "https://api.lemlist.com/api"
    assert cls.NON_SENDING_STATES == frozenset({"draft", "paused"})
    assert cls.REQUESTS_PER_MINUTE == 600
    assert set(cls.PINNED_ENROLL_FLAGS) == {
        "deduplicate",
        "findEmail",
        "verifyEmail",
        "findPhone",
        "linkedinEnrichment",
    }
    assert cls.PINNED_ENROLL_FLAGS["deduplicate"] is True
    assert [k for k, v in cls.PINNED_ENROLL_FLAGS.items() if v is not False] == ["deduplicate"]


def test_auth_is_basic_with_empty_user_and_both_forms_are_secret():
    a = adapter()
    assert a.auth_headers(KEY) == {"Authorization": f"Basic {B64}"}
    assert base64.b64decode(B64).decode() == f":{KEY}"
    assert KEY in a.secrets(KEY) and B64 in a.secrets(KEY)


def test_every_allowed_route_is_sent_exactly_as_documented(monkeypatch):
    routes, st = world(status="running")
    rec = fake(monkeypatch, routes)
    a = adapter()
    ok = [
        run(a.list_sequences()),
        run(a.create_sequence("T", ["usr_1|mbx_1"], "skd_1")),
        run(
            a.add_sequence_step(
                "cam_1",
                "email",
                4,
                [{"payload": {"subject": "S", "content": "A"}}, {"subject": "S2", "content": "B"}],
            )
        ),
        run(
            a.create_schedule(
                "Week",
                "Europe/Paris",
                [
                    {
                        "day": d,
                        "slots": [
                            {"start": {"hour": 9, "minute": 0}, "end": {"hour": 17, "minute": 30}}
                        ]
                        if 1 <= d <= 5
                        else [],
                    }
                    for d in range(7)
                ],
            )
        ),
        run(
            a.update_sequence_settings(
                "cam_1", [{"key": "stopOnEmailReplied", "value": True}], "skd_1"
            )
        ),
        run(a.get_sequence_stats("cam_1")),
        run(a.get_dnc_items("global")),
        run(a.get_inbox_threads()),
        run(a.get_consolidated_stats("2026-10-01", "2026-10-30", ["cam_1"])),
        run(a.get_thread("ctc_1")),
        run(a.list_email_accounts()),
        run(a.dnc_add(["Stop@Example.com"])),
        run(a.enroll("cam_1", [{"Email": "pat@example.com"}])),
        run(a.webhooks_list()),
        run(
            a.webhook_create(
                "reply", "https://hooks.example.test/h?hook=reply", "fictional-secret-0123"
            )
        ),
    ]
    assert all(not isinstance(x, str) or not x.startswith("[sequencer-error]") for x in ok), ok
    assert not isinstance(run(a.campaign_copy("cam_1")), str)
    assert not isinstance(run(a.read_settings("cam_1")), str)
    assert isinstance(run(a.dnc_values()), set)
    sent = [(m, p.removeprefix("/api")) for m, p in rec.calls]
    for r in c.ALLOWED_ROUTES:
        assert any(r.matches(m, p) for m, p in sent), f"allowed route never exercised: {r}"
    assert rec.hosts() == {"api.lemlist.com"} and {r.url.scheme for r in rec.requests} == {"https"}
    assert all(p.startswith("/api/") for _, p in rec.calls)
    assert all(r.headers["authorization"] == f"Basic {B64}" for r in rec.requests)


def test_each_request_carries_the_documented_query_and_body(monkeypatch):
    rec, _ = mock(monkeypatch)
    a = adapter()
    run(a.list_sequences(page=3, page_size=50))
    run(a.get_sequence_stats("cam_1"))
    run(a.get_thread("ctc_1"))
    run(a.dnc_values())
    run(a.add_email_accounts_to_sequence("cam_1", ["usr_1|mbx_1", "usr_1|mbx_2"]))
    by = {(r.method, r.url.path): r for r in rec.requests}
    assert dict(by[("GET", "/api/campaigns")].url.params) == {
        "version": "v2",
        "limit": "50",
        "offset": "100",
    }
    stats = by[("GET", "/api/v2/campaigns/cam_1/stats")].url.params
    assert stats["startDate"] == "2018-01-01T00:00:00.000Z" and stats["endDate"].endswith("Z")
    assert dict(by[("GET", "/api/inbox/ctc_1")].url.params) == {
        "markAsRead": "false",
        "limit": "100",
    }
    assert dict(by[("GET", "/api/v2/unsubscribes/variables")].url.params) == {
        "offset": "0",
        "limit": "100",
    }
    senders = body_of(by[("POST", "/api/campaigns/cam_1/senders")])
    assert senders == {
        "senders": [
            {
                "userId": "usr_1",
                "channels": [{"type": "email", "id": "mbx_1"}, {"type": "email", "id": "mbx_2"}],
            }
        ]
    }


# ── the deny list, the allowlist, hostile paths ─────────────────────────────────────────────────────────

_ID = r"[A-Za-z0-9_\-]+"


def concrete(rt):
    return re.sub(r"\\(.)", r"\1", rt.pattern.pattern.replace(_ID, "abc123"))


REQUIRED_DENIED = [
    ("POST", "/campaigns/cam_1/start"), ("POST", "/leads/review/lea_1"), ("POST", "/leads/start/lea_1"),
    ("PATCH", "/campaigns/cam_1/settings"),
    ("DELETE", "/v2/unsubscribes/variables/stop"), ("DELETE", "/v2/unsubscribes/contacts/ctc_1"), ("DELETE", "/unsubscribes/x"),
    ("DELETE", "/campaigns/cam_1"), ("DELETE", "/campaigns/cam_1/leads/lea_1"), ("DELETE", "/campaigns/cam_1/leads"),
    ("POST", "/leads/interested/lea_1"), ("POST", "/leads/notinterested/lea_1"),
    ("POST", "/campaigns/cam_1/leads/lea_1/interested"), ("POST", "/campaigns/cam_1/leads/lea_1/notinterested"),
    ("POST", "/inbox/email"), ("POST", "/inbox/linkedin"), ("POST", "/inbox/whatsapp"), ("POST", "/inbox/sms"),
    ("POST", "/campaigns/cam_1/leads/import"), ("POST", "/campaigns/cam_1/abm-leads"), ("POST", "/campaigns/cam_1/duplicate"),
]  # fmt: skip


@pytest.mark.parametrize(("method", "path"), REQUIRED_DENIED)
def test_required_routes_are_on_the_never_send_list(method, path):
    assert (
        route_verdict(method, path, c.ALLOWED_ROUTES, c.DENIED_ROUTES)
        == "route is on the never-send list"
    )


@pytest.mark.parametrize(
    "rt", c.DENIED_ROUTES, ids=lambda r: f"{r.method} {r.pattern.pattern[:40]}"
)
def test_every_denied_route_is_refused_with_zero_requests(monkeypatch, rt):
    rec, _ = mock(monkeypatch)
    data, failure = run(adapter().request(rt.method, concrete(rt)))
    assert data is None and "never-send" in failure and rec.requests == []
    assert KEY not in failure


def test_no_route_is_in_both_lists_and_no_delete_or_legacy_is_allowed():
    for rt in c.ALLOWED_ROUTES:
        assert not any(d.matches(rt.method, concrete(rt)) for d in c.DENIED_ROUTES)
        assert rt.method != "DELETE"
    legacy = ["/unsubscribes", "/unsubscribes/abc", "/unsubs/export"]
    assert not [
        1
        for rt in c.ALLOWED_ROUTES
        for p in legacy
        for m in ("GET", "POST", "DELETE", "PATCH")
        if rt.matches(m, p)
    ]
    assert all(
        "unsubscribe" not in rt.pattern.pattern or "v2" in rt.pattern.pattern
        for rt in c.ALLOWED_ROUTES
    )


HOSTILE = [
    "/campaigns/../leads/review/abc", "/campaigns/%2e%2e/start", "/Campaigns/abc", "/CAMPAIGNS", "https://evil.example.com/campaigns",
    "//evil.example.com/campaigns", "/campaigns?deduplicate=false", "/campaigns/cam_1/leads?findEmail=true", "/campaigns/cam_1/leads/",
    "/campaigns/cam_1/leads/pat@example.com", "/campaigns/cam_1#x", "/campaigns\\cam_1", "/campaigns/cam_1/leads\n", "/campaigns/ cam_1",
    "/v2/unsubscribes/variables/stop@example.com", "campaigns", "", None, 5,
]  # fmt: skip


@pytest.mark.parametrize("path", HOSTILE)
def test_hostile_paths_are_refused_before_any_request(monkeypatch, path):
    rec, _ = mock(monkeypatch)
    for method in ("GET", "POST", "PATCH"):
        data, failure = run(adapter().request(method, path))
        assert data is None and failure.startswith("[sequencer-error] refused")
    assert rec.requests == []


def test_a_bad_method_is_refused_and_there_is_no_passthrough_or_launch_method(monkeypatch):
    rec, _ = mock(monkeypatch)
    assert run(adapter().request("TRACE", "/campaigns"))[1].startswith("[sequencer-error] refused")
    assert rec.requests == []
    names = [n for n in dir(LemlistAdapter) if not n.startswith("_")]
    banned = (
        "call_api",
        "start",
        "launch",
        "resume",
        "review",
        "reply",
        "send",
        "delete",
        "unsubscribe_lead",
        "resubscribe",
        "interested",
        "activate",
    )
    assert [n for n in names if n != "is_non_sending" and any(b in n for b in banned)] == []
    assert not {"call_api", "update_campaign_status"} & set(adapter_mod.TOOL_METHODS)


# ── non-sending: exact type and exact value ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "auto", "expected"),
    [("draft", False, True), ("paused", False, True)]
    + [(s, False, False) for s in ("Draft", "PAUSED", " paused", "draft ", "running", "ended", "archived", "errors", "", None, 0, 0.0, "0", False, ["draft"], b"draft")]
    + [("draft", a, False) for a in (True, 0, 0.0, "false", "False", None, 1, [], MISSING)]
    + [("paused", a, False) for a in (0, "false", None, MISSING)],
)  # fmt: skip
def test_is_non_sending_needs_exact_status_and_boolean_false_auto_review(status, auto, expected):
    extra = {} if auto is MISSING else {"autoReview": auto}
    assert adapter().is_non_sending(CampaignState(status=status, extra=extra)) is expected


def test_campaign_state_returns_raw_values_untouched(monkeypatch):
    routes = {
        ("GET", "/campaigns/cam_1"): {"_id": "cam_1", "status": "Paused "},
        ("GET", "/campaigns/cam_1/settings"): camp_settings(0),
        ("GET", "/campaigns/cam_2"): {"_id": "cam_2"},
        ("GET", "/campaigns/cam_2/settings"): {"campaignId": "cam_2"},
    }
    fake(monkeypatch, routes)
    s1, s2 = run(adapter().campaign_state("cam_1")), run(adapter().campaign_state("cam_2"))
    assert (
        s1.status == "Paused "
        and s1.extra["autoReview"] == 0
        and type(s1.extra["autoReview"]) is int
    )
    assert s2.status is None and "autoReview" not in s2.extra
    assert not adapter().is_non_sending(s1) and not adapter().is_non_sending(s2)
    assert run(adapter().campaign_state("../x")).startswith("[sequencer-error]")


# ── retry policy and the key ────────────────────────────────────────────────────────────────────────────


def no_sleep(monkeypatch):
    async def skip(_s):
        return None

    monkeypatch.setattr(adapter_mod.asyncio, "sleep", skip)


def test_a_get_retries_a_429_only_when_the_vendor_says_when(monkeypatch):
    no_sleep(monkeypatch)
    first = {"n": 0}

    def limited(headers):
        def handler(_r):
            first["n"] += 1
            return (
                httpx.Response(429, headers=headers, json={})
                if first["n"] == 1
                else httpx.Response(200, json=[])
            )

        return handler

    rec, _ = mock(monkeypatch, {("GET", "/campaigns"): limited({"Retry-After": "0"})})
    assert json.loads(run(adapter().list_sequences()))["payload"] == [] and len(rec.requests) == 2
    first["n"] = 0
    rec2, _ = mock(monkeypatch, {("GET", "/campaigns"): limited({})})
    assert (
        run(adapter().list_sequences()).startswith("[sequencer-error] HTTP 429")
        and len(rec2.requests) == 1
    )


def test_a_get_retries_a_transport_error_but_a_post_does_not(monkeypatch):
    no_sleep(monkeypatch)

    def boom(_r):
        raise httpx.ConnectError(f"cannot reach {KEY}")

    rec, _ = mock(monkeypatch, {("GET", "/campaigns"): boom, ("POST", "/campaigns"): boom})
    assert run(adapter().list_sequences()).startswith("[sequencer-error] request failed")
    assert len(rec.requests) == 3
    n = len(rec.requests)
    run(adapter().create_sequence("T"))
    assert len(rec.requests) == n + 1  # only a GET is retried on a transport error


def test_the_key_never_reaches_any_output(monkeypatch):
    def echo(req):
        return httpx.Response(500, text=f"{KEY} {B64} {req.headers['authorization']}")

    routes = dict.fromkeys(world()[0], echo)
    fake(monkeypatch, routes)
    a = adapter()
    outs = [run(f) for f in (a.list_sequences(), a.get_sequence_stats("cam_1"), a.create_sequence("T"), a.get_thread("ctc_1"), a.get_inbox_threads(),
                             a.enroll("cam_1", ROWS), a.dnc_add(["a@example.com"]), a.dnc_values(), a.campaign_copy("cam_1"), a.read_settings("cam_1"),
                             a.campaign_state("cam_1"), a.list_email_accounts(), a.get_consolidated_stats())]  # fmt: skip
    for out in outs:
        text = repr(out)
        assert KEY not in text and B64 not in text and "Basic " not in text
    assert all(isinstance(o, str) and o.startswith("[sequencer-error]") for o in outs)
    data, failure = run(a.request("GET", "/campaigns"))
    assert KEY not in failure and B64 not in failure


def test_without_a_key_nothing_is_sent(monkeypatch):
    rec, _ = mock(monkeypatch)
    out = run(LemlistAdapter(api_key="").list_sequences())
    assert out.startswith("[sequencer-error]") and rec.requests == []
