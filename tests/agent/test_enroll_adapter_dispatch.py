"""The vendor-neutral gated enrol path, driven by a fake adapter (no network).

Each test names a property the dispatcher must hold for EVERY vendor: nothing enrolls unless the campaign is
still in a non-sending state by exact type, the staged copy is the approved copy, the intent ledger can prove
no duplicate, and exactly one enrol request is made and never repeated.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agent import email_dispatch
from agent.enroll_adapter import dispatch_adapter_enrollment
from agent.mcp.sequencer.adapter import CampaignState, SequencerAdapter, enrol_aggregate
from agent.mcp.sequencer.adapters.instantly import lead_field as instantly_lead_field
from tests.support_intents import attach

STEPS = [
    {"step_id": "s1", "variants": [{"subject": "Hello there", "content": "Body one for Mia."}]}
]
DRAFT = {
    "tool": "import_prospects_to_sequence",
    "provider": "instantly",
    "sequence_id": "cmp-example-1",
    "prospect_list": [{"Email": "mia@acme.example"}, {"Email": "lee@acme.example"}],
    "steps": STEPS,
}


class FakeAdapter(SequencerAdapter):
    PROVIDER = "instantly"
    #: Instantly's own label reading: the enrolment re-check reads person labels through it.
    lead_field = staticmethod(instantly_lead_field)
    NON_SENDING_STATES = frozenset({0, 2})
    states: list = []
    enroll_calls: list = []
    enroll_result = enrol_aggregate(2)
    copy = STEPS
    dnc_remote_values = None

    def __init__(self, api_key=None, **kw):
        super().__init__(api_key, **kw)

    async def campaign_state(self, campaign_id):
        value = FakeAdapter.states.pop(0) if len(FakeAdapter.states) > 1 else FakeAdapter.states[0]
        return value if isinstance(value, str) else CampaignState(status=value)

    async def campaign_copy(self, campaign_id):
        return FakeAdapter.copy

    async def enroll(self, campaign_id, rows):
        FakeAdapter.enroll_calls.append((campaign_id, rows))
        return FakeAdapter.enroll_result

    async def dnc_values(self):
        if FakeAdapter.dnc_remote_values is not None:
            return FakeAdapter.dnc_remote_values
        return set()


class _Ledgers(SimpleNamespace):
    def __init__(self, **kw):
        super().__init__(**kw)
        attach(self)

    def append_history(self, rec):
        self.history.append(rec)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "saleshandy,instantly")
    monkeypatch.delenv("GTM_EMAIL_ENROLL_ENABLED", raising=False)
    monkeypatch.setattr("agent.enroll_adapter.get_adapter_class", lambda _p: FakeAdapter)
    monkeypatch.setattr("agent.mcp.sequencer.adapters.get_adapter_class", lambda _p: FakeAdapter)
    monkeypatch.setattr(
        "gtm_core.capability_preflight.read_email_tool", lambda *_a, **_k: "instantly"
    )
    monkeypatch.setattr(email_dispatch, "_lane_refusal", lambda *_a, **_k: None)
    monkeypatch.setattr(email_dispatch, "_load_refusal", lambda *_a, **_k: None)
    FakeAdapter.states = [0]
    FakeAdapter.enroll_calls = []
    FakeAdapter.enroll_result = enrol_aggregate(2)
    FakeAdapter.copy = STEPS
    FakeAdapter.dnc_remote_values = None
    monkeypatch.setattr("agent.enroll_dnc.RETRY_DELAYS_S", (0,))


def _run(tmp_path, draft=None, *, dry_run=False, key="k"):
    cfg = SimpleNamespace(instantly_api_key=key, content_root=tmp_path)
    ledgers = _Ledgers(history=[], profile="realshape", content_root=tmp_path)
    out = asyncio.run(
        email_dispatch.dispatch_approved_enrollment(
            cfg, ledgers, draft=draft or DRAFT, dry_run=dry_run
        )
    )
    return out, ledgers


def _run_again(tmp_path, ledgers):
    """The same approval, on the same ledgers: an intent left by the first attempt would refuse it."""
    cfg = SimpleNamespace(instantly_api_key="k", content_root=tmp_path)
    return asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=DRAFT))


def test_a_paused_campaign_with_the_approved_copy_enrolls_with_exactly_one_request(tmp_path):
    out, ledgers = _run(tmp_path)
    assert out.ok and out.status == "enrolled" and out.sent_state == "ok"
    assert len(FakeAdapter.enroll_calls) == 1
    row = ledgers.history[-1]
    assert row["provider"] == "instantly" and row["event"] == "enrolled"
    assert row["status_before"] == 0 and row["status_after"] == 0


@pytest.mark.parametrize("status", [1, 3, -1, False, 0.0, "0", "paused", None, True])
def test_any_status_that_is_not_exactly_draft_or_paused_sends_nothing(tmp_path, status):
    FakeAdapter.states = [status]
    out, _ = _run(tmp_path)
    assert not out.ok and out.status == "enroll_failed"
    assert FakeAdapter.enroll_calls == []
    assert "run the pack again" in out.detail.lower() or "nothing" in out.detail.lower()


def test_an_unreadable_status_sends_nothing(tmp_path):
    FakeAdapter.states = ["[sequencer-error] HTTP 500"]
    out, _ = _run(tmp_path)
    assert not out.ok and FakeAdapter.enroll_calls == []


def test_the_campaign_going_live_between_the_checks_and_the_request_sends_nothing(tmp_path):
    FakeAdapter.states = [
        0,
        0,
        1,
    ]  # prechecks ok; the second read (just before the request) sees Active
    out, _ = _run(tmp_path)
    # prechecks consume the first read; the pre-request read is the second; make it Active:
    FakeAdapter.states = [0, 1]
    FakeAdapter.enroll_calls = []
    out, _ = _run(tmp_path, draft={**DRAFT, "sequence_id": "cmp-example-2"})
    assert FakeAdapter.enroll_calls == [] and not out.ok


def test_copy_edited_after_approval_stops_the_enrollment(tmp_path):
    FakeAdapter.copy = [
        {"step_id": "s1", "variants": [{"subject": "Hello there", "content": "Body one, edited."}]}
    ]
    out, _ = _run(tmp_path)
    assert not out.ok and FakeAdapter.enroll_calls == []
    assert "does not match the approved copy" in out.detail


def test_an_extra_step_the_approval_never_saw_stops_the_enrollment(tmp_path):
    FakeAdapter.copy = [
        *STEPS,
        {"step_id": "s2", "variants": [{"subject": "x", "content": "extra step"}]},
    ]
    out, _ = _run(tmp_path)
    assert not out.ok and FakeAdapter.enroll_calls == []


@pytest.mark.parametrize(
    ("raw", "state"),
    [
        (enrol_aggregate(2), "ok"),
        ("[sequencer-error] HTTP 400", "not_sent"),
        ("[sequencer-error] HTTP 500", "unknown"),
        ("[sequencer-error] request failed: ReadTimeout", "unknown"),
        ("something odd", "unknown"),
    ],
)
def test_the_result_is_classified_fail_closed_and_never_retried(tmp_path, raw, state):
    FakeAdapter.enroll_result = raw
    out, _ = _run(tmp_path)
    assert out.sent_state == state
    assert len(FakeAdapter.enroll_calls) == 1


def test_an_unknown_outcome_blocks_a_repeat_of_the_same_people(tmp_path, monkeypatch):
    FakeAdapter.enroll_result = "[sequencer-error] request failed: ReadTimeout"
    cfg = SimpleNamespace(instantly_api_key="k", content_root=tmp_path)
    ledgers = _Ledgers(history=[], profile="realshape", content_root=tmp_path)
    first = asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=DRAFT))
    second = asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=DRAFT))
    assert first.sent_state == "unknown"
    assert not second.ok and second.code is not None
    assert len(FakeAdapter.enroll_calls) == 1


def test_a_dry_run_and_a_missing_key_reach_nothing(tmp_path):
    assert _run(tmp_path, dry_run=True)[0].status == "dry_run"
    assert _run(tmp_path, key=None)[0].status == "not_configured"
    assert FakeAdapter.enroll_calls == []


def test_the_same_campaign_id_under_two_vendors_does_not_collide(tmp_path):
    cfg = SimpleNamespace(instantly_api_key="k", saleshandy_api_key="s", content_root=tmp_path)
    ledgers = _Ledgers(history=[], profile="realshape", content_root=tmp_path)
    asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=DRAFT))
    # a different vendor reusing the same id string and the same people is a different claim
    from gtm_core.dispatch_intents import FileIntentStore, recipient_key

    store = FileIntentStore(ledgers)
    claim = asyncio.run(
        store.claim(
            "cmp-example-1", [recipient_key("mia@acme.example")], tool="t", provider="smartlead"
        )
    )
    assert claim.ok


# ── who is recorded as enrolled ───────────────────────────────────────────────────────────────────


def test_only_the_people_the_vendor_says_were_enrolled_are_stamped(tmp_path, monkeypatch):
    import json as _json

    stamped = []
    monkeypatch.setattr(
        email_dispatch,
        "_stamp_enrolments",
        lambda cfg, ledgers, draft, failed: stamped.append(draft),
    )
    FakeAdapter.enroll_result = _json.dumps(
        {
            "payload": {
                "counts": {"dispatched": 1, "skipped": 1, "failed": 0, "unknown": 0},
                "complete": True,
                "results": [
                    {"email": "mia@acme.example", "outcome": "dispatched"},
                    {"email": "lee@acme.example", "outcome": "skipped"},
                ],
            }
        }
    )
    out, _ = _run(tmp_path)
    assert out.ok
    (draft,) = stamped
    assert [r["Email"] for r in draft["prospect_list"]] == ["mia@acme.example"]


def test_without_per_lead_detail_a_batch_with_skips_stamps_nobody(tmp_path, monkeypatch):
    stamped = []
    monkeypatch.setattr(
        email_dispatch,
        "_stamp_enrolments",
        lambda cfg, ledgers, draft, failed: stamped.append(draft),
    )
    FakeAdapter.enroll_result = (
        '{"payload": {"counts": {"dispatched": 1, "skipped": 1, "failed": 0, "unknown": 0},'
        ' "complete": true}}'
    )
    _run(tmp_path)
    assert stamped[0]["prospect_list"] == []


def test_b4b_chunked_enrolment_splits_into_chunks_with_separate_intents_and_stops_on_unknown(
    tmp_path, monkeypatch
):
    """B4b: A draft larger than MAX_ENROLL_ROWS is split into chunks; each chunk gets its own intent;
    if a chunk returns unknown, subsequent chunks are not attempted and a continuation draft is written."""
    leads = [{"Email": f"lead_{i}@example.com"} for i in range(850)]
    draft = {
        "tool": "import_prospects_to_sequence",
        "provider": "instantly",
        "sequence_id": "cmp-850",
        "card_ids": ["cell-850"],
        "prospect_list": leads,
        "steps": STEPS,
    }

    call_sizes = []

    async def fake_enroll(self, campaign_id, rows):
        call_sizes.append(len(rows))
        if len(call_sizes) == 1:
            return enrol_aggregate(len(rows))
        return "[sequencer-error] request failed: ReadTimeout"

    monkeypatch.setattr(FakeAdapter, "MAX_ENROLL_ROWS", 400)
    monkeypatch.setattr(FakeAdapter, "enroll", fake_enroll)

    out, ledgers = _run(tmp_path, draft=draft)

    # 1. Chunking: 850 split into 400, 400, then stopped before 50
    assert call_sizes == [400, 400]
    assert out.ok is False
    assert out.sent_state == "unknown"

    # 2. History records: chunk 1 was enrolled (400), chunk 2 failed/unknown (400)
    events = [r for r in ledgers.history if r.get("event") in ("enrolled", "enroll_failed")]
    assert len(events) == 2
    assert events[0]["event"] == "enrolled" and events[0]["lead_count"] == 400
    assert events[1]["event"] == "enroll_failed" and events[1]["lead_count"] == 400

    # 3. Continuation draft written with ONLY the 50 unattempted leads
    pending_dir = tmp_path / "realshape" / "prospects" / "sequences" / ".pending"
    cont_file = pending_dir / "cell-850.enroll-continuation.json"
    assert cont_file.is_file()
    import json

    cont_data = json.loads(cont_file.read_text(encoding="utf-8"))
    assert len(cont_data["prospect_list"]) == 50
    assert [r["Email"] for r in cont_data["prospect_list"]] == [
        f"lead_{i}@example.com" for i in range(800, 850)
    ]
    assert cont_data["continuation_of"] == "cell-850"

    # 4. Re-running the original draft refuses because chunk 1 is already dispatched / chunk 2 is open
    out2 = asyncio.run(
        email_dispatch.dispatch_approved_enrollment(
            SimpleNamespace(instantly_api_key="k", content_root=tmp_path),
            ledgers,
            draft=draft,
        )
    )
    assert out2.ok is False
    assert out2.code in ("already_dispatched", "intent_unknown")
    assert len(call_sizes) == 2  # No new enroll call made!


def test_u27_narrow_continuation_helper():
    """U27: narrow_continuation pure helper filters out settled/unknown emails."""
    from agent.enroll_adapter import narrow_continuation

    draft = {
        "tool": "import_prospects_to_sequence",
        "card_ids": ["c-1"],
        "prospect_list": [
            {"Email": "a@example.com"},
            {"Email": "b@example.com"},
            {"Email": "c@example.com"},
            {"Email": "d@example.com"},
        ],
    }
    settled = {"a@example.com", "b@example.com"}
    res = narrow_continuation(draft, settled, parent_run_id="run-1")
    assert res is not None
    assert [r["Email"] for r in res["prospect_list"]] == [
        "c@example.com",
        "d@example.com",
    ]
    assert res["continuation_of"] == "run-1"

    # When all leads are settled, returns None
    all_settled = {"a@example.com", "b@example.com", "c@example.com", "d@example.com"}
    assert narrow_continuation(draft, all_settled) is None


# ===========================================================================
# Test Plan B15: Post-Switch DNC Parity Precondition on Enrolment
# ===========================================================================


def test_b15_enrol_refuses_on_new_vendor_while_open_optouts_are_missing_from_its_list(tmp_path):
    """B15: Enrolment on a new vendor refuses if open opt-outs are not on vendor DNC, and says who is owed."""
    profile = "switch-profile"
    profile_dir = tmp_path / profile
    profile_dir.mkdir(parents=True, exist_ok=True)
    history_file = profile_dir / "history.jsonl"
    optout_row = {
        "event": "optout_detected",
        "email": "optedout@example.org",
        "provider": "saleshandy",
    }
    history_file.write_text(json.dumps(optout_row) + "\n", encoding="utf-8")

    cfg = SimpleNamespace(instantly_api_key="key-instantly", content_root=tmp_path)
    ledgers = _Ledgers(history=[optout_row], profile=profile, content_root=tmp_path)

    draft = {
        "tool": "import_prospects_to_sequence",
        "provider": "instantly",
        "sequence_id": "seq-new-1",
        "card_ids": ["card-seed-1"],
        "steps": STEPS,
        "prospect_list": [{"Email": "newlead@example.org"}],
    }

    # 1. Vendor DNC is empty: enrolment refuses, 0 enroll calls made, nothing staged
    FakeAdapter.dnc_remote_values = frozenset()
    FakeAdapter.enroll_calls = []

    out = asyncio.run(dispatch_adapter_enrollment(cfg, ledgers, draft=draft))
    assert out.ok is False
    assert (out.status, out.code) == ("enroll_failed", "dnc_optouts_owed")
    assert "1 person who opted out" in out.detail and "optedout@example.org" not in out.detail
    assert out.owed == ("optedout@example.org",)
    assert len(FakeAdapter.enroll_calls) == 0
    assert not list(tmp_path.rglob("*-draft.json")) + list(tmp_path.rglob("*-seed.json"))

    # 2. Once vendor DNC contains the open opt-out, enrolment succeeds
    FakeAdapter.dnc_remote_values = frozenset({"optedout@example.org"})
    out2 = asyncio.run(dispatch_adapter_enrollment(cfg, ledgers, draft=draft))
    assert out2.ok is True
    assert out2.status == "enrolled"
    assert len(FakeAdapter.enroll_calls) == 1


def test_b15_the_parity_refusal_counts_the_open_optouts_and_names_none(tmp_path):
    """C-F4 (PRD-081 verify): history.jsonl's ``detail`` is not redactable, so the parity refusal says
    how many open opt-outs are missing from the vendor's list, never which addresses."""
    profile = "switch-profile"
    profile_dir = tmp_path / profile
    profile_dir.mkdir(parents=True, exist_ok=True)
    optout_row = {"event": "optout_detected", "email": "optedout@example.org"}
    (profile_dir / "history.jsonl").write_text(json.dumps(optout_row) + "\n", encoding="utf-8")
    cfg = SimpleNamespace(instantly_api_key="key-instantly", content_root=tmp_path)
    ledgers = _Ledgers(history=[optout_row], profile=profile, content_root=tmp_path)
    draft = {**DRAFT, "card_ids": ["card-seed-2"], "prospect_list": [{"Email": "new@example.org"}]}
    FakeAdapter.dnc_remote_values = frozenset()

    out = asyncio.run(dispatch_adapter_enrollment(cfg, ledgers, draft=draft))

    assert out.code == "dnc_optouts_owed" and "1 person who opted out" in out.detail
    assert FakeAdapter.enroll_calls == []
    assert "optedout@example.org" not in out.detail
    assert "optedout@example.org" not in json.dumps(ledgers.history[1:])


async def _dnc_raises(self):
    raise TimeoutError("read timed out")


async def _dnc_error_text(self):
    return "[sequencer-error] HTTP 503"


async def _dnc_none(self):
    return None


@pytest.mark.parametrize(
    "dnc_values", [_dnc_raises, _dnc_error_text, _dnc_none, SequencerAdapter.dnc_values]
)
def test_an_unreadable_vendor_dnc_list_enrols_nobody_and_says_so(tmp_path, monkeypatch, dnc_values):
    """A read that raises, answers with an error, answers nothing or is not implemented is not a pass, and
    is not a list with the opt-outs missing from it: nobody is reported as owed and the reason is the read."""
    profile_dir = tmp_path / "switch-profile"
    profile_dir.mkdir()
    optout_row = {"event": "optout_detected", "email": "optedout@example.org"}
    (profile_dir / "history.jsonl").write_text(json.dumps(optout_row) + "\n", encoding="utf-8")
    monkeypatch.setattr(FakeAdapter, "dnc_values", dnc_values)
    cfg = SimpleNamespace(instantly_api_key="key-instantly", content_root=tmp_path)
    ledgers = _Ledgers(history=[optout_row], profile="switch-profile", content_root=tmp_path)
    draft = {**DRAFT, "card_ids": ["card-3"], "prospect_list": [{"Email": "new@example.org"}]}

    out = asyncio.run(dispatch_adapter_enrollment(cfg, ledgers, draft=draft))

    assert not out.ok and FakeAdapter.enroll_calls == []
    assert out.detail.startswith("Nobody was enrolled. We couldn't read the Do Not Contact list in")
    assert out.code == "dnc_list_unreadable" and out.owed == ()
    assert "optedout@example.org" not in json.dumps(ledgers.history[1:])


@pytest.mark.parametrize(
    ("listed", "count"),
    [
        ({"mia@acme.example"}, "1 of these people is"),
        ({" Mia@Acme.example "}, "1 of these people is"),
        ({"acme.example"}, "2 of these people are"),
        ({"@acme.example"}, "2 of these people are"),
    ],
)
def test_a_person_on_the_vendors_list_stops_the_whole_enrolment(tmp_path, listed, count):
    """Someone only the vendor's list knows about is refused by address and by domain, before an intent is
    written, and the message counts them without naming anyone."""
    FakeAdapter.dnc_remote_values = listed
    out, ledgers = _run(tmp_path)

    assert not out.ok and out.status == "enroll_failed" and out.code == "dnc_listed"
    assert FakeAdapter.enroll_calls == [] and out.batch_id is None and out.sent_state != "unknown"
    assert out.operator_line().startswith(
        f"Nobody was enrolled. {count} on the Do Not Contact list in Instantly."
    )
    assert ledgers.history[-1]["reason_code"] == "dnc_listed"
    assert "acme.example" not in out.detail + json.dumps(ledgers.history)
    # No intent was left behind: the same list, once clean, enrols.
    FakeAdapter.dnc_remote_values = {"someone@example.org"}
    assert _run_again(tmp_path, ledgers).status == "enrolled"
    assert len(FakeAdapter.enroll_calls) == 1


def test_a_stated_company_domain_on_the_vendors_list_is_a_match(tmp_path):
    FakeAdapter.dnc_remote_values = {"acme-group.example"}
    row = {"Email": "mia@acme.example", "Company Domain": "acme-group.example"}
    out, _ = _run(tmp_path, {**DRAFT, "prospect_list": [row]})
    assert out.code == "dnc_listed" and FakeAdapter.enroll_calls == []


@pytest.mark.parametrize(
    "dnc_values", [_dnc_raises, _dnc_error_text, _dnc_none, SequencerAdapter.dnc_values]
)
def test_an_unreadable_vendor_list_stops_a_company_with_no_open_opt_outs(
    tmp_path, monkeypatch, dnc_values
):
    with monkeypatch.context() as broken:
        broken.setattr(FakeAdapter, "dnc_values", dnc_values)
        out, ledgers = _run(tmp_path)

    assert not out.ok and out.status == "enroll_failed" and out.code == "dnc_list_unreadable"
    assert FakeAdapter.enroll_calls == [] and out.batch_id is None
    assert out.operator_line().startswith(
        "Nobody was enrolled. We couldn't read the Do Not Contact list in Instantly"
    )
    assert ledgers.history[-1]["reason_code"] == "dnc_list_unreadable"
    assert _run_again(tmp_path, ledgers).status == "enrolled"


def test_a_read_that_works_on_the_second_try_enrols(tmp_path, monkeypatch):
    answers = ["[sequencer-error] HTTP 503", set()]

    async def flaky(self):
        return answers.pop(0)

    monkeypatch.setattr(FakeAdapter, "dnc_values", flaky)
    out, _ = _run(tmp_path)
    assert out.status == "enrolled" and answers == [] and len(FakeAdapter.enroll_calls) == 1


# ===========================================================================
# PRD-081 GE-R9(b) / verify C4(c): the adapter path re-checks suppression before any vendor call
# ===========================================================================


def test_c4c_a_suppressed_recipient_is_refused_before_the_vendor_is_asked_anything(
    tmp_path, monkeypatch
):
    """C4(c): a sequencer behind the shared adapter reads the same suppression index and open
    opt-outs as the Saleshandy path, before the campaign state, the copy or the enrol request; and the
    refusal names no one (C-F4)."""
    from gtm_core.suppression import Suppression, record_optouts

    record_optouts(
        "realshape", tmp_path, [Suppression(email="lee@acme.example", reason="dnc-optout")]
    )
    asked: list[str] = []

    async def _state(self, campaign_id):
        asked.append("state")
        return CampaignState(status=0)

    monkeypatch.setattr(FakeAdapter, "campaign_state", _state)

    out, ledgers = _run(tmp_path)

    assert not out.ok and out.status == "enroll_failed"
    assert asked == [] and FakeAdapter.enroll_calls == []
    assert "1 of 2" in out.detail and "dnc-optout" in out.detail
    assert "lee@acme.example" not in json.dumps(ledgers.history)


def test_c4c_an_open_optout_in_history_is_refused_on_the_adapter_path(tmp_path):
    """C4(c): an opt-out detected but not yet on any ledger (open in history) refuses the adapter path
    too."""
    cfg = SimpleNamespace(instantly_api_key="k", content_root=tmp_path)
    ledgers = _Ledgers(history=[], profile="realshape", content_root=tmp_path)
    ledgers.history.append({"event": "optout_detected", "email": "mia@acme.example"})

    out = asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=DRAFT))

    assert not out.ok and FakeAdapter.enroll_calls == []
    assert "open opt-out" in out.detail


# ── Invariant review of b87ff57e: the list checked is the list enrolled; nothing names a person ─────


def _spy_state(monkeypatch) -> list[str]:
    asked: list[str] = []

    async def _state(self, campaign_id):
        asked.append("state")
        return CampaignState(status=0)

    monkeypatch.setattr(FakeAdapter, "campaign_state", _state)
    return asked


def test_review1_a_lead_id_draft_is_refused_for_an_adapter_vendor(tmp_path, monkeypatch):
    """Review 1: lead ids are a Saleshandy notion, and the shared adapter enrols ``prospect_list``
    whatever the draft's ``tool``; an ``add_leads_to_sequence`` draft for another vendor is refused before
    the vendor is asked anything, even when its rows are clean and its ``prospect_list`` is not."""
    from gtm_core.suppression import Suppression, record_optouts

    record_optouts(
        "realshape", tmp_path, [Suppression(email="lee@acme.example", reason="dnc-optout")]
    )
    asked = _spy_state(monkeypatch)
    draft = {
        **DRAFT,
        "tool": "add_leads_to_sequence",
        "lead_ids": [7],
        "leads": [{"Lead ID": "7", "Email": "clear@acme.example"}],
    }

    out, _ledgers = _run(tmp_path, draft)

    assert not out.ok and asked == [] and FakeAdapter.enroll_calls == []
    assert "add_leads_to_sequence" in out.detail


def test_review3_a_failed_enrolment_reply_names_no_one(tmp_path):
    """Review 3 (C-F4): a vendor reply lists each lead (``per_lead``); a failed enrolment wrote it to
    history.jsonl ``detail``. The detail keeps the counts and drops the people."""
    FakeAdapter.enroll_result = enrol_aggregate(
        0,
        2,
        extra={
            "per_lead": [
                {"email": "mia@acme.example", "enrolled": False},
                {"email": "lee@acme.example", "enrolled": False},
            ]
        },
    )

    out, ledgers = _run(tmp_path)

    assert not out.ok and len(FakeAdapter.enroll_calls) == 1
    written = json.dumps(ledgers.history)
    assert '"skipped": 2' in out.detail
    for address in ("mia@acme.example", "lee@acme.example"):
        assert address not in out.detail and address not in written
