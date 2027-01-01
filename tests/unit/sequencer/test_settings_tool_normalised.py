"""``get_sequence_settings`` on the shared server carries the normalised read, so a hosted run (which never
holds the vendor key) can hand it to the compliance preflight. PENDING.md, found by A13 2026-11-14.
"""

from __future__ import annotations

import json

import pytest

from agent.mcp.sequencer import server
from gtm_core.email_compliance import cli
from gtm_core.email_compliance.payloads import extract_settings
from gtm_core.preflight_bridge import normalised_settings, settings_payload
from tests.unit.sequencer.lemlist_support import KEY, mock, run


@pytest.fixture
def lemlist_server(monkeypatch):
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDER", "lemlist")
    monkeypatch.setenv("GTM_SEQUENCER_API_KEY", KEY)
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "lemlist")


def test_the_tool_returns_the_vendor_payload_and_the_normalised_read(monkeypatch, lemlist_server):
    mock(monkeypatch)
    out = json.loads(run(server.get_sequence_settings("cam_1")))
    assert out["payload"]["automation"] == {"autoReview": False}
    assert out["normalised"]["stop_on_reply"] is True
    settings = extract_settings(settings_payload(normalised_settings(out)))
    assert settings[3] == "1"


def test_a_failed_normalised_read_is_named_and_cannot_be_used(monkeypatch, lemlist_server):
    mock(monkeypatch, {("GET", "/senders"): (500, {})})
    out = json.loads(run(server.get_sequence_settings("cam_1")))
    assert out["normalised"] is None and "HTTP 500" in out["normalised_error"]
    with pytest.raises(ValueError, match="normalised"):
        normalised_settings(out)


def test_a_failed_vendor_read_stays_an_error_string(monkeypatch, lemlist_server):
    mock(monkeypatch, {("GET", "/campaigns/cam_1/settings"): (500, {})})
    assert run(server.get_sequence_settings("cam_1")).startswith("[sequencer-error]")


def test_the_operator_shape_is_still_accepted():
    bare = {"stop_on_reply": True, "mailbox_postal_address": {}}
    assert normalised_settings(bare) == bare
    for bad in ([], "x", None, {"normalised": "yes"}):
        with pytest.raises(ValueError):
            normalised_settings(bad)


def test_an_unread_result_records_a_fail_over_an_earlier_pass(monkeypatch, tmp_path):
    seen: list[dict] = []
    monkeypatch.setattr(
        "gtm_core.capability_ledger.record_asserted", lambda _profile, **row: seen.append(row)
    )
    saved = tmp_path / "settings.json"
    saved.write_text(json.dumps({"payload": {}, "normalised": None, "normalised_error": "x"}))
    argv = ["preflight", "--normalised-json", str(saved), "--provider", "lemlist"]
    assert cli.main([*argv, "--profile", "acme", "--sequence-id", "cam_1"]) == 1
    assert [(r["overall"], r["sequence_id"]) for r in seen] == [("FAIL", "cam_1")]


def test_the_preflight_reads_the_saved_tool_result(monkeypatch, lemlist_server, tmp_path, capsys):
    mock(monkeypatch)
    saved = tmp_path / "settings.json"
    saved.write_text(run(server.get_sequence_settings("cam_1")))
    code = cli.main(["preflight", "--normalised-json", str(saved), "--provider", "lemlist"])
    shown = capsys.readouterr().out
    # The read arrives; lemlist still cannot pass, because no dated registry row admits it yet.
    assert code == 1 and "DO NOT LOAD" in shown
