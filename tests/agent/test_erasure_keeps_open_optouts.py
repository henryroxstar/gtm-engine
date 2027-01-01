"""T4f (PRD-081 GE-R3, GE-R9): an erasure never takes an address from the Do Not Contact mirror.

The DNC dispatcher takes its addresses from readable history rows (``agent.dnc_dispatch.open_candidates``).
So while the person has an OPEN opt-out (detected, not yet on the provider list) the erasure leaves
those rows readable, says so in its receipt, and finishes them once the mirror has landed. The job
itself makes no DNC add (081-OD-1). The file-store leg is here; the database leg of the row is the
hosted job's (``tests/backend/test_gdpr_subject_erasure_live.py``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent.dnc_dispatch import open_candidates
from gtm_core import keyed_hash, suppression
from gtm_core.erasure import Subject, erase_files
from gtm_core.ledger_verify import verify_chain
from gtm_core.ledgers import Ledgers
from gtm_core.optout_sets import DNC_ADDED_EVENT
from gtm_core.prospect_paths import suppression_ledger

EMAIL = "dana.renner@forgeworks.example"


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)


def _tree(tmp_path):
    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "enrolled", "email": EMAIL, "subject": "Intro"})
    led.append_history(
        {"event": "optout_detected", "email": EMAIL, "subject": "Re: Intro", "snippet": "stop"}
    )
    suppression.record(
        suppression_ledger("acme", root),
        [suppression.Suppression(email=EMAIL, reason="dnc-optout")],
    )
    return root, led, tmp_path / "data" / "erasure" / "local" / "erasure-log.jsonl"


def _erase(root, log, eid="er-0000000000000004"):
    return erase_files(
        root, Subject(email=EMAIL), workspace_id="local", erasure_log=log, erasure_id=eid
    )


def _history_emails(led) -> list[str]:
    return [r.get("email") for r in led.iter_history()]


def test_t4f_an_open_optout_stays_readable_and_the_receipt_says_so(tmp_path):
    root, led, log = _tree(tmp_path)
    receipt = _erase(root, log)
    # the enrolment row goes; the opt-out row the mirror reads stays as it was
    assert _history_emails(led) == ["[REDACTED]", EMAIL], "an unmirrored opt-out stays readable"
    assert EMAIL in open_candidates(led)
    assert receipt.optouts_left_readable == 1
    assert "readable" in receipt.to_dict()["optouts_left_readable_note"]
    # the readable dnc-optout row stays too, and the hashed kept row is written beside it
    reasons = sorted(e.reason for e in suppression._read_entries(suppression_ledger("acme", root)))
    assert reasons == ["dnc-optout", suppression.ERASED_REASON]


def test_t4f_after_the_mirror_lands_a_rerun_redacts_them(tmp_path):
    root, led, log = _tree(tmp_path)
    _erase(root, log)
    led.append_history({"event": DNC_ADDED_EVENT, "email": EMAIL, "skill": "dnc-add"})
    receipt = _erase(root, log)
    assert EMAIL not in _history_emails(led)
    assert receipt.optouts_left_readable == 0
    assert open_candidates(led) == set(), "a redacted row is no open opt-out, under any key"
    assert verify_chain(root / "acme" / "history.jsonl", erasure_log=log).ok
    entries = suppression._read_entries(suppression_ledger("acme", root))
    assert [e.reason for e in entries] == [suppression.ERASED_REASON]


def test_t4f_an_optout_detected_after_the_erasure_still_reaches_the_provider_list(tmp_path):
    root, led, log = _tree(tmp_path)
    led.append_history({"event": DNC_ADDED_EVENT, "email": EMAIL, "skill": "dnc-add"})
    _erase(root, log)
    # the same person writes again later and says stop: new data, recorded readable for the mirror
    led.append_history({"event": "optout_detected", "email": EMAIL, "snippet": "stop"})
    suppression.record_optouts(
        "acme", root, [suppression.Suppression(email=EMAIL, reason="dnc-optout")]
    )
    assert EMAIL in open_candidates(led)
    reasons = {e.reason for e in suppression._read_entries(suppression_ledger("acme", root))}
    assert reasons == {"dnc-optout", suppression.ERASED_REASON}


def test_the_erasure_makes_no_dnc_add(tmp_path, monkeypatch):
    """081-OD-1: nothing in the job reaches the provider's list."""
    import agent.dnc_dispatch as dnc

    calls: list[object] = []
    monkeypatch.setattr(dnc, "_add_items", lambda *a, **k: calls.append(a))
    root, led, log = _tree(tmp_path)
    led.append_history({"event": DNC_ADDED_EVENT, "email": EMAIL, "skill": "dnc-add"})
    _erase(root, log)
    assert calls == []
