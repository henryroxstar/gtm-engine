"""The Smartlead adapter: class data, auth, the route allowlist and deny list, hostile paths, the exact
non-sending states, the retry policy, the gated writes, the block list and the key canary. Expectations are
typed out here, not derived from the adapter.
"""

from __future__ import annotations

import json
import logging
import re

import httpx
import pytest

from agent.enroll_intents import classify_provider_result
from agent.mcp.sequencer.adapter import CampaignState, route_verdict
from agent.mcp.sequencer.adapters import get_adapter_class
from agent.mcp.sequencer.adapters.smartlead import SmartleadAdapter
from agent.mcp.sequencer.adapters.smartlead_routes import ALLOWED_SPECS, DENIED_SPECS, concrete
from gtm_core import suppression
from gtm_core.sequencer_vocab import is_error
from tests.unit.sequencer.smartlead_support import (
    API,
    FORMS,
    KEY,
    boom,
    js,
    mail,
    ok_payload,
    run,
    setup,
    slots,
    step_args,
)

# ── class data, auth, registration ───────────────────────────────────────────────────────────────────────


def test_class_data_auth_and_registration():
    cls = SmartleadAdapter
    assert get_adapter_class("smartlead") is cls
    assert (cls.PROVIDER, cls.BASE_URL) == ("smartlead", "https://server.smartlead.ai/api/v1")
    assert cls.NON_SENDING_STATES == frozenset({"DRAFTED", "PAUSED"})
    assert dict(cls.PINNED_ENROLL_FLAGS) == {
        "ignore_global_block_list": False,
        "ignore_unsubscribe_list": False,
        "ignore_community_bounce_list": False,
        "ignore_duplicate_leads_in_other_campaign": False,
    }
    a = SmartleadAdapter(api_key=KEY)
    assert a.auth_headers(KEY) == {} and a.auth_params(KEY) == {"api_key": KEY}
    assert set(FORMS) <= set(a.secrets(KEY))
    assert KEY not in repr(a) and KEY not in str(a)


def test_no_allowed_route_is_denied_and_the_status_write_is_denied_on_every_method():
    allowed, denied = SmartleadAdapter.ALLOWED_ROUTES, SmartleadAdapter.DENIED_ROUTES
    for method, pattern in ALLOWED_SPECS:
        assert route_verdict(method, concrete(pattern), allowed, denied) is None, (method, pattern)
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        assert (method, "/campaigns/{id}/status") in DENIED_SPECS


def test_the_deny_list_names_every_class_of_dangerous_route():
    wanted = {
        ("POST", "/campaigns/{id}/status"),  # start / pause / stop
        ("DELETE", "/campaigns/{id}"),  # delete a campaign
        ("POST", "/campaigns/{id}/reply-email-thread"),  # reply
        ("POST", "/campaigns/{id}/forward-email"),
        ("POST", "/send-email/initiate"),
        ("DELETE", "/leads/delete-domain-block-list"),  # remove from the block list
        ("POST", "/campaigns/{id}/leads/{id2}/resume"),  # resume a paused lead
        ("POST", "/leads/{id}/unsubscribe"),
        ("POST", "/email-accounts/reconnect-failed-email-accounts"),
        ("POST", "/client/api-key"),
        ("PUT", "/webhook/update/{id}"),  # /webhook/create is the one allowed webhook route
        ("DELETE", "/webhook/delete"),
        ("DELETE", "/webhook/{id}"),
        ("POST", "/master-inbox/push-to-subsequence"),
    }
    assert wanted <= set(DENIED_SPECS)


def test_every_allowed_route_is_hit_over_https_with_the_key_in_the_query_and_no_auth_header(
    monkeypatch,
):
    a, vendor, rec = setup(monkeypatch)
    vendor.inbox = [
        {
            "campaign_lead_map_id": "9001",
            "lead": {"email": "mia@example.com"},
            "last_message": {"subject": "Re", "received_at": "2026-10-21"},
        }
    ]
    vendor.block = [{"id": 1, "email_or_domain": "blocked@example.com"}]
    schedule = ok_payload(run(a.create_schedule("S", "Europe/London", slots())))["id"]
    calls = [
        a.create_sequence("Acme test", ["7"], schedule),
        a.list_email_accounts(),
        a.list_sequences(),
        a.get_sequence_stats("42"),
        a.get_consolidated_stats(),
        a.get_inbox_threads(),
        a.get_thread("9001"),
        a.get_unibox_categories(),
        a.get_dnc_items("global"),
        a.update_sequence_settings("42", [{"code": "send_as_plain_text", "value": True}]),
        a.campaign_state("42"),
        a.campaign_copy("42"),
        a.read_settings("42"),
        a.dnc_values(),
        a.add_sequence_step(**step_args()),
        a.enroll("42", [{"Email": mail(1)}]),
        a.dnc_add([mail(2)]),
        a.webhook_create(
            "reply",
            "https://hooks.example.test/h?hook=reply&secret=fictional-secret-0123",  # gitleaks:allow
            "fictional-secret-0123",
        ),
    ]
    for call in calls:
        run(call)
    seen = set()
    for r in rec.requests:
        assert (r.url.scheme, r.url.host) == ("https", "server.smartlead.ai")
        assert "authorization" not in r.headers and r.url.params["api_key"] == KEY
        seen.add((r.method, re.sub(r"/\d+", "/{id}", r.url.path.removeprefix(API))))
    assert seen == set(ALLOWED_SPECS)  # every allowed route was used, and no other was


# ── the route allowlist: denied routes and hostile paths send nothing ──────────────────────────────────────


@pytest.mark.parametrize(("method", "pattern"), DENIED_SPECS)
def test_every_denied_route_is_refused_with_zero_requests(monkeypatch, method, pattern):
    a, _, rec = setup(monkeypatch)
    data, failure = run(a.request(method, concrete(pattern)))
    assert data is None and "never-send list" in failure
    assert rec.requests == []


@pytest.mark.parametrize(
    "path",
    [
        "/campaigns/../campaigns/1/status",
        "https://evil.example/campaigns",
        "//evil.example/x",
        "/campaigns/1%2Fstatus",
        "/campaigns/1?x=1",
        "/campaigns/1#f",
        "/Campaigns/123/Status",
        "/campaigns/ 1",
        "/campaigns/1\n",
        "\\campaigns",
        "/campaigns/1/",
        "campaigns",
        "",
        None,
        7,
        "/campaigns/1/status?api_key=x",
        "/campaigns/%2e%2e/status",
        "/campaigns/1/./status",
    ],
)
def test_hostile_paths_are_refused_with_zero_requests(monkeypatch, path):
    a, _, rec = setup(monkeypatch)
    data, failure = run(a.request("GET", path))
    assert data is None and "[sequencer-error] refused" in failure
    assert rec.requests == []


@pytest.mark.parametrize("method", ["TRACE", "", None, "GET ", "CONNECT", 5])
def test_odd_methods_are_refused_with_zero_requests(monkeypatch, method):
    a, _, rec = setup(monkeypatch)
    data, failure = run(a.request(method, "/campaigns/42"))
    assert data is None and failure and rec.requests == []


def test_no_tool_ever_reaches_a_status_or_destructive_route(monkeypatch):
    a, _, rec = setup(monkeypatch)
    for call in (
        a.create_sequence("Acme test"),
        a.add_sequence_step(**step_args()),
        a.enroll("42", [{"Email": mail(1)}]),
        a.dnc_add([mail(2)]),
    ):
        run(call)
    assert not any(r.url.path.endswith("/status") for r in rec.requests)
    assert not any(r.method in {"PATCH", "PUT", "DELETE"} for r in rec.requests)


# ── non-sending state: exact type and exact value ────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", ["DRAFTED", "PAUSED"])
def test_the_two_non_sending_statuses_are_accepted(status):
    assert SmartleadAdapter(api_key=KEY).is_non_sending(CampaignState(status=status))


@pytest.mark.parametrize(
    "status",
    [False, 0, 0.0, "0", "false", None, "drafted", "Drafted", "paused", "Paused", " DRAFTED"]
    + ["PAUSED ", "DRAFTED\n", "ACTIVE", "START", "STOPPED", "ARCHIVED", "", 1, True, ["PAUSED"]]
    + [b"PAUSED"],
)
def test_every_other_status_value_is_refused(status):
    assert not SmartleadAdapter(api_key=KEY).is_non_sending(CampaignState(status=status))


def test_a_str_subclass_is_not_the_plain_string():
    class Padded(str):
        pass

    assert not SmartleadAdapter(api_key=KEY).is_non_sending(CampaignState(status=Padded("PAUSED")))


def test_campaign_state_is_raw_and_none_when_absent_or_conflicting(monkeypatch):
    a, vendor, _ = setup(monkeypatch, status="paused")
    assert run(a.campaign_state("42")).status == "paused"  # not coerced to PAUSED
    vendor.override[("GET", "/campaigns/42")] = lambda r: js({"id": 42})
    assert run(a.campaign_state("42")).status is None
    conflict = js({"status": "PAUSED", "data": {"status": "ACTIVE"}})
    vendor.override[("GET", "/campaigns/42")] = lambda r: conflict
    assert run(a.campaign_state("42")).status is None
    wrapped = js({"success": True, "data": {"status": "DRAFTED"}})
    vendor.override[("GET", "/campaigns/42")] = lambda r: wrapped
    assert run(a.campaign_state("42")).status == "DRAFTED"
    assert isinstance(run(a.campaign_state("../42")), str)


# ── gated writes: exactly one request, never retried ───────────────────────────────────────────────────────


def _gated(a, name):
    return a.enroll("42", [{"Email": mail(1)}]) if name == "enroll" else a.dnc_add([mail(1)])


def _failure(outcome):
    def handler(req):
        if outcome == "timeout":
            raise httpx.ReadTimeout(f"timed out {req.url}")
        if outcome == "connect":
            raise httpx.ConnectError(f"refused {req.url}")
        retry = {"Retry-After": "0"} if outcome == "429-retry-after" else None
        return js({"error": "x"}, 500 if outcome == "500" else 429, retry)

    return handler


@pytest.mark.parametrize("name", ["enroll", "dnc_add"])
@pytest.mark.parametrize("outcome", ["429-retry-after", "429", "500", "timeout", "connect"])
def test_a_gated_write_makes_exactly_one_request_even_when_it_fails(monkeypatch, name, outcome):
    a, vendor, rec = setup(monkeypatch)
    path = "/campaigns/42/leads" if name == "enroll" else "/leads/add-domain-block-list"
    vendor.override[("POST", path)] = _failure(outcome)
    out = run(_gated(a, name))
    assert is_error(out) and len(rec.requests) == 1
    assert classify_provider_result(out) in {"failed", "unknown"}
    assert not any(form in out for form in FORMS)


def test_a_get_retries_a_429_with_retry_after_but_not_one_without(monkeypatch):
    a, vendor, rec = setup(monkeypatch)
    hits = []
    page = js([{"id": 42, "name": "x", "status": "DRAFTED"}])

    def flaky(req):
        hits.append(1)
        return js({"error": "slow"}, 429, {"Retry-After": "0"}) if len(hits) == 1 else page

    vendor.override[("GET", "/campaigns")] = flaky
    assert not is_error(run(a.list_sequences())) and len(rec.requests) == 2
    hits.clear()

    def no_header(req):
        hits.append(1)
        return js({"error": "slow"}, 429)

    vendor.override[("GET", "/campaigns")] = no_header
    assert is_error(run(a.list_sequences())) and len(hits) == 1


# ── enrol ──────────────────────────────────────────────────────────────────────────────────────────


def test_enroll_sends_one_post_with_every_pinned_flag_and_the_mapped_leads(monkeypatch):
    a, _, rec = setup(monkeypatch)
    row = {"Email": " Mia@Example.com ", "First Name": "Mia", "Company": "Acme"}
    row |= {"Why Now": "hiring", "Empty": ""}
    out = run(a.enroll("42", [row]))
    assert classify_provider_result(out) == "dispatched"
    (req,) = rec.requests
    assert (req.method, req.url.path) == ("POST", f"{API}/campaigns/42/leads")
    assert set(req.url.params) == {"api_key"}
    body = json.loads(req.content)
    assert body["settings"] == {
        **dict(SmartleadAdapter.PINNED_ENROLL_FLAGS),
        "return_lead_ids": True,
    }
    lead = {"email": "Mia@Example.com", "first_name": "Mia", "company_name": "Acme"}
    assert body["lead_list"] == [{**lead, "custom_fields": {"Why Now": "hiring"}}]


@pytest.mark.parametrize(
    "rows",
    [[], None, "x", [{"First Name": "Mia"}], [{"Email": "not-an-email"}], ["x"]]
    + [[{"Email": mail(1), "email": mail(2)}], [{"Email": mail(1), "Extra": {"a": 1}}]]
    + [[{"Email": mail(i)} for i in range(1001)]],
)
def test_enroll_refuses_an_unreadable_or_oversize_list_whole_with_zero_requests(monkeypatch, rows):
    a, _, rec = setup(monkeypatch)
    out = run(a.enroll("42", rows))
    assert is_error(out) and classify_provider_result(out) == "failed" and rec.requests == []


def test_enroll_takes_exactly_1000_in_one_request_and_a_caller_cannot_widen_the_flags(monkeypatch):
    a, _, rec = setup(monkeypatch)
    extra = {"settings": "ignore", "ignore_global_block_list": "true"}
    assert not is_error(run(a.enroll("42", [{"Email": mail(i)} | extra for i in range(1000)])))
    (req,) = rec.requests
    sent = json.loads(req.content)
    assert len(sent["lead_list"]) == 1000 and sent["settings"]["ignore_global_block_list"] is False
    assert all(lead["custom_fields"] == extra for lead in sent["lead_list"])


def test_enroll_treats_a_200_that_reports_failure_as_unknown(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    failed = js({"success": False, "error": "x"})
    vendor.override[("POST", "/campaigns/42/leads")] = lambda r: failed
    assert classify_provider_result(run(a.enroll("42", [{"Email": mail(1)}]))) == "unknown"


# ── the block list ───────────────────────────────────────────────────────────────────────────────────────


def test_dnc_add_normalises_and_sends_one_post(monkeypatch):
    a, _, rec = setup(monkeypatch)
    out = run(a.dnc_add([" Mia@Example.COM ", "@Example.org", "mia@example.com"]))
    assert classify_provider_result(out) == "dispatched"
    (req,) = rec.requests
    assert (req.method, req.url.path) == ("POST", f"{API}/leads/add-domain-block-list")
    assert json.loads(req.content) == {"domain_block_list": ["mia@example.com", "example.org"]}


@pytest.mark.parametrize(
    "values",
    [[], None, "a@example.com", ["x y@example.com"], ["*"], [7], ["a@example.com,b@example.com"]]
    + [["a@example.com"] * 501],
)
def test_dnc_add_refuses_bad_values_with_zero_requests(monkeypatch, values):
    a, _, rec = setup(monkeypatch)
    assert is_error(run(a.dnc_add(values))) and rec.requests == []


@pytest.mark.parametrize("code", [401, 403, 404])
def test_a_client_key_that_cannot_reach_the_block_list_is_an_error_with_no_fallback(
    monkeypatch, code
):
    a, vendor, rec = setup(monkeypatch)
    denied = js({"message": "nope"}, code)
    vendor.override[("GET", "/leads/get-domain-block-list")] = lambda r: denied
    vendor.override[("POST", "/leads/add-domain-block-list")] = lambda r: denied
    for out in (run(a.dnc_values()), run(a.dnc_add([mail(1)])), run(a.get_dnc_items("global"))):
        assert is_error(out) and "no admin-key fallback" in out and f"HTTP {code}" in out
    assert {r.url.host for r in rec.requests} == {"server.smartlead.ai"}
    assert all(
        "x-api-key" not in r.headers and "authorization" not in r.headers for r in rec.requests
    )


def test_dnc_values_pages_on_what_arrived_and_returns_casefolded_trimmed_values(monkeypatch):
    a, vendor, rec = setup(monkeypatch)
    vendor.block = [{"id": i, "email_or_domain": f" Person{i}@Example.COM "} for i in range(1, 4)]
    vendor.block.append({"id": 9, "email_or_domain": "Example.ORG"})
    expected = {f"person{i}@example.com" for i in (1, 2, 3)} | {"example.org"}
    assert run(a.dnc_values()) == expected
    assert [int(r.url.params["offset"]) for r in rec.requests] == [0, 4]
    assert all(r.url.params["limit"] == "1000" for r in rec.requests)


@pytest.mark.parametrize("break_at", ["error", "repeat", "no-value", "shape"])
def test_dnc_values_refuses_an_incomplete_read_and_never_returns_a_partial_set(
    monkeypatch, break_at
):
    a, vendor, _ = setup(monkeypatch)
    first = [{"id": 1, "email_or_domain": "a@example.com"}]
    second = {
        "error": js({"x": 1}, 500),
        "repeat": js(first),
        "no-value": js([{"id": 2}]),
        "shape": js({"unexpected": True}),
    }[break_at]
    seen = []

    def pages(req):
        seen.append(1)
        return js(first) if len(seen) == 1 else second

    vendor.override[("GET", "/leads/get-domain-block-list")] = pages
    out = run(a.dnc_values())
    assert isinstance(out, str) and is_error(out)


def test_the_single_global_list_has_the_saleshandy_shape_and_the_engine_can_parse_it(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    vendor.block = [
        {"id": 1, "email_or_domain": "Mia@Example.com"},
        {"id": 2, "email_or_domain": "example.org"},
    ]
    assert ok_payload(run(a.list_dnc_lists()))[0]["id"] == "global"
    one = json.loads(run(a.get_dnc_items("global", page=1, page_size=1)))
    meta = {"totalItems": 2, "currentPage": 1, "itemsPerPage": 1, "totalPages": 2, "itemCount": 1}
    assert one["payload"]["meta"] == meta
    full = json.loads(run(a.get_dnc_items("global")))
    assert suppression.normalize_dnc_payload(full) == ({"mia@example.com"}, {"example.org"})
    assert is_error(run(a.get_dnc_items("other")))
    assert is_error(run(a.get_dnc_items("global", item_type="x")))


# ── the key never leaves ───────────────────────────────────────────────────────────────────────────────────


def _echo(req):
    return js({"status": "DRAFTED", "echo": str(req.url), "id": 42, "name": "x", "data": []})


def test_the_key_never_appears_in_any_output_error_log_or_repr(monkeypatch, caplog):
    a, vendor, rec = setup(monkeypatch)
    for key in (("GET", "/campaigns/42"), ("GET", "/campaigns"), ("POST", "/campaigns/create")):
        vendor.override[key] = _echo
    outputs = []
    with caplog.at_level(logging.DEBUG):
        outputs += [
            run(a.list_sequences()),
            run(a.campaign_state("42")),
            run(a.get_sequence_settings("42")),
        ]
        outputs += [run(a.create_sequence("Acme test"))]
        vendor.override.clear()
        vendor.override[("GET", "/campaigns/42/sequences")] = boom("cannot reach")
        vendor.override[("POST", "/campaigns/42/leads")] = boom("cannot reach")
        outputs += [run(a.campaign_copy("42")), run(a.enroll("42", [{"Email": mail(1)}]))]
        vendor.override.clear()
        outputs += [run(a.dnc_add([mail(1)])), run(a.dnc_values()), run(a.get_dnc_items("global"))]
        outputs += [run(a.list_email_accounts()), run(a.request("DELETE", "/campaigns/42"))]
        vendor.override[("GET", "/campaigns/42/analytics")] = lambda r: js({"u": str(r.url)}, 500)
        outputs += [run(a.get_sequence_stats("42")), run(a.enroll("42", "x"))]
    blob = "\n".join([*map(repr, outputs), caplog.text, repr(a), str(a)])
    assert rec.requests and not any(form in blob for form in FORMS)
    assert any(r.url.params["api_key"] == KEY for r in rec.requests)  # on the wire, and only there


def test_a_tool_never_raises_even_if_the_transport_does(monkeypatch):
    a, vendor, _ = setup(monkeypatch)

    def explode(req):
        raise RuntimeError(f"boom {req.url}")

    vendor.override[("GET", "/campaigns")] = explode
    out = run(a.list_sequences())
    assert is_error(out) and "RuntimeError" in out and not any(f in out for f in FORMS)
    assert is_error(run(SmartleadAdapter(api_key=None).list_sequences()))
