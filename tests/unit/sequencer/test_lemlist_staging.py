# ruff: noqa: F403, F405
"""The lemlist adapter's staging tools and normalised reads: create, steps, copy, settings, schedule,
read_settings, and the Saleshandy-shaped outputs the engine's consumers parse.
"""

from __future__ import annotations

from tests.unit.sequencer.lemlist_support import *

# ── create: pinned at create, proven by the live read ───────────────────────────────────────────────────


def test_create_pins_auto_review_false_and_returns_only_after_the_read(monkeypatch):
    rec, _ = mock(monkeypatch)
    out = json.loads(run(adapter().create_sequence("Acme outreach")))
    create = next(r for r in rec.requests if r.method == "POST" and r.url.path == "/api/campaigns")
    assert body_of(create) == {"name": "Acme outreach", "autoReview": False}
    assert (
        out["payload"]["sequenceId"] == "cam_1"
        and out["payload"]["status"] == "draft"
        and out["payload"]["autoReview"] is False
    )
    assert ("POST", "/api/campaigns/cam_1/pause") not in rec.calls  # draft needs no pause


def test_a_running_campaign_gets_one_pause_then_a_re_read(monkeypatch):
    rec, st = mock(monkeypatch)
    st["status"] = "running"
    out = json.loads(run(adapter().create_sequence("T")))
    assert (
        out["payload"]["status"] == "paused"
        and rec.calls.count(("POST", "/api/campaigns/cam_1/pause")) == 1
    )


@pytest.mark.parametrize(
    "status_auto",
    [("draft", MISSING), ("draft", True), ("draft", 0), ("running", False), ("weird", False)],
)
def test_create_refuses_when_the_live_read_does_not_show_a_safe_state(monkeypatch, status_auto):
    status, auto = status_auto
    routes, _ = world(status, auto)
    routes[("POST", "/campaigns/cam_1/pause")] = {"_id": "cam_1"}  # a pause that changes nothing
    rec = fake(monkeypatch, routes)
    out = run(adapter().create_sequence("T", ["usr_1|mbx_1"], "skd_1"))
    assert out.startswith("[sequencer-error]") and "not used" in out
    assert not [
        1 for _, p in rec.calls if p.endswith(("/senders", "/schedules/skd_1"))
    ]  # nothing built on it


def test_create_errors_without_a_campaign_id_or_with_a_failed_read(monkeypatch):
    mock(monkeypatch, {("POST", "/campaigns"): {"sequenceId": "seq_1"}})
    assert run(adapter().create_sequence("T")).startswith("[sequencer-error]")
    mock(monkeypatch, {("GET", "/campaigns/cam_1"): (500, {})})
    assert "could not be read back" in run(adapter().create_sequence("T"))
    assert run(adapter().create_sequence("  ")).startswith("[sequencer-error]")


def test_a_plan_without_the_settings_read_refuses_and_says_which_plan(monkeypatch):
    rec, _ = mock(monkeypatch, {("GET", "/campaigns/cam_1/settings"): (402, {})})
    out = run(adapter().create_sequence("T", ["usr_1|mbx_1"]))
    assert out.startswith("[sequencer-error]") and "Email Pro" in out and "Delete it" in out
    assert ("POST", "/api/campaigns/cam_1/pause") in rec.calls  # unreadable still gets the pause
    assert not [1 for _, p in rec.calls if p.endswith("/senders")]


def test_auto_review_on_the_plain_campaign_read_is_not_trusted(monkeypatch):
    """Only the settings route is documented to carry it, so a stray field elsewhere proves nothing."""
    mock(
        monkeypatch,
        {
            ("GET", "/campaigns/cam_1"): camp(autoReview=False),
            ("GET", "/campaigns/cam_1/settings"): camp_settings(True),
        },
    )
    assert not adapter().is_non_sending(run(adapter().campaign_state("cam_1")))
    mock(
        monkeypatch, {("GET", "/campaigns/cam_1"): camp(autoReview=True)}
    )  # but it can still refuse
    assert not adapter().is_non_sending(run(adapter().campaign_state("cam_1")))


# ── steps: email only, unsubscribe link in every body ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "kind",
    [
        "linkedinInvite",
        "LinkedInMessage",
        "phone",
        "Call",
        "sms",
        "whatsappMessage",
        "conditional",
        "",
        None,
        3,
    ],
)
def test_non_email_steps_are_refused_with_no_request(monkeypatch, kind):
    rec, _ = mock(monkeypatch)
    a, v = adapter(), [{"payload": {"subject": "s", "content": "b"}}]
    assert run(a.add_sequence_step("cam_1", kind, 1, v)).startswith("[sequencer-error]")
    assert run(
        a.add_step_variant("cam_1", "stp_1", kind, {"subject": "s", "content": "b"})
    ).startswith("[sequencer-error]")
    assert rec.requests == []


def test_step_bodies_carry_the_unsubscribe_placeholder_once_and_delay_is_the_gap(monkeypatch):
    rec, _ = mock(monkeypatch)
    out = json.loads(
        run(
            adapter().add_sequence_step(
                "cam_1", "Email", 4, [{"payload": {"subject": "S", "content": "Hello"}}]
            )
        )
    )
    sent = body_of(next(r for r in rec.requests if r.url.path == "/api/sequences/seq_1/steps"))
    assert sent == {"type": "email", "delay": 3, "subject": "S", "message": "Hello" + SIG + UNSUB}
    assert out["payload"]["stepId"] == "stp_2" and c.UNSUBSCRIBE_PLACEHOLDER == "{{unsubscribeUrl}}"
    rec2, _ = mock(monkeypatch)
    own = f'x {c.SIGNATURE_TAG} <a href="{c.UNSUBSCRIBE_PLACEHOLDER}">stop</a>'
    run(adapter().add_sequence_step("cam_1", "email", 4, [{"subject": "S", "body": own}]))
    assert body_of(rec2.requests[-1])["message"] == own  # not appended twice
    assert c.strip_footers("Hello" + SIG + UNSUB) == "Hello" and c.strip_footers(own) == own


def test_a_second_variant_becomes_variant_b_and_a_third_is_refused(monkeypatch):
    rec, _ = mock(monkeypatch)
    v = [{"subject": f"S{i}", "content": f"B{i}"} for i in range(3)]
    assert run(adapter().add_sequence_step("cam_1", "email", 4, v)).startswith("[sequencer-error]")
    assert rec.requests == []
    run(adapter().add_sequence_step("cam_1", "email", 4, v[:2]))
    assert rec.calls[-2:] == [
        ("POST", "/api/sequences/seq_1/steps/stp_2/ab-test"),
        ("PATCH", "/api/sequences/seq_1/steps/stp_2/ab-test"),
    ]
    assert body_of(rec.requests[-1]) == {"subject": "S1", "message": "B1" + SIG + UNSUB}


@pytest.mark.parametrize("days", [0, -1, 1, True, 2.5, "3", None])
def test_a_day_on_or_before_the_last_step_is_refused(monkeypatch, days):
    rec, _ = mock(monkeypatch, {("GET", "/campaigns/cam_1/sequences"): SEQ})
    assert run(
        adapter().add_sequence_step("cam_1", "email", days, [{"subject": "s", "content": "b"}])
    ).startswith("[sequencer-error]")
    assert not [1 for m, _ in rec.calls if m == "POST"]


def test_campaign_copy_returns_live_bodies_with_the_placeholder_and_variant_b(monkeypatch):
    mock(monkeypatch)
    copy = run(adapter().campaign_copy("cam_1"))
    assert copy == [
        {
            "step_id": "stp_1",
            "variants": [
                {"subject": "Hi", "content": "Body" + SIG + UNSUB},
                {"subject": "B", "content": "B body" + SIG + UNSUB},
            ],
        }
    ]
    assert all(c.UNSUBSCRIBE_PLACEHOLDER in v["content"] for s in copy for v in s["variants"])


@pytest.mark.parametrize(
    "seq",
    [
        {"seq_1": {"steps": [step(type="linkedinInvite")]}},
        {"seq_1": {"steps": [step(type="conditional")]}},
        {"seq_1": {"steps": [step()]}, "seq_2": {"steps": []}},
        {"seq_1": {"steps": [step(abTest="A")]}},
        {"seq_1": {"steps": [step(message=None)]}},
        {"seq_1": {"steps": [{"type": "email"}]}},
        {"other": {"steps": []}},
        {"seq_1": {"steps": "x"}},
    ],
)
def test_campaign_copy_refuses_what_it_cannot_read_in_full(monkeypatch, seq):
    mock(monkeypatch, {("GET", "/campaigns/cam_1/sequences"): seq})
    assert run(adapter().campaign_copy("cam_1")).startswith("[sequencer-error]")


def test_update_settings_accepts_only_named_booleans(monkeypatch):
    rec, _ = mock(monkeypatch)
    a = adapter()
    run(
        a.update_sequence_settings(
            "cam_1",
            [
                {"key": "stopOnEmailReplied", "value": True},
                {"key": "disableTrackOpen", "value": False},
            ],
        )
    )
    assert body_of(rec.requests[-1]) == {"stopOnEmailReplied": True, "disableTrackOpen": False}
    n = len(rec.requests)
    for bad in ({"key": "autoReview", "value": True}, {"key": "autoLeadInterest", "value": True}, {"key": "aiFeatures", "value": {}}, {"key": "sendUserIds", "value": []},
                {"key": "status", "value": "running"}, {"key": "stopOnEmailReplied", "value": 1}, {"key": "stopOnEmailReplied", "value": "true"}, {"code": 3, "value": "1"}, "x"):  # fmt: skip
        assert run(a.update_sequence_settings("cam_1", [bad])).startswith("[sequencer-error]"), bad
    assert run(a.update_sequence_settings("cam_1", [])).startswith("[sequencer-error]")
    assert len(rec.requests) == n


def test_schedule_and_mailbox_mapping_and_refusals(monkeypatch):
    rec, _ = mock(monkeypatch)
    a = adapter()
    win = {"start": {"hour": 9, "minute": 5}, "end": {"hour": 17, "minute": 0}}
    slots = [{"day": d, "slots": [win] if d in (0, 1, 3) else []} for d in range(7)]
    run(a.create_schedule("Wk", "Europe/Paris", slots))
    assert body_of(rec.requests[-1]) == {
        "name": "Wk",
        "timezone": "Europe/Paris",
        "start": "09:05",
        "end": "17:00",
        "weekdays": [1, 3, 7],
    }
    n = len(rec.requests)
    odd = (
        [
            {"day": 1, "slots": [win]},
            {"day": 2, "slots": [{**win, "end": {"hour": 18, "minute": 0}}]},
        ]
        + [{"day": d, "slots": []} for d in range(3, 7)]
        + [{"day": 0, "slots": []}]
    )
    for bad in (
        odd,
        slots[:6],
        [{"day": d, "slots": []} for d in range(7)],
        [{"day": d, "slots": [win, win]} for d in range(7)],
    ):
        assert run(a.create_schedule("x", "UTC", bad)).startswith("[sequencer-error]")
    for ids in (["nopipe"], ["usr_1|"], ["../x|m"], [], "usr_1|m"):
        assert run(a.add_email_accounts_to_sequence("cam_1", ids)).startswith("[sequencer-error]")
    assert len(rec.requests) == n


# ── read_settings and the normalised reads ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("progress", "expected"),
    [("stop", True), ("continue", False), ("pause", None), (True, None), (MISSING, None)],
)
def test_read_settings_is_normalised_and_unreadable_is_none(monkeypatch, progress, expected):
    mock(monkeypatch, {("GET", "/campaigns/cam_1/settings"): camp_settings(progress=progress)})
    got = run(adapter().read_settings("cam_1"))
    assert set(got) == {
        "stop_on_reply",
        "unsubscribe_header",
        "unsubscribe_present",
        "mailbox_postal_address",
        "mailbox_postal_address_note",
        "ooo_behaviour",
    }
    assert got["stop_on_reply"] is expected and got["unsubscribe_header"] is None
    assert got["ooo_behaviour"] == "reschedules" and got["mailbox_postal_address"] == {
        "usr_1|mbx_1": SIGNATURE
    }


def test_read_settings_unsubscribe_presence_is_read_back_from_the_copy(monkeypatch):
    seq = {"seq_1": {"steps": [step(), step("stp_2", message="no link here")]}}
    mock(monkeypatch, {("GET", "/campaigns/cam_1/sequences"): seq})
    assert run(adapter().read_settings("cam_1"))["unsubscribe_present"] is False
    mock(monkeypatch, {("GET", "/campaigns/cam_1/sequences"): {"seq_1": {"steps": []}}})
    assert run(adapter().read_settings("cam_1"))["unsubscribe_present"] is None
    mock(monkeypatch, {("GET", "/senders"): (500, {})})
    assert run(adapter().read_settings("cam_1")).startswith("[sequencer-error]")


def test_normalised_outputs_have_the_saleshandy_shaped_keys_and_consumers_parse_them(monkeypatch):
    mock(monkeypatch)
    a = adapter()
    seqs = json.loads(run(a.list_sequences()))["payload"]
    assert [(s["id"], s["active"], s["status"]) for s in seqs] == [
        ("cam_1", True, "running"),
        ("cam_2", False, "draft"),
    ]
    assert set(seqs[0]) == {"id", "title", "active", "status", "steps"}
    stats = json.loads(run(a.get_sequence_stats("cam_1")))
    [row] = sequence_rows(stats, "lemlist")
    fig = figures(row, "lemlist", need_emails=True)
    assert (
        fig.total,
        fig.contacted,
        fig.unsubscribed,
        fig.delivered,
        fig.bounced,
        fig.replied,
    ) == (10, 8, 1, 18, 2, 2)
    mail = json.loads(run(a.list_email_accounts()))["payload"]
    assert (
        mail["emails"][0]["id"] == "usr_1|mbx_1"
        and mail["emails"][0]["fromEmail"] == "sam@example.com"
        and mail["meta"]["totalItems"] == 1
    )
    lists = json.loads(run(a.list_dnc_lists()))["payload"]
    assert lists == [{"id": "global", "name": "Unsubscribes"}]
    cons = json.loads(run(a.get_consolidated_stats()))["payload"]
    assert (
        cons["hasMore"] is False
        and cons["data"][0]["Recipient Email"] == "pat@example.com"
        and cons["data"][0]["Step Number"] == 2
    )


def test_inbox_threads_and_thread_feed_the_opt_out_matcher(monkeypatch):
    from gtm_core.optout_watch import find_optouts_in_thread, thread_id_of

    mock(monkeypatch)
    a = adapter()
    [item] = json.loads(run(a.get_inbox_threads()))["payload"]["items"]
    assert thread_id_of(item) == "ctc_1" and item["sentAt"] == "2026-10-01T10:00:00Z"
    detail = json.loads(run(a.get_thread("ctc_1")))["payload"]
    hit = find_optouts_in_thread(detail)
    assert hit is not None and hit.email == "pat@example.com"
    assert run(a.get_inbox_threads(unread_only=True)).startswith("[sequencer-error]")
    assert run(a.get_inbox_threads(category_ids=["x"])).startswith("[sequencer-error]")
    assert run(a.get_thread("../etc")).startswith("[sequencer-error]")


def test_a_conversation_with_more_pages_or_a_reply_without_a_contact_is_an_error(monkeypatch):
    mock(
        monkeypatch,
        {
            ("GET", "/inbox/ctc_1"): {**INBOX, "pagination": {"nextPage": 2}},
            ("GET", "/activities"): [{**REPLY, "contactId": None}],
        },
    )
    assert "more messages" in run(adapter().get_thread("ctc_1"))
    assert run(adapter().get_inbox_threads()).startswith("[sequencer-error]")


def test_unsupported_tools_answer_with_an_error(monkeypatch):
    rec, _ = mock(monkeypatch)
    a = adapter()
    for out in (
        run(a.get_unibox_categories()),
        run(a.get_outcomes()),
        run(a.get_sequence_settings("cam_1", code=3)),
    ):
        assert out.startswith("[sequencer-error]")
    assert "not supported" in run(a.get_unibox_categories()) and rec.requests == []
