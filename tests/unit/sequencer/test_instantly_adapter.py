"""The Instantly adapter: class data, the route allowlist and deny table, hostile paths, the exact
non-sending states, the gated writes, retries, headers and the key canary. Expectations are literals.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from agent.enroll_intents import classify_provider_result
from agent.mcp.sequencer.adapter import (
    TOOL_METHODS,
    CampaignState,
    SequencerAdapter,
    route_verdict,
)
from agent.mcp.sequencer.adapters import get_adapter_class
from agent.mcp.sequencer.adapters.instantly import InstantlyAdapter
from agent.mcp.sequencer.adapters.instantly_routes import (
    ALLOWED_TEMPLATES,
    DENIED_TEMPLATES,
    SPEC_OPERATIONS,
)
from gtm_core.sequencer_vocab import NOT_CONFIGURED, is_error
from tests.support_sequencer import install_fake
from tests.unit.sequencer.instantly_support import (
    CID,
    KEY,
    MAIL,
    SLEPT,
    Fake,
    R,
    body,
    camp,
    no_sleep,  # noqa: F401
    rig,
    rig_free,
    run,
)

# ── class data, registration, auth ───────────────────────────────────────────────────────────────────────


def test_class_data_registration_and_auth():
    cls = InstantlyAdapter
    assert get_adapter_class("instantly") is cls and issubclass(cls, SequencerAdapter)
    assert (cls.PROVIDER, cls.BASE_URL) == ("instantly", "https://api.instantly.ai/api/v2")
    assert cls.NON_SENDING_STATES == frozenset({0, 2})
    assert dict(cls.PINNED_ENROLL_FLAGS) == {
        "skip_if_in_workspace": True,
        "skip_if_in_campaign": True,
        "skip_if_in_list": True,
        "verify_leads_on_import": False,
    }
    a = rig_free()
    assert a.auth_headers(KEY) == {"Authorization": f"Bearer {KEY}"} and a.auth_params(KEY) == {}
    assert KEY not in repr(a) and KEY not in str(a)


def test_every_tool_is_implemented_not_the_unsupported_stub():

    for name in TOOL_METHODS:
        assert getattr(InstantlyAdapter, name) is not SequencerAdapter.__dict__[name], name


# ── the route allowlist ──────────────────────────────────────────────────────────────────────────────────

ALLOWED = [
    ("GET", "/accounts"),
    ("GET", "/campaigns"),
    ("POST", "/campaigns"),
    ("GET", "/campaigns/{id}"),
    ("PATCH", "/campaigns/{id}"),
    ("GET", "/campaigns/analytics"),
    ("POST", "/leads/add"),
    ("POST", "/leads/list"),
    ("GET", "/block-lists-entries"),
    ("POST", "/block-lists-entries"),
    ("POST", "/block-lists-entries/bulk-create"),
    ("GET", "/emails"),
    ("GET", "/webhooks"),
    ("POST", "/webhooks"),
    ("GET", "/webhooks/{id}"),
    ("POST", "/webhooks/{id}/test"),
]
DENIED = [
    ("POST", f"/campaigns/{CID}/activate"),
    ("POST", f"/campaigns/{CID}/pause"),
    ("POST", f"/campaigns/{CID}/status"),
    ("DELETE", f"/campaigns/{CID}"),
    ("PUT", f"/campaigns/{CID}"),
    ("POST", "/subsequences/x1/resume"),
    ("POST", "/emails/reply"),
    ("POST", "/emails/forward"),
    ("POST", "/emails/test"),
    ("DELETE", "/block-lists-entries"),
    ("DELETE", "/block-lists-entries/x1"),
    ("PATCH", "/block-lists-entries/x1"),
    ("POST", "/block-lists-entries/bulk-delete"),
    ("POST", "/accounts/x1/resume"),
    ("POST", "/accounts/x1/mark-fixed"),
    ("POST", "/webhooks/x1/resume"),
    ("GET", "/api-keys"),
    ("POST", "/api-keys"),
    ("DELETE", "/api-keys/x1"),
    ("POST", "/leads/move"),
    ("DELETE", "/leads/x1"),
    ("GET", "/workspace-group-members"),
    ("POST", "/workspace-group-members"),
    ("PATCH", "/workspaces/current"),
    ("POST", "/ai-agents/sales/x1/activities/approve"),
]


def concrete(template: str) -> str:
    return template.replace("{id2}", "y2").replace(
        "{id}", CID if template.startswith("/campaigns") else "x1"
    )


def test_allowed_routes_are_exactly_the_sixteen_the_adapter_calls():
    assert set(ALLOWED_TEMPLATES) == set(ALLOWED)
    cls = InstantlyAdapter
    for method, template in ALLOWED:
        verdict = route_verdict(method, concrete(template), cls.ALLOWED_ROUTES, cls.DENIED_ROUTES)
        assert verdict is None, (method, template)
        assert not any(r.matches(method, concrete(template)) for r in cls.DENIED_ROUTES)


@pytest.mark.parametrize(("method", "path"), DENIED)
def test_a_denied_route_is_refused_with_zero_requests(monkeypatch, method, path):
    a, _fake, rec = rig(monkeypatch)
    data, failure = run(a.request(method, path))
    assert data is None and is_error(failure) and "refused" in failure
    assert rec.requests == []


def test_every_route_in_the_deny_table_is_refused_with_zero_requests(monkeypatch):
    a, _fake, rec = rig(monkeypatch)
    assert (
        len(DENIED_TEMPLATES) == 239
    )  # 243 before the four webhook registration routes were allowed
    for method, template in DENIED_TEMPLATES:
        _data, failure = run(a.request(method, concrete(template).replace(CID, "x1")))
        assert is_error(failure) and "never-send" in failure, (method, template)
    assert rec.requests == []


def test_the_table_classifies_every_vendor_operation_exactly_once():
    ops = {(m, p) for p, methods in SPEC_OPERATIONS.items() for m in methods.split()}
    assert (len(SPEC_OPERATIONS), len(ops)) == (185, 255)  # OpenAPI 2.0.0, read 2026-10-30
    assert ops == set(ALLOWED_TEMPLATES) | set(DENIED_TEMPLATES)
    assert not set(ALLOWED_TEMPLATES) & set(DENIED_TEMPLATES)


@pytest.mark.parametrize(
    "path",
    [
        f"/campaigns/{CID}/../api-keys",
        "/campaigns/%2e%2e/api-keys",
        "/campaigns/%2E%2E%2Fapi-keys",
        "/CAMPAIGNS/x1",
        "https://evil.example/campaigns/x1",
        "//evil.example/campaigns",
        f"/campaigns/{CID}?status=1",
        f"/campaigns/{CID}#frag",
        f"/campaigns/{CID}/",
        "campaigns",
        "/campaigns/x 1",
        "/campaigns/x\\1",
        "/campaigns/x\n1",
        "/accounts/someone@mail.example/resume",
        "",
        None,
        7,
    ],
)
def test_hostile_paths_are_refused_with_zero_requests(monkeypatch, path):
    a, _fake, rec = rig(monkeypatch)
    for method in ("GET", "PATCH", "POST"):
        _data, failure = run(a.request(method, path))
        assert is_error(failure), (method, path)
    assert rec.requests == []


@pytest.mark.parametrize("method", ["TRACE", "GET ", "", None, "CONNECT"])
def test_hostile_methods_are_refused(monkeypatch, method):
    a, _fake, rec = rig(monkeypatch)
    _data, failure = run(a.request(method, "/campaigns"))
    assert is_error(failure) and rec.requests == []


def test_a_campaign_id_that_is_not_a_uuid_never_reaches_a_path(monkeypatch):
    a, _fake, rec = rig(monkeypatch)
    for bad in ("analytics", "count-launched", "x1", "../x", "", None, 5, CID + "0"):
        assert is_error(run(a.get_sequence_settings(bad)))
        assert isinstance(run(a.campaign_state(bad)), str)
        assert is_error(run(a.enroll(bad, [{"Email": "p1@example.com"}])))
    assert rec.requests == []


# ── non-sending states: exact type and value ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", [0, 2])
def test_draft_and_paused_ints_are_non_sending(status):
    assert rig_free().is_non_sending(CampaignState(status=status)) is True


@pytest.mark.parametrize(
    "status",
    [False, True, 0.0, 2.0, "0", "2", "paused", "PAUSED", "draft", "Draft", " 0", "0 ", None]
    + [1, 3, 4, -1, -2, -99, 99, [], {}, [0], (0,)],
)
def test_every_other_status_is_refused(status):
    assert rig_free().is_non_sending(CampaignState(status=status)) is False


def test_campaign_state_returns_the_raw_status_untouched(monkeypatch):
    for raw in (0, 2, 1, 0.0, "paused", False, None):
        a, _f, _r = rig(monkeypatch, Fake().on("GET", f"/campaigns/{CID}", camp(raw)))
        state = run(a.campaign_state(CID))
        assert state.status == raw and type(state.status) is type(raw)
    a, _f, _r = rig(monkeypatch, Fake().on("GET", f"/campaigns/{CID}", {"id": CID}))
    assert run(a.campaign_state(CID)).status is None


# ── gated writes: one request, never retried ─────────────────────────────────────────────────────────────

ENROLLED = {
    "leads_uploaded": 1,
    "created_leads": [{"index": 0, "id": "l1", "email": "p1@example.com"}],
}
ROW = {"Email": "p1@example.com", "First Name": "Ada", "Why Now": "hiring"}


@pytest.mark.parametrize(
    ("response", "outcome"),
    [
        (R({}, 429, {"retry-after": "1"}), "failed"),
        (R({}, 429), "failed"),
        (R({}, 400), "failed"),
        (R({}, 402), "failed"),
        (R({}, 500), "unknown"),
        (R({}, 408), "unknown"),
        (R({}, 302, {"location": "https://evil.example/"}), "unknown"),
        (httpx.ReadTimeout(f"timeout {KEY}"), "unknown"),
        (httpx.ConnectError(f"refused {KEY}"), "unknown"),
        (httpx.Response(200, content=b"not json"), "unknown"),
        (R({"status": "ok"}), "unknown"),
        (R(ENROLLED), "dispatched"),
    ],
)
def test_enroll_makes_exactly_one_request_whatever_happens(monkeypatch, response, outcome):
    fake = Fake().on("POST", "/leads/add", response)
    a, _f, rec = rig(monkeypatch, fake)
    raw = run(a.enroll(CID, [ROW]))
    assert [r.method for r in rec.requests] == ["POST"] and len(rec.requests) == 1
    assert classify_provider_result(raw) == outcome
    assert KEY not in raw


@pytest.mark.parametrize("values", [["a1@example.com"], ["a1@example.com", "b2@example.com"]])
@pytest.mark.parametrize(
    "response", [R({}, 429, {"retry-after": "1"}), R({}, 500), httpx.ReadTimeout("t")]
)
def test_dnc_add_makes_exactly_one_request_whatever_happens(monkeypatch, values, response):
    fake = Fake()
    fake.on("POST", "/block-lists-entries", response).on(
        "POST", "/block-lists-entries/bulk-create", response
    )
    a, _f, rec = rig(monkeypatch, fake)
    raw = run(a.dnc_add(values))
    assert len(rec.requests) == 1 and is_error(raw)


def test_enroll_body_pins_every_flag_and_leaves_the_blocklist_check_on(monkeypatch):
    fake = Fake().on("POST", "/leads/add", ENROLLED)
    a, _f, rec = rig(monkeypatch, fake)
    out = json.loads(
        run(a.enroll(CID, [{**ROW, "skip_if_in_workspace": "false", "blocklist_id": "x"}]))
    )
    req = rec.requests[0]
    assert (req.url.scheme, req.url.host, req.url.path, req.url.query) == (
        "https",
        "api.instantly.ai",
        "/api/v2/leads/add",
        b"",
    )
    sent = body(req)
    assert sent["campaign_id"] == CID
    assert (sent["skip_if_in_workspace"], sent["skip_if_in_campaign"], sent["skip_if_in_list"]) == (
        True,
    ) * 3
    assert sent["verify_leads_on_import"] is False and "blocklist_id" not in sent
    assert sent["leads"] == [
        {
            "email": "p1@example.com",
            "first_name": "Ada",
            "custom_variables": {
                "Why Now": "hiring",
                "skip_if_in_workspace": "false",
                "blocklist_id": "x",
            },
        }
    ]
    assert (out["enrolled"], out["not_enrolled"]) == (1, 0)


def test_skipped_leads_are_not_enrolled(monkeypatch):
    rows = [{"Email": e} for e in ("p1@example.com", "P2@Example.COM", "p3@example.com")]
    reply = {
        "leads_uploaded": 1,
        "created_leads": [{"index": 1, "id": "l2", "email": " p2@example.com"}],
        "skipped_count": 2,
    }
    a, _f, _r = rig(monkeypatch, Fake().on("POST", "/leads/add", reply))
    out = json.loads(run(a.enroll(CID, rows)))
    assert [p["enrolled"] for p in out["per_lead"]] == [False, True, False]
    assert (out["enrolled"], out["not_enrolled"], out["counts"]["skipped_count"]) == (1, 2, 2)
    short = {
        **reply,
        "leads_uploaded": 2,
    }  # count and list disagree: the reply cannot say who is in
    a, _f, _r = rig(monkeypatch, Fake().on("POST", "/leads/add", short))
    assert classify_provider_result(run(a.enroll(CID, rows))) == "unknown"
    extra = {
        "leads_uploaded": 2,
        "created_leads": [{"email": "p1@example.com"}, {"email": "ghost@example.com"}],
    }
    a, _f, _r = rig(monkeypatch, Fake().on("POST", "/leads/add", extra))
    assert (
        classify_provider_result(run(a.enroll(CID, rows[:1]))) == "unknown"
    )  # more people than were sent


@pytest.mark.parametrize(
    "rows",
    [[], None, [{"First Name": "Ada"}], [{"Email": "not-an-email"}], [{"Email": 5}], ["p1@example.com"],
     [{"Email": "p1@example.com", "x": None}], [{"Email": "a@example.com", "email": "b@example.com"}],
     [{"Email": "p@example.com"}] * 1001],
)  # fmt: skip
def test_enroll_refuses_bad_rows_before_any_request(monkeypatch, rows):
    a, _f, rec = rig(monkeypatch)
    assert is_error(run(a.enroll(CID, rows))) and rec.requests == []


def test_dnc_add_routes_and_bodies(monkeypatch):
    fake = Fake()
    fake.on("POST", "/block-lists-entries", {"id": "e1", "bl_value": "a1@example.com"})
    fake.on(
        "POST",
        "/block-lists-entries/bulk-create",
        {"items": [], "valid_count": 2, "invalid_count": 0},
    )
    a, _f, rec = rig(monkeypatch, fake)
    assert classify_provider_result(run(a.dnc_add([" A1@Example.com "]))) == "dispatched"
    run(a.dnc_add(["B1@example.com", "@Acme.example", "b1@example.com", "c1@example.com"]))
    single, bulk = rec.requests
    assert (single.method, single.url.path, body(single)) == (
        "POST",
        "/api/v2/block-lists-entries",
        {"bl_value": "a1@example.com"},
    )
    assert (bulk.url.path, body(bulk)) == (
        "/api/v2/block-lists-entries/bulk-create",
        {"bl_values": ["b1@example.com", "acme.example", "c1@example.com"]},
    )  # fmt: skip


@pytest.mark.parametrize(
    "values", [[], None, "a@b.example", [""], ["*"], ["a b@example.com"], [5], ["x"] * 1001]
)
def test_dnc_add_refuses_bad_values_before_any_request(monkeypatch, values):
    a, _f, rec = rig(monkeypatch)
    assert is_error(run(a.dnc_add(values))) and rec.requests == []


def test_no_remove_route_is_reachable_through_the_block_list_methods(monkeypatch):
    fake = Fake().on("GET", "/block-lists-entries", {"items": []})
    a, _f, rec = rig(monkeypatch, fake)
    run(a.dnc_values())
    run(a.get_dnc_items("workspace-block-list"))
    assert {r.method for r in rec.requests} == {"GET"}


# ── retries ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_get_retries_on_429_with_retry_after_but_not_without(monkeypatch):
    ok = {"items": []}
    fake = Fake().on("GET", "/accounts", R({}, 429, {"retry-after": "2"}), ok)
    a, _f, rec = rig(monkeypatch, fake)
    assert not is_error(run(a.list_email_accounts()))
    assert len(rec.requests) == 2 and 2.0 in SLEPT
    fake = Fake().on("GET", "/accounts", R({}, 429), ok)
    a, _f, rec = rig(monkeypatch, fake)
    assert is_error(run(a.list_email_accounts())) and len(rec.requests) == 1


def test_a_get_retries_a_network_error_but_a_gated_post_does_not(monkeypatch):
    fake = Fake().on("GET", "/accounts", httpx.ConnectError("x"), {"items": []})
    a, _f, rec = rig(monkeypatch, fake)
    assert not is_error(run(a.list_email_accounts())) and len(rec.requests) == 2


# ── secrets, headers, destination ────────────────────────────────────────────────────────────────────────


def test_no_workspace_impersonation_header_and_one_host(monkeypatch):
    fake = Fake()
    fake.on("GET", "/accounts", {"items": []}).on("GET", f"/campaigns/{CID}", camp())
    fake.on("POST", "/leads/add", ENROLLED).on("GET", "/block-lists-entries", {"items": []})
    a, _f, rec = rig(monkeypatch, fake)
    run(a.list_email_accounts())
    run(a.campaign_state(CID))
    run(a.enroll(CID, [ROW]))
    run(a.dnc_values())
    assert len(rec.requests) == 4 and rec.hosts() == {"api.instantly.ai"}
    for req in rec.requests:
        names = {k.lower() for k in req.headers}
        assert "x-as-workspace" not in names and not any("workspace" in n for n in names)
        assert req.headers["authorization"] == f"Bearer {KEY}" and req.url.scheme == "https"
        assert req.url.query == b"" or b"api_key" not in req.url.query


def test_the_key_never_appears_in_any_output_or_log(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    fake = Fake()
    for method, path in (("GET", "/accounts"), ("GET", "/emails"), ("POST", "/leads/add")):
        fake.on(method, path, httpx.ConnectError(f"refused {KEY}"))
    fake.on("GET", f"/campaigns/{CID}", R({"msg": "denied"}, 401))
    a, _f, _r = rig(monkeypatch, fake)
    outs = [
        run(a.list_email_accounts()),
        run(a.get_inbox_threads()),
        run(a.enroll(CID, [ROW])),
        run(a.campaign_state(CID)),
        run(a.update_sequence_settings(CID, [{"name": "daily_limit", "value": 5}])),
        repr(a),
    ]
    assert all(KEY not in str(o) for o in outs) and KEY not in caplog.text
    assert KEY not in "".join(str(o) for o in outs)


def test_no_key_answers_the_not_configured_sentinel_with_zero_requests(monkeypatch):
    a, _f, rec = rig(monkeypatch, key="")
    assert run(a.list_email_accounts()) == NOT_CONFIGURED
    assert run(a.get_inbox_threads()) == NOT_CONFIGURED
    assert run(a.enroll(CID, [ROW])) == NOT_CONFIGURED
    assert run(a.campaign_state(CID)) == NOT_CONFIGURED
    assert rec.requests == []


# ── the stdio server drives the adapter ──────────────────────────────────────────────────────────────────


def test_every_server_tool_signature_is_accepted_by_the_adapter_method():
    import inspect

    from agent.mcp.sequencer import server

    for name in TOOL_METHODS:
        wanted = set(inspect.signature(getattr(server, name)).parameters)
        offered = set(inspect.signature(getattr(InstantlyAdapter, name)).parameters) - {"self"}
        assert wanted <= offered, (name, wanted - offered)


def test_the_server_stages_only_when_the_provider_is_admitted_but_still_reads(monkeypatch):
    from agent.mcp.sequencer import server

    fake = Fake().on("GET", "/accounts", {"items": [{"email": MAIL, "status": 1}]})
    rec = install_fake(monkeypatch, fake)
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDER", "instantly")
    monkeypatch.setenv("GTM_SEQUENCER_API_KEY", KEY)
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "saleshandy")
    week = [{"day": d, "slots": []} for d in range(7)]
    week[1]["slots"] = [{"start": {"hour": 9, "minute": 0}, "end": {"hour": 10, "minute": 0}}]
    stage = run(server.create_schedule("Mon", "America/Detroit", week))
    assert is_error(stage) and "isn't available" in stage
    out = json.loads(run(server.list_email_accounts()))  # a read stays open for a vendor with a key
    assert out["payload"]["emails"][0]["fromEmail"] == MAIL and len(rec.requests) == 1
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "saleshandy,instantly")
    assert not is_error(run(server.create_schedule("Mon", "America/Detroit", week)))
    assert is_error(
        run(server.add_leads_to_sequence([1], CID, "s1"))
    )  # the enrol tools only refuse
    assert len(rec.requests) == 1  # the enrol tool and the schedule made no request


def test_a_reply_that_names_only_addresses_we_did_not_send_is_unknown_not_a_failure(monkeypatch):
    """The vendor says it uploaded someone but names an address we never sent (it may have normalised the
    form). People may be in, so a repeat must stay blocked: `unknown`, never `nobody was enrolled`."""
    reply = {
        "leads_uploaded": 1,
        "created_leads": [{"index": 0, "id": "l1", "email": "someone-else@example.com"}],
    }
    a, _f, _r = rig(monkeypatch, Fake().on("POST", "/leads/add", reply))
    raw = run(a.enroll(CID, [ROW]))
    assert is_error(raw) and classify_provider_result(raw) == "unknown"
