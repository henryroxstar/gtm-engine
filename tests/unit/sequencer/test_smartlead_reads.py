"""Smartlead reads: every output has the Saleshandy shape the engine's consumers parse, normalised in the
adapter, and an unreadable or incomplete read is an error rather than a smaller answer."""

from __future__ import annotations

import json

from gtm_core.optout_watch import find_optouts_in_thread, thread_id_of
from gtm_core.sequencer_stats_read import consolidated_emails, figures, sequence_rows
from gtm_core.sequencer_vocab import is_error
from tests.unit.sequencer.smartlead_support import js, mail, ok_payload, run, setup


def test_list_sequences_rows_carry_id_title_active_and_the_raw_status(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    rows = ok_payload(run(a.list_sequences()))
    assert rows == [
        {"id": "42", "title": "Acme test", "active": False, "status": "DRAFTED"},
        {"id": "43", "title": "Other", "active": True, "status": "ACTIVE"},
    ]
    assert [r["id"] for r in ok_payload(run(a.list_sequences(sequence_name="oth")))] == ["43"]
    wrapped = js({"campaigns": [{"id": 5, "name": "N"}]})
    vendor.override[("GET", "/campaigns")] = lambda r: wrapped
    assert (
        ok_payload(run(a.list_sequences()))[0]["active"] is True
    )  # a missing status is not paused
    assert is_error(run(a.list_sequences(page=0)))


def test_stats_reach_the_engine_readers_and_missing_counters_are_not_zero_filled(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    row = sequence_rows(json.loads(run(a.get_sequence_stats("42"))), "stats")[0]
    fig = figures(row, "stats", need_emails=True)
    assert (fig.total, fig.contacted, fig.unsubscribed) == (150, 100, 2)
    assert (fig.delivered, fig.bounced, fig.replied) == (114, 6, 9)
    nothing = js({"id": 42, "name": "x"})
    vendor.override[("GET", "/campaigns/42/analytics")] = lambda r: nothing
    assert is_error(run(a.get_sequence_stats("42")))
    partial = js({"total_count": 5})
    vendor.override[("GET", "/campaigns/42/analytics")] = lambda r: partial
    only = ok_payload(run(a.get_sequence_stats("42")))
    assert only["prospects"] == [{"total": 5}] and only["emails"] == {"status": {}}


def test_consolidated_stats_parse_with_yes_no_flags_and_two_passes_per_campaign(monkeypatch):
    a, _, rec = setup(monkeypatch)
    body = json.loads(run(a.get_consolidated_stats(sequence_ids=["42"], start_date="2026-10-01")))
    emails, dupes = consolidated_emails([body], "stats")
    flags = {(e.recipient, e.step): (e.unsubscribed, e.replied) for e in emails}
    assert flags == {
        ("mia@example.com", 1): (False, False),
        ("mia@example.com", 2): (True, False),
        ("raj@example.com", 1): (False, True),
    }
    assert dupes == 0
    stats = [r for r in rec.requests if r.url.path.endswith("/statistics")]
    assert {r.url.params.get("email_status") for r in stats} == {None, "unsubscribed"}
    assert all(r.url.params["sent_time_start_date"] == "2026-10-01" for r in stats)
    assert is_error(run(a.get_consolidated_stats(start_date="yesterday")))
    assert is_error(run(a.get_consolidated_stats(sequence_ids=["x"])))


def test_a_statistics_row_missing_a_joined_field_refuses_the_read(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    row = {
        "lead_email": mail(1),
        "sequence_number": 1,
        "sent_time": "2026-10-20",
        "is_replied": False,
    }
    vendor.stats = [row]  # no is_bounced
    assert is_error(run(a.get_consolidated_stats(sequence_ids=["42"])))


def _items(n):
    return [
        {
            "campaign_lead_map_id": str(9000 + i),
            "lead": {"email": mail(i)},
            "last_message": {"subject": "Re", "received_at": f"2026-10-21T10:{i % 60:02d}:00Z"},
        }
        for i in range(n)
    ]


def test_inbox_pages_the_vendor_twenty_at_a_time_so_a_page_of_100_is_never_silently_short(
    monkeypatch,
):
    a, vendor, rec = setup(monkeypatch)
    vendor.inbox = _items(130)
    got = ok_payload(run(a.get_inbox_threads(page=1, page_size=100)))
    assert len(got["items"]) == 100 and got["meta"]["totalItems"] == 130
    bodies = [json.loads(r.content) for r in rec.requests]
    assert max(b["limit"] for b in bodies) == 20
    assert [b["offset"] for b in bodies] == [0, 20, 40, 60, 80]
    assert len(ok_payload(run(a.get_inbox_threads(page=2, page_size=100)))["items"]) == 30
    item = got["items"][0]
    assert thread_id_of(item) == "9000" and item["senderEmail"] == mail(0) and item["sentAt"]
    assert is_error(run(a.get_inbox_threads(unread_only=True)))
    assert is_error(run(a.get_inbox_threads(page_size=101)))


def test_an_inbox_that_repeats_a_thread_between_pages_is_refused(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    page = js({"messages": _items(20), "total_count": 40})
    vendor.override[("POST", "/master-inbox/inbox-replies")] = lambda r: page
    assert is_error(run(a.get_inbox_threads(page=1, page_size=40)))


def test_a_thread_reaches_the_opt_out_matcher_and_only_the_inbound_message_counts(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    payload = ok_payload(run(a.get_thread("9001")))
    assert [m.get("fromProspectId") is not None for m in payload["messages"]] == [False, True]
    match = find_optouts_in_thread(payload)
    assert match is not None and match.email == "mia@example.com" and match.direction_known
    outbound = js({"message_history": [{"direction": "outbound", "body": "unsubscribe me"}]})
    vendor.override[("GET", "/master-inbox/9001")] = lambda r: outbound
    assert find_optouts_in_thread(ok_payload(run(a.get_thread("9001")))) is None
    empty = js({"campaign_lead_map_id": "9001"})
    vendor.override[("GET", "/master-inbox/9001")] = lambda r: empty
    assert is_error(run(a.get_thread("9001"))) and is_error(run(a.get_thread("not-a-number")))


def test_definitions_and_mailboxes_are_whitelisted_and_never_carry_smtp_passwords(monkeypatch):
    a, _, _ = setup(monkeypatch)
    cats = ok_payload(run(a.get_unibox_categories()))["items"]
    assert cats == [
        {"id": 1, "key": "do_not_contact", "name": "Do Not Contact", "sentiment": "negative"}
    ]
    assert ok_payload(run(a.get_outcomes()))["items"][0]["id"] == 1
    raw = run(a.list_email_accounts())
    assert "password" not in raw and "secret" not in raw
    expected = {
        "id": "7",
        "fromEmail": "sales@example.com",
        "fromName": "",
        "type": "",
        "status": 1,
    }
    assert ok_payload(raw)["emails"][0] == expected
    assert is_error(run(a.list_email_accounts(status=1)))
    assert is_error(run(a.get_sequence_settings("42", code=3)))
    assert ok_payload(run(a.get_sequence_settings("42")))["id"] == 42


def test_read_settings_is_normalised_and_none_means_not_readable(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    assert run(a.read_settings("42")) == {
        "stop_on_reply": True,
        "unsubscribe_header": None,
        "unsubscribe_present": True,
        "mailbox_postal_address": {"7": None},
    }
    for value, expected in (("NEVER", False), ("OPENED_EMAIL", None), (None, None), (True, None)):
        vendor.stop = value
        assert run(a.read_settings("42"))["stop_on_reply"] is expected
    blank = js({"id": 42, "status": "DRAFTED", "unsubscribe_text": ""})
    vendor.override[("GET", "/campaigns/42")] = lambda r: blank
    result = run(a.read_settings("42"))
    assert result["unsubscribe_present"] is False and result["stop_on_reply"] is None
    odd = js({"oops": 1})
    vendor.override[("GET", "/campaigns/42/email-accounts")] = lambda r: odd
    assert isinstance(run(a.read_settings("42")), str)


def test_campaign_copy_lists_every_distinct_variant_and_an_unreadable_step_is_an_error(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    plain = {"id": 1, "seq_number": 2, "subject": "B", "email_body": "b", "sequence_variants": []}
    ab = {"id": 2, "seq_number": 1, "subject": "A", "email_body": "a"}
    ab["sequence_variants"] = [
        {"subject": "A", "email_body": "a"},
        {"subject": "A2", "email_body": "a2"},
    ]
    vendor.steps = [plain, ab]
    assert run(a.campaign_copy("42")) == [
        {
            "step_id": "2",
            "variants": [{"subject": "A", "content": "a"}, {"subject": "A2", "content": "a2"}],
        },
        {"step_id": "1", "variants": [{"subject": "B", "content": "b"}]},
    ]
    vendor.steps = [{"seq_number": 1}]
    assert is_error(run(a.campaign_copy("42")))
