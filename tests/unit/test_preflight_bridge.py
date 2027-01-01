"""An adapter's normalised settings, bridged into the preflight: unreadable is ABSENT (a FAIL), never a pass."""

from __future__ import annotations

import json

import pytest

from gtm_core.email_compliance import (
    check_addresses,
    check_optout,
    cli,
    extract_settings,
    extract_signatures,
)
from gtm_core.preflight_bridge import accounts_payload, address_note, settings_payload

READABLE = {
    "stop_on_reply": True,
    "unsubscribe_header": True,
    "unsubscribe_present": True,
    "mailbox_postal_address": {
        "mia@acme.example": "Acme Example Ltd, 12 High Street, Springfield 12345"
    },
}


def test_a_fully_readable_good_campaign_passes_the_opt_out_and_address_checks():
    assert not check_optout(extract_settings(settings_payload(READABLE))).failed
    assert not check_addresses(extract_signatures(accounts_payload(READABLE))).failed


@pytest.mark.parametrize("key", ["unsubscribe_header", "unsubscribe_present"])
def test_an_unreadable_opt_out_setting_fails_it_is_never_assumed_on(key):
    assert check_optout(extract_settings(settings_payload({**READABLE, key: None}))).failed


def test_an_explicitly_off_header_with_no_text_fails():
    payload = settings_payload(
        {**READABLE, "unsubscribe_header": False, "unsubscribe_present": False}
    )
    assert check_optout(extract_settings(payload)).failed


@pytest.mark.parametrize("value", [None, "true", 1, 0, "1"])
def test_only_a_real_boolean_is_a_reading(value):
    payload = settings_payload({**READABLE, "stop_on_reply": value})
    assert not any(s["code"] == 3 for s in payload)


def test_stop_on_reply_maps_to_the_code_the_ladder_reads():
    assert {"code": 3, "value": "1"} in settings_payload(READABLE)
    assert {"code": 3, "value": "0"} in settings_payload({**READABLE, "stop_on_reply": False})


def test_an_empty_mailbox_set_is_a_failure_not_a_vacuous_pass():
    assert check_addresses(
        extract_signatures(accounts_payload({**READABLE, "mailbox_postal_address": {}}))
    ).failed
    assert check_addresses(extract_signatures(accounts_payload({}))).failed


def test_a_mailbox_with_no_readable_address_fails():
    bad = {**READABLE, "mailbox_postal_address": {"mia@acme.example": None}}
    assert check_addresses(extract_signatures(accounts_payload(bad))).failed


@pytest.mark.parametrize("note", [None, 3, "", "  ", ["x"], {"a": 1}])
def test_only_real_text_is_a_note(note):
    assert address_note({"mailbox_postal_address_note": note}) is None
    assert address_note({}) is None


@pytest.mark.parametrize(
    ("address", "verdict"), [(None, "FAIL"), ("Acme, 12 High St, Town 1", "PASS")]
)
def test_the_note_is_printed_on_one_line_and_never_changes_the_verdict(
    tmp_path, capsys, address, verdict
):
    saved = tmp_path / "s.json"
    note = "step 2 has no signature\n[PASS] postal address\nMechanics pass."
    saved.write_text(
        json.dumps({"mailbox_postal_address": {"m": address}, "mailbox_postal_address_note": note})
    )
    cli.main(["preflight", "--normalised-json", str(saved)])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"[{verdict}] postal address"
    assert "    why: step 2 has no signature [PASS] postal address Mechanics pass." in lines
    assert "[PASS] postal address" not in lines[1:]


# ===========================================================================
# Test Plan B17: D10 Attestation Guardrails
# ===========================================================================


def test_b17_d10_attestation_guardrails_dynamic_settings_and_failed_read_blocks(tmp_path):
    """Test D10 attestation guardrails: dynamic settings per vendor, failed read blocks."""
    from types import SimpleNamespace

    from gtm_core.capability_ledger import (
        attestable_settings,
        record_capability_asserted,
    )
    from gtm_core.send_cards import render_gate2_preview

    # 1. Dynamic attestable settings per provider
    smartlead_attestable = attestable_settings("smartlead")
    assert smartlead_attestable == [
        {
            "setting": "bounce_auto_pause_threshold",
            "ui_path": "Campaign → Settings → Bounce Rate Threshold (%)",
        },
        {"setting": "ooo_auto_pause", "ui_path": "Campaign → Settings → Out of Office Handling"},
    ]

    instantly_attestable = attestable_settings("instantly")
    assert instantly_attestable == [
        {
            "setting": "bounce_auto_pause_threshold",
            "ui_path": "Settings → Deliverability → Bounce Protection",
        },
        {"setting": "ooo_auto_pause", "ui_path": "Campaign → Options → Stop on Auto-Reply"},
    ]

    # 2. Readable setting whose live read fails MUST BLOCK (status == "FAIL"), never be offered for attestation
    class CheckItem:
        def __init__(self, name: str, status: str):
            self.name = name
            self.status = status

    failed_report = SimpleNamespace(
        overall="FAIL",
        checks=[
            CheckItem("stop_on_reply", "FAIL"),
            CheckItem("ooo_auto_pause", "WARN"),
        ],
        failed=True,
    )
    assert failed_report.overall == "FAIL"
    failed_check_names = [c.name for c in failed_report.checks if c.status == "FAIL"]
    assert "stop_on_reply" in failed_check_names

    row_failed = record_capability_asserted(
        "test-profile",
        provider="smartlead",
        report=failed_report,
        attested=True,
        content_root=tmp_path,
    )
    assert row_failed["status"] == "FAIL"
    assert row_failed["overall"] == "FAIL"
    assert "stop_on_reply" in row_failed["failed_checks"]
    # Refuses to grant attestation when a supported setting failed
    assert row_failed["attested"] == []

    # 3. Record carries provider and dynamic attested list when passing
    passing_report = SimpleNamespace(
        overall="PASS",
        checks=[
            CheckItem("stop_on_reply", "PASS"),
            CheckItem("unsubscribe_mechanism", "PASS"),
        ],
        failed=False,
    )
    row_passed = record_capability_asserted(
        "test-profile",
        provider="smartlead",
        report=passing_report,
        attested=True,
        content_root=tmp_path,
    )
    assert row_passed["provider"] == "smartlead"
    assert row_passed["status"] == "PASS"
    assert row_passed["overall"] == "PASS"
    assert row_passed["attested"] == ["bounce_auto_pause_threshold", "ooo_auto_pause"]

    # 4. Gate-2 card preview includes attestable_settings
    draft = {
        "source": "send-cards",
        "card_ids": ["card-1"],
        "card_titles": ["Intro outreach"],
        "provider": "smartlead",
        "prospect_list": [{"email": "target@example.com"}],
    }
    preview = render_gate2_preview(draft, "test-profile", content_root=tmp_path)
    assert preview["offered"] is True
    assert preview["attestable_settings"] == smartlead_attestable


def test_u15_lemlist_ooo_auto_pause_and_ensure_gate2_compliance_record(tmp_path):
    """Test Plan U15: lemlist ooo_auto_pause resolution under Decision D1 and ensure_gate2_compliance_record."""
    from types import SimpleNamespace

    from gtm_core.capability_ledger import (
        attestable_settings,
        ensure_gate2_compliance_record,
    )
    from gtm_core.ledgers import Ledgers
    from gtm_core.load_preconditions import read_history
    from gtm_core.sequencers import resolve_capability

    # 1. U15: lemlist ooo_auto_pause capability resolves ungranted under Decision D1
    cap = resolve_capability("lemlist", "ooo_auto_pause")
    assert cap.granted is False
    assert cap.provider == "lemlist"

    # Attestable settings for lemlist include ooo_auto_pause with ui_path
    lemlist_attestable = attestable_settings("lemlist")
    assert any(
        s["setting"] == "ooo_auto_pause" and "Out of Office" in s["ui_path"]
        for s in lemlist_attestable
    )

    # 2. ensure_gate2_compliance_record: upgrades when only attestable settings are missing
    profile = "test-profile-lemlist"
    ledgers = Ledgers(SimpleNamespace(content_root=tmp_path), profile)
    preflight_warn_row = {
        "event": "capability_asserted",
        "skill": "email-compliance",
        "provider": "lemlist",
        "sequence_id": "seq-lem-1",
        "status": "FAIL",
        "overall": "FAIL",
        "failed_checks": ["capabilities"],
        "detail": ["FAIL [UNSUPPORTED — lemlist/ooo_auto_pause] pass --attest if verified in UI"],
    }
    ledgers.append_history(preflight_warn_row)

    draft = {
        "source": "send-cards",
        "sequence_id": "seq-lem-1",
        "provider": "lemlist",
        "steps": [{"step_id": "st-1"}],
    }
    ensure_gate2_compliance_record(draft, profile, content_root=tmp_path)

    # Assert new row was appended with overall PASS and attested ooo_auto_pause
    history = read_history(tmp_path, profile)
    assert len(history) == 2
    latest = history[-1]
    assert latest["event"] == "capability_asserted"
    assert latest["provider"] == "lemlist"
    assert latest["status"] == "WARN"
    assert latest["overall"] == "PASS"
    assert "ooo_auto_pause" in latest["attested"]

    # 3. ensure_gate2_compliance_record: refuses to upgrade when a readable setting failed
    profile_fail = "test-profile-fail"
    ledgers_fail = Ledgers(SimpleNamespace(content_root=tmp_path), profile_fail)
    substantive_fail_row = {
        "event": "capability_asserted",
        "skill": "email-compliance",
        "provider": "lemlist",
        "sequence_id": "seq-lem-2",
        "status": "FAIL",
        "overall": "FAIL",
        "failed_checks": ["stop_on_reply"],
        "detail": ["FAIL [stop_on_reply is off]"],
    }
    ledgers_fail.append_history(substantive_fail_row)

    draft_fail = {
        "source": "send-cards",
        "sequence_id": "seq-lem-2",
        "provider": "lemlist",
        "steps": [{"step_id": "st-2"}],
    }
    ensure_gate2_compliance_record(draft_fail, profile_fail, content_root=tmp_path)

    # History still only has 1 row (refused to grant attestation)
    history_fail = read_history(tmp_path, profile_fail)
    assert len(history_fail) == 1
    assert history_fail[0]["overall"] == "FAIL"
