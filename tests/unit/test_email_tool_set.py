"""The `email_tool` writer: one key changes, nothing else moves, and only a known sequencer lands."""

from __future__ import annotations

import json

import pytest

from gtm_core.email_tool_set import (
    EmailToolError,
    _edit,
    main,
    open_optout_emails,
    set_email_tool,
)

BODY = "company: Acme Example\nemail_tool:   saleshandy   # which sequencer\nproducts:\n  - a\n"


@pytest.fixture
def roots(tmp_path):
    profiles, content = tmp_path / "profiles", tmp_path / "content"
    (profiles / "acme").mkdir(parents=True)
    (content / "acme").mkdir(parents=True)
    (profiles / "acme" / "PROFILE.md").write_text(BODY, encoding="utf-8")
    return profiles, content


def test_replaces_only_the_email_tool_line(roots):
    profiles, content = roots
    set_email_tool("acme", "Instantly ", profiles_root=profiles, content_root=content)
    assert (profiles / "acme" / "PROFILE.md").read_text() == (
        "company: Acme Example\nemail_tool: instantly\nproducts:\n  - a\n"
    )


def test_appends_when_absent_and_keeps_a_missing_final_newline_handled():
    assert (
        _edit("company: Acme Example", "lemlist") == "company: Acme Example\nemail_tool: lemlist\n"
    )
    assert _edit("", "lemlist") == "email_tool: lemlist\n"


def test_preserves_crlf_line_endings():
    assert _edit("a: 1\r\nemail_tool: x\r\nb: 2\r\n", "smartlead") == (
        "a: 1\r\nemail_tool: smartlead\r\nb: 2\r\n"
    )


@pytest.mark.parametrize(
    "bad", ["", "apollo", "gmass", "manual", "instantly\nmalicious: 1", "../x"]
)
def test_unknown_or_hostile_values_are_refused_and_nothing_is_written(roots, bad):
    profiles, content = roots
    with pytest.raises(EmailToolError) as exc:
        set_email_tool("acme", bad, profiles_root=profiles, content_root=content)
    assert exc.value.code == "email-tool-unknown"
    assert (profiles / "acme" / "PROFILE.md").read_text() == BODY


def test_two_email_tool_lines_are_ambiguous_and_untouched(roots):
    profiles, content = roots
    path = profiles / "acme" / "PROFILE.md"
    path.write_text(BODY + "email_tool: lemlist\n")
    with pytest.raises(EmailToolError) as exc:
        set_email_tool("acme", "instantly", profiles_root=profiles, content_root=content)
    assert exc.value.code == "email-tool-ambiguous"
    assert path.read_text() == BODY + "email_tool: lemlist\n"


def test_a_hostile_profile_name_is_refused(roots):
    profiles, content = roots
    with pytest.raises(EmailToolError) as exc:
        set_email_tool("../acme", "instantly", profiles_root=profiles, content_root=content)
    assert exc.value.code == "profile-name-invalid"


def test_the_set_value_is_what_a_run_reads(roots):
    from gtm_core.capability_preflight import read_email_tool

    profiles, content = roots
    set_email_tool("acme", "smartlead", profiles_root=profiles, content_root=content)
    assert read_email_tool("acme", profiles) == "smartlead"


def test_cli_exit_codes(roots, capsys):
    profiles, content = roots
    base = [
        "set",
        "--profile",
        "acme",
        "--profiles-root",
        str(profiles),
        "--content-root",
        str(content),
    ]
    assert main([*base, "--provider", "instantly"]) == 0
    assert main([*base, "--provider", "apollo"]) == 2
    assert "email-tool-unknown" in capsys.readouterr().err


# ===========================================================================
# Test Plan B15: S13 Vendor Switch Safeguards
# ===========================================================================


def test_b15_switch_refuses_when_old_vendor_has_active_campaign_until_confirmed(roots):
    profiles, content = roots
    history_file = content / "acme" / "history.jsonl"
    active_row = {
        "event": "sequence_activated_by_operator",
        "sequence_id": "seq-live-1",
        "provider": "saleshandy",
    }
    optout_row = {
        "event": "optout_detected",
        "email": "optedout@example.org",
        "provider": "saleshandy",
    }
    history_file.write_text(
        json.dumps(active_row) + "\n" + json.dumps(optout_row) + "\n",
        encoding="utf-8",
    )

    # 1. Switch refuses when old vendor has active campaign
    with pytest.raises(EmailToolError) as exc:
        set_email_tool("acme", "instantly", profiles_root=profiles, content_root=content)
    assert exc.value.code == "active_campaigns_on_previous_vendor"
    assert "seq-live-1" in exc.value.message
    # PROFILE.md is still untouched
    assert "email_tool:   saleshandy" in (profiles / "acme" / "PROFILE.md").read_text()

    # 2. Check-only does not modify PROFILE.md
    set_email_tool(
        "acme",
        "instantly",
        profiles_root=profiles,
        content_root=content,
        check_only=True,
        confirm_active_campaigns=True,
    )
    assert "email_tool:   saleshandy" in (profiles / "acme" / "PROFILE.md").read_text()

    # 3. With confirm_active_campaigns=True, switch succeeds
    set_email_tool(
        "acme",
        "instantly",
        profiles_root=profiles,
        content_root=content,
        confirm_active_campaigns=True,
    )
    assert "email_tool: instantly\n" in (profiles / "acme" / "PROFILE.md").read_text()

    # 4. open_optout_emails finds the opt-out
    assert open_optout_emails(content, "acme") == ["optedout@example.org"]


def test_open_optout_emails_reads_the_misplaced_spelling_until_the_fold_has_run(tmp_path):
    """Opt-outs the API and dnc_add wrote to ``prospects/.pool/`` before the one path was fixed are
    unread by every gate; the email-tool switch check must still see them (PRD-075 A1-R13.1)."""
    from gtm_core.email_tool_set import open_optout_emails

    misplaced = tmp_path / "acme" / "prospects" / ".pool" / "suppression.csv"
    misplaced.parent.mkdir(parents=True)
    misplaced.write_text("email,reason,date,note\nperson@example.test,dnc-optout,2026-01-01,x\n")
    assert "person@example.test" in open_optout_emails(tmp_path, "acme")
