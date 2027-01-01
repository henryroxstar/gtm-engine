"""Instantly staging: schedule, campaign, steps, variants, mailboxes, settings, and the read-back the
dispatcher compares. Expectations are literals.
"""

from __future__ import annotations

import json

import pytest

from agent.mcp.sequencer.adapters.instantly_common import SIGNATURE_BLOCK
from agent.mcp.sequencer.adapters.instantly_schedule import decode_schedule_id
from gtm_core.sequencer_vocab import is_error
from tests.unit.sequencer.instantly_support import (
    CID,
    MAIL,
    Fake,
    body,
    camp,
    no_sleep,  # noqa: F401
    rig,
    run,
    sched_id,
    slots,
    step,
)

# ── staging ──────────────────────────────────────────────────────────────────────────────────────────────


def test_create_schedule_makes_no_request_and_its_id_round_trips(monkeypatch):
    a, _f, rec = rig(monkeypatch)
    out = json.loads(run(a.create_schedule("Weekdays", "America/Detroit", slots())))
    sched = decode_schedule_id(out["payload"]["id"])
    assert rec.requests == []
    assert sched == {
        "schedules": [
            {
                "name": "Weekdays",
                "timing": {"from": "09:00", "to": "17:30"},
                "days": {
                    "0": True,
                    "1": True,
                    "2": True,
                    "3": True,
                    "4": True,
                    "5": False,
                    "6": False,
                },
                "timezone": "America/Detroit",
            }
        ]
    }  # Saleshandy Monday..Friday (1-5) -> vendor keys 0-4 (Monday-first, an open question)
    for bad in ("America/New_York", "UTC", "", None):
        assert is_error(run(a.create_schedule("x", bad, slots())))
    two = slots()
    two[1]["slots"] = two[1]["slots"] * 2
    assert is_error(run(a.create_schedule("x", "America/Detroit", two)))
    assert is_error(run(a.create_schedule("x", "America/Detroit", slots()[:6])))
    for forged in ("", "sched1:", "sched1:@@@", "sched1:" + "A" * 50, "plain", None):
        assert isinstance(decode_schedule_id(forged), str)


def test_create_sequence_posts_a_safe_body_then_reads_the_status_back(monkeypatch):
    fake = Fake().on("POST", "/campaigns", camp(1)).on("GET", f"/campaigns/{CID}", camp(0))
    a, _f, rec = rig(monkeypatch, fake)
    out = json.loads(run(a.create_sequence("Q1 outreach", [MAIL, MAIL], sched_id())))
    post, read = rec.requests
    sent = body(post)
    assert sent.pop("campaign_schedule")["schedules"][0]["timezone"] == "America/Detroit"
    assert (
        sent
        == {
            "name": "Q1 outreach",
            "email_list": [MAIL],
            "daily_limit": 30,
            "stop_on_reply": True,
            "stop_on_auto_reply": False,
            "insert_unsubscribe_header": True,
            "open_tracking": False,
            "link_tracking": False,
        }
        and "status" not in sent
    )
    assert (read.method, read.url.path) == ("GET", f"/api/v2/campaigns/{CID}")
    assert out["payload"] == {
        "sequenceId": CID,
        "title": "Q1 outreach",
        "status": 0,
    }  # the READ-BACK status


@pytest.mark.parametrize("status", [1, 3, "0", "paused", None, 0.0, False])
def test_create_sequence_stops_when_the_new_campaign_is_not_draft_or_paused(monkeypatch, status):
    fake = Fake().on("POST", "/campaigns", camp(0)).on("GET", f"/campaigns/{CID}", camp(status))
    a, _f, _r = rig(monkeypatch, fake)
    out = run(a.create_sequence("Q1", [], sched_id()))
    assert is_error(out) and CID in out and "Do not continue" in out


def test_create_sequence_refusals_make_no_request(monkeypatch):
    a, _f, rec = rig(monkeypatch)
    sid = sched_id()
    for args in (
        ("", [], sid),
        ("Q", [], ""),
        ("Q", [], "sched1:bad"),
        ("Q", ["nope"], sid),
        ("Q", "x", sid),
    ):
        assert is_error(run(a.create_sequence(*args)))
    assert rec.requests == []


def test_add_steps_compute_waits_and_patch_only_steps(monkeypatch):
    fake = Fake().on("GET", f"/campaigns/{CID}", camp(0, []), camp(2, [step()]))
    fake.on("PATCH", f"/campaigns/{CID}", camp(0))
    a, _f, rec = rig(monkeypatch, fake)
    v1 = [{"payload": {"subject": "Hello", "content": "Hi {{unsubscribe}}"}}]
    assert json.loads(run(a.add_sequence_step(CID, "Email", 1, v1)))["payload"]["stepId"] == "1"
    first = body(rec.requests[1])
    assert first == {"sequences": [{"steps": [{"type": "email", "delay": 0, "delay_unit": "days", "variants": [{"subject": "Hello", "body": "Hi {{unsubscribe}}" + SIGNATURE_BLOCK}]}]}]}  # fmt: skip
    run(a.add_sequence_step(CID, "email", 5, [{"subject": "Re", "content": "Again"}]))
    steps = body(rec.requests[3])["sequences"][0]["steps"]
    assert [s["delay"] for s in steps] == [4, 0] and steps[1]["variants"] == [
        {"subject": "Re", "body": "Again" + SIGNATURE_BLOCK}
    ]
    assert all("status" not in body(r) for r in rec.requests if r.method == "PATCH")


@pytest.mark.parametrize(
    ("args", "campaign"),
    [
        (("LinkedInMessage", 1, [{"subject": "s", "content": "c"}]), camp(0, [])),
        (("Email", 2, [{"subject": "s", "content": "c"}]), camp(0, [])),  # first step must be day 1
        (("Email", 2, [{"subject": "s", "content": "c", "preheader": "p"}]), camp(0, [])),
        (("Email", 1, [{"subject": "s", "content": ""}]), camp(0, [])),
        (("Email", 1, []), camp(0, [])),
        (("Email", 1, [{"subject": "s", "content": "c"}] * 27), camp(0, [])),
        (("Email", True, [{"subject": "s", "content": "c"}]), camp(0, [])),
        (
            ("Email", 3, [{"subject": "s", "content": "c"}]),
            camp(0, [step(delay=5), step(delay=0)]),
        ),  # the second step lands on day 6; day 3 is before it
        (
            ("Email", 9, [{"subject": "s", "content": "c"}]),
            camp(1, [step()]),
        ),  # Active: not editable
        (("Email", 9, [{"subject": "s", "content": "c"}]), camp("paused", [step()])),
    ],
)
def test_add_sequence_step_refusals_never_patch(monkeypatch, args, campaign):
    fake = Fake().on("GET", f"/campaigns/{CID}", campaign).on("PATCH", f"/campaigns/{CID}", camp())
    a, _f, rec = rig(monkeypatch, fake)
    assert is_error(run(a.add_sequence_step(CID, *args)))
    assert "PATCH" not in [r.method for r in rec.requests]


def test_add_step_variant_appends_and_refuses_what_it_cannot_store(monkeypatch):
    fake = (
        Fake()
        .on("GET", f"/campaigns/{CID}", camp(0, [step()]))
        .on("PATCH", f"/campaigns/{CID}", camp())
    )
    a, _f, rec = rig(monkeypatch, fake)
    out = json.loads(
        run(a.add_step_variant(CID, "1", "Email", {"subject": "B", "content": "Other"}))
    )
    assert out["payload"]["variantCount"] == 2
    variants = body(rec.requests[-1])["sequences"][0]["steps"][0]["variants"]
    assert variants[1] == {"subject": "B", "body": "Other" + SIGNATURE_BLOCK}
    patches = len([r for r in rec.requests if r.method == "PATCH"])
    pay = {"subject": "B", "content": "C"}
    for kw in (
        {"step_id": "9"},
        {"step_id": "x"},
        {"attachment_ids": ["a1"]},
        {"absolute_days": 3},
        {"step_type": "Call"},
    ):
        args = {"step_id": "1", "step_type": "Email", "payload": pay} | kw
        assert is_error(run(a.add_step_variant(CID, **args)))
    assert len([r for r in rec.requests if r.method == "PATCH"]) == patches


def test_mailboxes_and_settings_edits_are_narrow(monkeypatch):
    fake = Fake().on("GET", f"/campaigns/{CID}", camp(2)).on("PATCH", f"/campaigns/{CID}", camp())
    a, _f, rec = rig(monkeypatch, fake)
    run(a.add_email_accounts_to_sequence(CID, ["Sender2@Mail.example", MAIL.upper()]))
    assert body(rec.requests[-1]) == {"email_list": [MAIL, "Sender2@Mail.example"]}
    run(
        a.update_sequence_settings(
            CID,
            [{"name": "stop_on_reply", "value": False}, {"key": "daily_limit", "value": 20}],
            sched_id(),
        )
    )
    sent = body(rec.requests[-1])
    assert (
        sent["stop_on_reply"] is False and sent["daily_limit"] == 20 and "campaign_schedule" in sent
    )
    count = len(rec.requests)
    for bad in ([{"name": "status", "value": 1}], [{"name": "stop_on_reply", "value": "true"}], [{"name": "daily_limit", "value": True}],
                [{"name": "daily_limit", "value": 0}], [{"code": 3, "value": "1"}], [], "x", [5]):  # fmt: skip
        assert is_error(run(a.update_sequence_settings(CID, bad))), bad
    assert len(rec.requests) == count
    assert is_error(run(a.get_sequence_settings(CID, code=3)))
    assert is_error(run(a.add_email_accounts_to_sequence(CID, ["nope"])))


def test_an_active_campaign_is_never_edited(monkeypatch):
    fake = (
        Fake()
        .on("GET", f"/campaigns/{CID}", camp(1, [step()]))
        .on("PATCH", f"/campaigns/{CID}", camp())
    )
    a, _f, rec = rig(monkeypatch, fake)
    for out in (
        run(a.add_email_accounts_to_sequence(CID, [MAIL])),
        run(a.update_sequence_settings(CID, [{"name": "daily_limit", "value": 5}])),
        run(a.add_step_variant(CID, "1", "Email", {"subject": "B", "content": "C"})),
    ):
        assert is_error(out) and "not Draft or Paused" in out
    assert {r.method for r in rec.requests} == {"GET"}


# ── the read-back the dispatcher compares ────────────────────────────────────────────────────────────────


def test_campaign_copy_and_settings_read_back(monkeypatch):
    steps = [step(), {**step("S2", "No tag here"), "delay": 0}]
    a, _f, _r = rig(monkeypatch, Fake().on("GET", f"/campaigns/{CID}", camp(0, steps)))
    copy = run(a.campaign_copy(CID))
    assert copy == [
        {"step_id": "1", "variants": [{"subject": "Hello", "content": "Hi {{firstName}} {{unsubscribe}}", "disabled": False}]},
        {"step_id": "2", "variants": [{"subject": "S2", "content": "No tag here", "disabled": False}]},
    ]  # fmt: skip
    settings = run(a.read_settings(CID))
    assert settings == {
        "stop_on_reply": True,
        "unsubscribe_header": True,
        "unsubscribe_present": False,
        "mailbox_postal_address": {MAIL: None},
        "mailbox_postal_address_note": "step 1 does not include the mailbox signature "
        "({{accountSignature}}), so that email would carry no postal address",
    }
    odd = camp(0, [step()], stop_on_reply="yes", insert_unsubscribe_header=None, email_list=[])
    a, _f, _r = rig(monkeypatch, Fake().on("GET", f"/campaigns/{CID}", odd))
    got = run(a.read_settings(CID))
    assert (got["stop_on_reply"], got["unsubscribe_header"], got["unsubscribe_present"]) == (
        None,
        None,
        True,
    )
    assert got["mailbox_postal_address"] == {}
    a, _f, _r = rig(monkeypatch, Fake().on("GET", f"/campaigns/{CID}", camp(0, [])))
    assert (
        run(a.campaign_copy(CID)) == [] and run(a.read_settings(CID))["unsubscribe_present"] is None
    )
    a, _f, _r = rig(monkeypatch, Fake().on("GET", f"/campaigns/{CID}", camp(0, [{"type": "x"}])))
    assert isinstance(run(a.campaign_copy(CID)), str)
