"""Instantly reads: the block list, stats, accounts, campaigns, inbox and the 20-a-minute bucket, in
the shapes the engine's consumers parse. Expectations are literals.
"""

from __future__ import annotations

import json

import pytest

from agent.mcp.sequencer.adapter import (
    RateLimiter,
)
from agent.mcp.sequencer.adapters.instantly import InstantlyAdapter
from gtm_core import suppression
from gtm_core.optout_watch import find_optouts_in_thread, thread_id_of, thread_ts
from gtm_core.sequencer_stats_read import figures, sequence_rows
from gtm_core.sequencer_vocab import is_error
from tests.unit.sequencer.instantly_support import (
    CID,
    KEY,
    MAIL,
    SLEPT,
    Fake,
    R,
    body,
    no_sleep,  # noqa: F401
    rig,
    run,
    step,
)

# ── the block list ───────────────────────────────────────────────────────────────────────────────────────


def entries(n, start=0):
    return [
        {"id": f"e{i}", "bl_value": f"P{i}@Example.com ", "is_domain": False}
        for i in range(start, start + n)
    ]


def test_dnc_values_pages_to_the_end_and_normalises(monkeypatch):
    def page(req):
        cursor = req.url.params.get("starting_after")
        assert req.url.params["limit"] == "100"
        if cursor is None:
            return R({"items": entries(100), "next_starting_after": "e99"})
        assert cursor == "e99"
        return R(
            {
                "items": [{"id": "d1", "bl_value": "ACME.example", "is_domain": True}]
                + entries(2, 100)
            }
        )

    a, _f, rec = rig(monkeypatch, Fake().on("GET", "/block-lists-entries", page))
    values = run(a.dnc_values())
    assert len(rec.requests) == 2 and len(values) == 103
    assert {"p0@example.com", "p101@example.com", "@acme.example"} <= values


def test_a_full_last_page_with_no_cursor_is_probed_before_it_counts_as_complete(monkeypatch):
    def page(req):
        if req.url.params.get("starting_after") is None:
            return R({"items": entries(100)})
        assert req.url.params["starting_after"] == "e99"
        return R({"items": []})

    a, _f, rec = rig(monkeypatch, Fake().on("GET", "/block-lists-entries", page))
    assert len(run(a.dnc_values())) == 100 and len(rec.requests) == 2


@pytest.mark.parametrize(
    "script",
    [
        [R({"items": entries(100), "next_starting_after": "e99"}), R({}, 500)],  # fails on page 2
        [R({"items": entries(100), "next_starting_after": "e99"}), R({"items": entries(100), "next_starting_after": "e99"})],
        [R({"items": entries(100), "next_starting_after": "e99"}), R({"nothing": 1})],
        [R({"items": [{"id": "e1", "is_domain": False}]})],  # an entry without a value
        [R({"items": [{"bl_value": "p@example.com"}] * 100})],  # a full page whose last item has no id
        [R([1, 2])],
        [R({"items": entries(100), "next_starting_after": f"c{n}"}) for n in range(1)],  # cap: never ends
    ],
)  # fmt: skip
def test_dnc_values_refuses_an_incomplete_read(monkeypatch, script):
    a, _f, _r = rig(monkeypatch, Fake().on("GET", "/block-lists-entries", *script))
    out = run(a.dnc_values())
    assert isinstance(out, str) and is_error(out)


def test_dnc_items_and_lists_have_the_saleshandy_shape(monkeypatch):
    fake = Fake().on(
        "GET",
        "/block-lists-entries",
        {"items": entries(3) + [{"id": "d", "bl_value": "acme.example", "is_domain": True}]},
    )
    a, _f, _r = rig(monkeypatch, fake)  # fmt: skip
    lists = json.loads(run(a.list_dnc_lists()))["payload"]
    assert [item["id"] for item in lists] == ["workspace-block-list"]
    raw = run(a.get_dnc_items("workspace-block-list", page_size=3))
    node = json.loads(raw)["payload"]
    assert node["meta"] == {
        "totalItems": 4,
        "currentPage": 1,
        "itemsPerPage": 3,
        "totalPages": 2,
        "itemCount": 3,
    }
    emails, domains = suppression.normalize_dnc_payload(json.loads(raw))
    assert emails == {"p0@example.com", "p1@example.com", "p2@example.com"} and domains == set()
    only = json.loads(run(a.get_dnc_items("workspace-block-list", item_type="domain")))["payload"]
    assert [d["value"] for d in only["dncListDetails"]] == ["acme.example"]
    for bad in (
        {"dnc_list_id": "other"},
        {"dnc_list_id": "workspace-block-list", "item_type": "x"},
    ):
        assert is_error(run(a.get_dnc_items(**bad)))


# ── reads: shapes the engine's consumers parse ───────────────────────────────────────────────────────────


def test_stats_parse_with_the_stats_reader(monkeypatch):
    row = {"campaign_id": CID, "campaign_name": "Q1", "leads_count": 40, "contacted_count": 30, "emails_sent_count": 50,
           "bounced_count": 2, "unsubscribed_count": 1, "reply_count_unique": 4}  # fmt: skip
    a, _f, rec = rig(monkeypatch, Fake().on("GET", "/campaigns/analytics", [row]))
    payload = json.loads(run(a.get_sequence_stats(CID)))
    assert rec.requests[0].url.params["id"] == CID
    fig = figures(sequence_rows(payload, "t")[0], "t", need_emails=True)
    assert (
        fig.total,
        fig.contacted,
        fig.unsubscribed,
        fig.replied,
        fig.delivered,
        fig.bounced,
    ) == (40, 30, 1, 4, 48, 2)
    assert fig.sent == 50
    for broken in (
        [{**row, "leads_count": None}],
        [{**row, "campaign_id": "other"}],
        [],
        [{**row, "bounced_count": True}],
    ):
        a, _f, _r = rig(monkeypatch, Fake().on("GET", "/campaigns/analytics", broken))
        assert is_error(run(a.get_sequence_stats(CID)))


def test_consolidated_stats_lists_only_flagged_leads_and_reports_scope(monkeypatch):
    def leads(req):
        flt = body(req)["filter"]
        assert body(req)["limit"] == 100 and body(req)["campaign"] == CID
        lead = {"id": "l1", "campaign": CID, "email": "P1@Example.com", "timestamp_last_contact": "2026-10-20T10:00:00Z", "last_contacted_from": MAIL, "status": -2 if "UNSUB" in flt else -1}  # fmt: skip
        return R({"items": [lead, {"id": "l2", "email": None, "status": -2}]})

    a, _f, rec = rig(monkeypatch, Fake().on("POST", "/leads/list", leads))
    data = json.loads(run(a.get_consolidated_stats(sequence_ids=[CID])))["payload"]
    flags = sorted((r["Unsubscribed"], r["Bounced"]) for r in data["data"])
    assert (
        flags == [("No", "Yes"), ("Yes", "No")]
        and data["hasMore"] is False
        and data["skippedNoEmail"] == 2
    )
    assert (
        data["data"][0]["Recipient Email"] == "p1@example.com"
        and data["data"][0]["Sequence Id"] == CID
    )
    assert [body(r)["filter"] for r in rec.requests] == [
        "FILTER_VAL_UNSUBSCRIBED",
        "FILTER_VAL_BOUNCED",
    ]
    out_of_range = json.loads(run(a.get_consolidated_stats("2026-11-01", "", [CID])))["payload"]
    assert out_of_range["data"] == [] and out_of_range["dateFilterApplied"] is True
    assert is_error(run(a.get_consolidated_stats("yesterday"))) and is_error(
        run(a.get_consolidated_stats("", "", ["x"]))
    )


@pytest.mark.parametrize(
    ("status", "active"),
    [(0, False), (2, False), (3, False), (1, True), (4, True), (-1, True), (-2, True), (-99, True),
     ("1", True), ("paused", True), (None, True), (2.0, True), (False, True)],
)  # fmt: skip
def test_a_campaign_is_inactive_only_for_the_exact_draft_paused_or_completed_ints(
    monkeypatch, status, active
):
    row = {"id": CID, "name": "A", "status": status}
    a, _f, _r = rig(monkeypatch, Fake().on("GET", "/campaigns", {"items": [row]}))
    assert json.loads(run(a.list_sequences()))["payload"][0]["active"] is active


def test_accounts_and_campaign_lists_page_and_map(monkeypatch):
    fake = Fake().on(
        "GET", "/accounts", {"items": [{"email": MAIL, "status": 1, "stat_warmup_score": 98}]}
    )
    page1 = {"items": [{"id": CID, "name": "A", "status": 1, "sequences": [{"steps": [step(), step()]}]}, {"id": CID[:-1] + "7", "name": "B", "status": 0}], "next_starting_after": "cur1"}  # fmt: skip
    fake.on(
        "GET",
        "/campaigns",
        lambda req: (
            R(page1)
            if "starting_after" not in req.url.params
            else R({"items": [{"id": CID[:-1] + "8", "name": "C", "status": 2}]})
        ),
    )
    a, _f, rec = rig(monkeypatch, fake)
    acc = json.loads(
        run(a.list_email_accounts(page=3, page_size=10, sort_by_key="health-score", sort="ASC"))
    )["payload"]
    assert acc["emails"][0] == {
        "id": MAIL,
        "fromEmail": MAIL,
        "status": 1,
        "healthScore": 98,
        "warmupStatus": None,
        "dailyLimit": None,
    }
    params = rec.requests[0].url.params
    assert (params["skip"], params["limit"], params["sort_by"], params["sort_order"]) == (
        "20",
        "10",
        "stat_warmup_score",
        "asc",
    )
    rows = json.loads(run(a.list_sequences(page_size=2)))["payload"]
    assert [(r["title"], r["active"], len(r["steps"])) for r in rows] == [
        ("A", True, 2),
        ("B", False, 0),
    ]
    third = json.loads(run(a.list_sequences(page=2, page_size=2)))[
        "payload"
    ]  # cursor remembered from page 1
    assert [(r["title"], r["active"]) for r in third] == [("C", False)]
    assert [r.url.params.get("starting_after") for r in rec.requests[1:]] == [None, "cur1"]
    assert is_error(run(a.list_sequences(page=0))) and is_error(
        run(a.list_email_accounts(page_size=0))
    )


def test_inbox_threads_and_a_thread_read_with_the_opt_out_matcher(monkeypatch):
    inbound = {"id": "m2", "thread_id": "t1", "subject": "Re: Hello", "from_address_email": "p1@example.com", "eaccount": MAIL, "lead": "p1@example.com", "lead_id": "l1", "timestamp_email": "2026-10-21T08:00:00Z", "body": {"text": "Please unsubscribe me."}, "i_status": -1, "is_unread": 1, "campaign_id": CID}  # fmt: skip
    ours = {**inbound, "id": "m1", "from_address_email": MAIL, "eaccount": MAIL, "body": {"text": "unsubscribe link below"}, "timestamp_email": "2026-10-20T08:00:00Z"}  # fmt: skip
    fake = Fake().on("GET", "/emails", lambda r: R({"items": [ours, inbound]}))
    a, _f, rec = rig(monkeypatch, fake)
    listed = json.loads(
        run(a.get_inbox_threads(unread_only=True, category_ids=["-1"], page_size=2))
    )["payload"]
    query = rec.requests[0].url.params
    assert (query["email_type"], query["is_unread"], query["i_status"], query["limit"]) == (
        "received",
        "true",
        "-1",
        "2",
    )
    item = listed["items"][1]
    assert (
        len(listed["items"]) == 2
        and thread_id_of(item) == "t1"
        and thread_ts(item) == "2026-10-21T08:00:00Z"
    )
    assert (item["categoryId"], item["sentiment"], item["isRead"]) == (6, "negative", False)
    thread = json.loads(run(a.get_thread("t1")))["payload"]
    assert rec.requests[-1].url.params["search"] == "thread:t1"
    match = find_optouts_in_thread(
        thread
    )  # our own outbound "unsubscribe" text is not the prospect's
    assert match is not None and match.message_ts == "2026-10-21T08:00:00Z"
    assert [m["fromProspectId"] for m in thread["messages"]] == [None, "l1"]
    for bad in ("", "t 1", "t1&x", "a" * 129, None):
        assert is_error(run(a.get_thread(bad)))
    assert is_error(run(a.get_inbox_threads(category_ids=["1", "2"]))) and is_error(
        run(a.get_inbox_threads(category_ids=["7"]))
    )
    other = Fake().on("GET", "/emails", {"items": [{**inbound, "thread_id": "t9"}]})
    a, _f, _r = rig(monkeypatch, other)
    assert is_error(run(a.get_thread("t1")))


def test_category_definitions_are_static_and_read_nothing(monkeypatch):
    a, _f, rec = rig(monkeypatch)
    cats = json.loads(run(a.get_unibox_categories()))["payload"]["items"]
    outs = json.loads(run(a.get_outcomes()))["payload"]["items"]
    assert [c["key"] for c in cats][:3] == ["interested", "meeting_booked", "meeting_completed"]
    assert {o["id"] for o in outs} == {
        "1",
        "2",
        "3",
        "4",
        "0",
        "-1",
        "-2",
        "-3",
        "-4",
    } and rec.requests == []


# ── the 20-a-minute inbox bucket ─────────────────────────────────────────────────────────────────────────


class Scripted(RateLimiter):
    def __init__(self, delays):
        self.delays, self.calls = list(delays), []

    async def acquire(self, provider: str, cost: int = 1) -> float:
        self.calls.append(provider)
        return self.delays.pop(0) if self.delays else 0.0


def test_inbox_reads_wait_on_their_own_bucket_and_other_routes_do_not(monkeypatch):
    fake = Fake().on("GET", "/emails", {"items": []}).on("GET", "/accounts", {"items": []})
    emails = Scripted([3.0, 3.0, 0.0])
    a, _f, rec = rig(monkeypatch, fake, emails_limiter=emails)
    run(a.list_email_accounts())
    assert emails.calls == []
    run(a.get_inbox_threads())
    assert (
        emails.calls == ["instantly:emails"] * 3 and SLEPT == [3.0, 3.0] and len(rec.requests) == 2
    )
    never = Scripted([5.0] * 20)
    a, _f, rec = rig(monkeypatch, fake, emails_limiter=never)
    out = run(a.get_inbox_threads())
    assert is_error(out) and "20 reads a minute" in out and rec.requests == []


def test_the_default_inbox_bucket_is_per_key_and_shared_across_instances():
    a, b, c = (
        InstantlyAdapter(api_key=KEY),
        InstantlyAdapter(api_key=KEY),
        InstantlyAdapter(api_key=KEY + "x"),
    )
    assert a._emails_limiter is b._emails_limiter and a._emails_limiter is not c._emails_limiter
    assert a._emails_limiter._capacity == 18.0  # under the vendor's 20 a minute
