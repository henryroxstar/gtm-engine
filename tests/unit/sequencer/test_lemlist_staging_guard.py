"""A lemlist campaign that is sending (or has auto-review on) cannot be edited by the brain: a step added to a
running campaign would reach leads already in it, ungated. Every staging write reads the state first and
refuses, with zero writes. (Found by the independent invariant review.)"""

from __future__ import annotations

import pytest

from tests.unit.sequencer.lemlist_support import adapter, mock, run

CALLS = {
    "add_sequence_step": {
        "sequence_id": "cam_1",
        "step_type": "Email",
        "absolute_days": 2,
        "variants": [{"payload": {"subject": "Hello", "content": "Body one"}}],
    },
    "add_step_variant": {
        "sequence_id": "cam_1",
        "step_id": "stp_2",
        "step_type": "Email",
        "payload": {"subject": "Hello B", "content": "Body two"},
    },
    "add_email_accounts_to_sequence": {
        "sequence_id": "cam_1",
        "email_account_ids": ["usr_1|mbx_1"],
    },
    "update_sequence_settings": {
        "sequence_id": "cam_1",
        "settings": [{"key": "stopOnEmailReplied", "value": False}],
    },
}


def _writes(rec):
    return [(r.method, r.url.path) for r in rec.requests if r.method != "GET"]


@pytest.mark.parametrize("name", CALLS)
@pytest.mark.parametrize(
    ("status", "auto"),
    [("running", False), ("active", False), ("draft", True), ("paused", True), ("done", False)],
)
def test_a_sending_or_auto_reviewing_campaign_is_never_edited(monkeypatch, name, status, auto):
    rec, st = mock(monkeypatch)
    st.update(status=status, auto=auto)  # the fake's campaign and settings reads answer from this
    out = run(getattr(adapter(), name)(**CALLS[name]))
    assert out.startswith("[sequencer-error]") and "Nothing was changed" in out
    assert _writes(rec) == []


@pytest.mark.parametrize("name", CALLS)
def test_a_draft_campaign_with_auto_review_off_is_still_editable(monkeypatch, name):
    rec, _ = mock(monkeypatch)
    out = run(getattr(adapter(), name)(**CALLS[name]))
    assert "Nothing was changed" not in out
