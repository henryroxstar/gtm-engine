"""A registry row can carry `max_age_days`. Past it, the row stops standing in for a live read: the
vendor fact is kept but `readable_via_api` drops to False, so the preflight ladder falls to attestation
(WARN) and can never PASS on a stale read."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from gtm_core import sequencers
from gtm_core.capability_preflight import check_capabilities

TOML = """
[providers.demo.capabilities.stop_on_reply]
supported = true
readable_via_api = true
settable_via_api = true
source = "https://example.com/docs"
verified_on = "2026-10-01"
max_age_days = 30
ui_path = "Demo -> Settings -> Replies"

[providers.demo.capabilities.ooo_auto_pause]
supported = true
readable_via_api = false
source = "https://example.com/docs"
verified_on = "2026-10-01"
"""


@pytest.fixture
def registry(tmp_path: Path) -> Path:
    path = tmp_path / "sequencers.toml"
    path.write_text(TOML)
    return path


def _at(monkeypatch, day: str) -> None:
    monkeypatch.setattr(sequencers, "_today", lambda: datetime.date.fromisoformat(day))


def test_a_fresh_row_is_unchanged(registry, monkeypatch):
    _at(monkeypatch, "2026-10-31")
    cap = sequencers.resolve_capability("demo", "stop_on_reply", registry_path=registry)
    assert (cap.granted, cap.readable_via_api, cap.stale) == (True, True, False)


def test_a_row_exactly_at_its_limit_is_still_fresh(registry, monkeypatch):
    _at(monkeypatch, "2026-10-31")  # 30 days after 2026-10-01
    assert not sequencers.resolve_capability("demo", "stop_on_reply", registry_path=registry).stale


def test_a_row_past_its_limit_keeps_the_fact_but_loses_the_read(registry, monkeypatch):
    _at(monkeypatch, "2026-11-01")
    cap = sequencers.resolve_capability("demo", "stop_on_reply", registry_path=registry)
    assert (cap.granted, cap.readable_via_api, cap.stale) == (True, False, True)
    assert "max_age_days" in cap.reason


def test_a_stale_read_row_can_only_be_attested_never_pass(registry, monkeypatch):
    _at(monkeypatch, "2026-11-15")
    settings = [{"code": 3, "value": "1"}]
    stale = check_capabilities(
        "demo", settings, setting_codes={"stop_on_reply": 3}, registry_path=registry
    )
    assert not any(line.startswith("PASS") and "stop_on_reply" in line for line in stale.detail)


def test_a_row_with_no_limit_never_goes_stale(registry, monkeypatch):
    _at(monkeypatch, "2030-01-01")
    assert not sequencers.resolve_capability("demo", "ooo_auto_pause", registry_path=registry).stale


@pytest.mark.parametrize("bad", ["0", "-5", "true", '"30"', "1.5"])
def test_a_malformed_limit_fails_the_whole_load(tmp_path, bad):
    path = tmp_path / "sequencers.toml"
    path.write_text(TOML.replace("max_age_days = 30", f"max_age_days = {bad}"))
    with pytest.raises(ValueError, match="max_age_days"):
        sequencers._load_registry(path)
