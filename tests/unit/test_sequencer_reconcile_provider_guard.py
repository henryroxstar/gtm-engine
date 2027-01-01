"""Tests for provider guard on sequencer_reconcile and sequencer_gone (Item B9).

Reconcile currently assumes Saleshandy sequence semantics; profiles configured
for other sequencers (instantly, smartlead, lemlist) must be refused with a clear
explanation until Phase 5.
"""

from __future__ import annotations

import argparse

import pytest

from gtm_core.sequencer_gone import check_provider_is_saleshandy
from gtm_core.sequencer_reconcile import main, run
from gtm_core.sequencer_stats_read import PayloadError


@pytest.fixture
def mock_profiles(tmp_path, monkeypatch):
    content_root = tmp_path / "content"
    profiles_root = tmp_path / "profiles"
    content_root.mkdir(parents=True)
    profiles_root.mkdir(parents=True)

    # Profile with instantly
    (content_root / "instantly-acme").mkdir()
    (profiles_root / "instantly-acme").mkdir()
    (profiles_root / "instantly-acme" / "PROFILE.md").write_text(
        "company: Instantly Acme\nemail_tool: instantly\n", encoding="utf-8"
    )

    # Profile with saleshandy
    (content_root / "saleshandy-acme").mkdir()
    (profiles_root / "saleshandy-acme").mkdir()
    (profiles_root / "saleshandy-acme" / "PROFILE.md").write_text(
        "company: Saleshandy Acme\nemail_tool: saleshandy\n", encoding="utf-8"
    )

    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content_root))
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(profiles_root))
    return profiles_root, content_root


def test_reconcile_and_gone_refuse_non_saleshandy_profile_until_phase_5(mock_profiles, tmp_path):
    profiles_root, content_root = mock_profiles

    # 1. sequencer_reconcile.run raises PayloadError for instantly profile
    dummy_seq = tmp_path / "seq.json"
    dummy_seq.write_text("[]", encoding="utf-8")
    dummy_stats = tmp_path / "stats"
    dummy_stats.mkdir()

    args = argparse.Namespace(
        profile="instantly-acme",
        sequences=dummy_seq,
        stats_dir=dummy_stats,
        record=False,
        page_size=None,
        confirm_deleted=[],
        json=False,
    )
    with pytest.raises(PayloadError) as exc:
        run(args)
    assert (
        str(exc.value)
        == "sequencer_reconcile currently supports saleshandy only (profile has email_tool=instantly; multi-vendor reconcile is gated on Phase 5)"
    )

    # 2. sequencer_reconcile.main exits with code 3 (refused on payload error)
    exit_code = main(
        [
            "--profile",
            "instantly-acme",
            "--sequences",
            str(dummy_seq),
            "--stats-dir",
            str(dummy_stats),
        ]
    )
    assert exit_code == 3

    # 3. sequencer_gone.check_provider_is_saleshandy raises for instantly
    with pytest.raises(PayloadError) as exc_gone:
        check_provider_is_saleshandy("instantly-acme", content_root=content_root)
    assert (
        str(exc_gone.value)
        == "sequencer_gone currently supports saleshandy only (profile has email_tool=instantly; multi-vendor reconcile is gated on Phase 5)"
    )

    # 4. sequencer_gone.check_provider_is_saleshandy succeeds for saleshandy
    check_provider_is_saleshandy("saleshandy-acme", content_root=content_root)
