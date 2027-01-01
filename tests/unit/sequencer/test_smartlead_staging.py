"""Smartlead staging: create, steps (read-modify-write), the virtual schedule, settings, mailboxes."""

from __future__ import annotations

import json

import pytest

from gtm_core.sequencer_vocab import is_error
from tests.unit.sequencer.smartlead_support import (
    API,
    js,
    ok_payload,
    run,
    setup,
    slots,
    step_args,
)


def test_create_sequence_creates_attaches_schedules_and_confirms_the_status(monkeypatch):
    a, _, rec = setup(monkeypatch)
    schedule = ok_payload(run(a.create_schedule("Weekdays", "Europe/London", slots())))
    assert schedule["virtual"] is True and rec.requests == []  # a virtual schedule sends nothing
    payload = ok_payload(run(a.create_sequence("Acme test", ["7", 8], schedule["id"])))
    assert payload == {"sequenceId": "42", "title": "Acme test", "status": "DRAFTED"}
    sent = [
        (r.method, r.url.path.removeprefix(API), json.loads(r.content) if r.content else None)
        for r in rec.requests
    ]
    window = {"timezone": "Europe/London", "days": [1, 2, 3, 4, 5]}
    window |= {"start_hour": "09:00", "end_hour": "17:30"}
    assert sent == [
        ("POST", "/campaigns/create", {"name": "Acme test"}),
        ("POST", "/campaigns/42/email-accounts", {"email_account_ids": [7, 8]}),
        ("POST", "/campaigns/42/schedule", {"schedule": window}),
        ("GET", "/campaigns/42", None),
    ]


def test_create_sequence_refuses_a_campaign_that_does_not_come_back_non_sending(monkeypatch):
    a, _, _ = setup(monkeypatch, status="ACTIVE")
    out = run(a.create_sequence("Acme test"))
    assert is_error(out) and "was created but its status" in out


def test_a_failure_after_the_campaign_exists_says_so_and_names_the_campaign(monkeypatch):
    a, vendor, _ = setup(monkeypatch)
    vendor.override[("POST", "/campaigns/42/email-accounts")] = lambda r: js({"e": 1}, 400)
    out = run(a.create_sequence("Acme test", ["7"]))
    assert is_error(out) and "campaign 42 was created (not sending)" in out and "HTTP 400" in out


@pytest.mark.parametrize("title", ["", "   ", "x" * 256, None])
def test_create_sequence_refuses_a_bad_title_with_zero_requests(monkeypatch, title):
    a, _, rec = setup(monkeypatch)
    assert is_error(run(a.create_sequence(title))) and rec.requests == []


def test_create_schedule_refuses_what_smartlead_cannot_represent(monkeypatch):
    a, _, rec = setup(monkeypatch)
    two_windows = slots()
    two_windows[1]["slots"] = two_windows[1]["slots"] * 2
    different = slots()
    different[2]["slots"] = [{"start": {"hour": 8, "minute": 0}, "end": {"hour": 12, "minute": 0}}]
    backwards = slots()
    for day in backwards:
        day["slots"] = [{"start": {"hour": 17, "minute": 0}, "end": {"hour": 9, "minute": 0}}]
    for bad in (two_windows, different, backwards, [{"day": 0, "slots": []}] * 7, slots()[:6]):
        assert is_error(run(a.create_schedule("S", "Europe/London", bad)))
    for tz in ("../etc", "", None, "Europe/London; DROP"):
        assert is_error(run(a.create_schedule("S", tz, slots())))
    assert is_error(run(a.create_schedule(" ", "Europe/London", slots())))
    assert rec.requests == []
    assert not is_error(run(a.create_schedule("S", "Europe/London", slots((0, 6)))))


def test_add_sequence_step_is_a_read_modify_write_that_keeps_ids_and_computes_delays(monkeypatch):
    a, _, rec = setup(monkeypatch)
    first = ok_payload(run(a.add_sequence_step(**step_args("One", "<p>1</p>", 1))))
    second = ok_payload(run(a.add_sequence_step(**step_args("Two", "<p>2</p>", 4))))
    assert (first["seqNumber"], second["seqNumber"]) == (1, 2)
    posts = [json.loads(r.content) for r in rec.requests if r.method == "POST"]
    assert [s["id"] for s in posts[0]["sequences"]] == [None]
    kept, new = posts[1]["sequences"]
    assert kept["id"] == int(first["stepId"]) and new["id"] is None
    assert [s["seq_delay_details"]["delay_in_days"] for s in posts[1]["sequences"]] == [0, 3]
    assert new == {
        "id": None,
        "seq_number": 2,
        "subject": "Two",
        "email_body": "<p>2</p>",
        "seq_delay_details": {"delay_in_days": 3},
    }
    copy = run(a.campaign_copy("42"))
    assert [c["variants"] for c in copy] == [
        [{"subject": "One", "content": "<p>1</p>"}],
        [{"subject": "Two", "content": "<p>2</p>"}],
    ]


def _variants(*pairs, **extra):
    return [{"payload": {"subject": s, "content": c, **extra}} for s, c in pairs]


@pytest.mark.parametrize(
    "args",
    [
        {"step_type": "LinkedInMessage"},
        {"step_type": "email"},
        {"variants": []},
        {"variants": _variants(("a", "b"), ("c", "d"))},
        {"variants": _variants(("a", "b"), preheader="p")},
        {"variants": _variants(("a", ""))},
        {"absolute_days": 0},
        {"absolute_days": True},
        {"sequence_id": "../1"},
        {"sequence_id": "1 2"},
    ],
)
def test_add_sequence_step_refuses_non_email_and_unrepresentable_steps_with_zero_requests(
    monkeypatch, args
):
    a, _, rec = setup(monkeypatch)
    assert is_error(run(a.add_sequence_step(**{**step_args(), **args}))) and rec.requests == []


def test_a_step_may_not_run_before_the_previous_one(monkeypatch):
    a, _, _ = setup(monkeypatch)
    assert is_error(run(a.add_sequence_step(**step_args(days=2))))  # the first step is day 1
    assert not is_error(run(a.add_sequence_step(**step_args(days=1))))
    assert not is_error(run(a.add_sequence_step(**step_args(days=5))))
    assert is_error(run(a.add_sequence_step(**step_args(days=3))))
    assert is_error(run(a.add_sequence_step(**step_args(days=5 + 366))))


def test_a_step_with_ab_variants_already_in_smartlead_is_not_flattened(monkeypatch):
    a, vendor, rec = setup(monkeypatch)
    run(a.add_sequence_step(**step_args()))
    other = {"id": 1, "variant_name": "B", "subject": "Other", "email_body": "<p>x</p>"}
    vendor.steps[0]["sequence_variants"].append(other)
    posts = len([r for r in rec.requests if r.method == "POST"])
    assert is_error(run(a.add_sequence_step(**step_args(days=3))))
    assert len([r for r in rec.requests if r.method == "POST"]) == posts  # nothing was rewritten
    assert len(run(a.campaign_copy("42"))[0]["variants"]) == 2


def test_the_ab_variant_tool_is_refused_and_a_step_count_mismatch_is_reported(monkeypatch):
    a, vendor, rec = setup(monkeypatch)
    out = run(a.add_step_variant("42", "1", "Email", {"subject": "a", "content": "b"}))
    assert is_error(out) and rec.requests == []
    vendor.override[("POST", "/campaigns/42/sequences")] = lambda r: js({"ok": True})  # not stored
    assert "now holds 0 steps" in run(a.add_sequence_step(**step_args()))


def test_a_follow_up_whose_delay_cannot_be_read_is_not_rewritten_blind(monkeypatch):
    a, vendor, rec = setup(monkeypatch)
    vendor.steps = [
        {"id": 1, "seq_number": 1, "subject": "a", "email_body": "b"},
        {"id": 2, "seq_number": 2, "subject": "c", "email_body": "d"},  # no delay field
    ]
    out = run(a.add_sequence_step(**step_args(days=9)))
    assert is_error(out) and "delay cannot be read" in out
    assert not any(r.method == "POST" for r in rec.requests)
    vendor.steps[1]["seq_delay_details"] = {"delayInDays": 3}  # the other documented spelling
    assert not is_error(run(a.add_sequence_step(**step_args(days=9))))


@pytest.mark.parametrize("status", ["ACTIVE", "STOPPED", "ARCHIVED", "START", None])
def test_staging_never_edits_a_campaign_that_is_not_draft_or_paused(monkeypatch, status):
    a, _, rec = setup(monkeypatch, status=status)
    settings = [{"code": "send_as_plain_text", "value": True}]
    for out in (
        run(a.add_sequence_step(**step_args())),
        run(a.update_sequence_settings("42", settings)),
        run(a.add_email_accounts_to_sequence("42", ["7"])),
    ):
        assert is_error(out) and "not DRAFTED or PAUSED" in out
    assert [r.method for r in rec.requests] == ["GET", "GET", "GET"]


def _one(code, value):
    return [{"code": code, "value": value}]


@pytest.mark.parametrize(
    "settings",
    [
        _one("status", "START"),
        _one("client_id", 1),
        _one("stop_lead_settings", "NEVER"),
        _one("stop_lead_settings", "OPEN_AN_EMAIL"),
        _one("track_settings", ["DONT_TRACK_REPLY_TO_AN_EMAIL"]),
        _one("send_as_plain_text", "true"),
        _one("follow_up_percentage", 101),
        _one("follow_up_percentage", True),
        [{"code": "name"}],
        _one("send_as_plain_text", True) + _one("send_as_plain_text", False),
        "x",
        _one("out_of_office_detection_settings", {"other": True}),
    ],
)
def test_update_settings_refuses_anything_off_the_allowlist_with_no_write(monkeypatch, settings):
    a, _, rec = setup(monkeypatch)
    assert is_error(run(a.update_sequence_settings("42", settings)))
    assert not any(r.method == "POST" for r in rec.requests)


def test_update_settings_writes_the_allowlisted_body_and_the_schedule(monkeypatch):
    a, _, rec = setup(monkeypatch)
    sid = ok_payload(run(a.create_schedule("S", "Europe/London", slots())))["id"]
    settings = _one("stop_lead_settings", "REPLY_TO_AN_EMAIL")
    settings += _one("track_settings", ["DONT_TRACK_EMAIL_OPEN"])
    settings += _one("unsubscribe_text", "Reply STOP")
    ooo = {"ignoreOOOasReply": True, "reactivateOOOwithDelay": 3}
    settings += _one("out_of_office_detection_settings", ooo)
    assert not is_error(run(a.update_sequence_settings("42", settings, sid)))
    posts = {
        r.url.path.removeprefix(API): json.loads(r.content)
        for r in rec.requests
        if r.method == "POST"
    }
    assert posts["/campaigns/42/settings"] == {
        "stop_lead_settings": "REPLY_TO_AN_EMAIL",
        "track_settings": ["DONT_TRACK_EMAIL_OPEN"],
        "unsubscribe_text": "Reply STOP",
        "out_of_office_detection_settings": ooo,
    }
    assert posts["/campaigns/42/schedule"]["schedule"]["days"] == [1, 2, 3, 4, 5]
    assert is_error(run(a.update_sequence_settings("42", [], "slsched1.garbage")))
    assert is_error(run(a.update_sequence_settings("42", [])))


@pytest.mark.parametrize("accounts", [[], None, ["x"], ["1; DROP"], [True], list(range(101)), "7"])
def test_attaching_mailboxes_refuses_bad_ids_with_zero_requests(monkeypatch, accounts):
    a, _, rec = setup(monkeypatch)
    assert is_error(run(a.add_email_accounts_to_sequence("42", accounts))) and rec.requests == []


def test_attaching_mailboxes_posts_the_numeric_ids(monkeypatch):
    a, _, rec = setup(monkeypatch)
    assert not is_error(run(a.add_email_accounts_to_sequence("42", ["7", 7, "8"])))
    (post,) = [r for r in rec.requests if r.method == "POST"]
    assert post.url.path == f"{API}/campaigns/42/email-accounts"
    assert json.loads(post.content) == {"email_account_ids": [7, 8]}
