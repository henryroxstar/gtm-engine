"""PI-T10 log leg: opt-out failure warnings carry a keyed short tag, never the raw address.

``agent.optout_auto_add._auto_add`` and ``agent.optout_sweep._escalate`` log a WARNING when
the automatic DNC add / the Telegram alert fails. Those lines used to interpolate the raw
email; GDPR Art. 17 erasure cannot reach a log line, so the address must never be written
there (PRD-101 PI-R3.3). The tag is ``gtm_core.keyed_hash.short_tag``: deterministic,
non-reversible, and safe on the log path even without a key (t0 fallback) or with a blank
value (constant).
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from gtm_core import keyed_hash

EMAIL = "per***e@example.com"
MASTER = "unit-test-master-key-0123456789abcdef"


def _no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (keyed_hash.MASTER_ENV, keyed_hash.RUN_SCOPE_ENV, "GTM_WORKSPACE_ID"):
        monkeypatch.delenv(var, raising=False)


class TestShortTag:
    def test_keyed_tag_is_deterministic_and_never_the_value(self, monkeypatch):
        monkeypatch.setenv(keyed_hash.MASTER_ENV, MASTER)
        tag = keyed_hash.short_tag(EMAIL)
        assert tag.startswith("t1:")
        assert tag == keyed_hash.short_tag(EMAIL)
        assert "@" not in tag
        assert EMAIL not in tag
        assert "person" not in tag

    def test_normalises_strip_and_lower(self, monkeypatch):
        monkeypatch.setenv(keyed_hash.MASTER_ENV, MASTER)
        assert keyed_hash.short_tag("  Per***e@Example.COM \n") == keyed_hash.short_tag(EMAIL)

    def test_fallback_without_key_never_raises(self, monkeypatch):
        _no_key(monkeypatch)
        tag = keyed_hash.short_tag(EMAIL)
        assert tag.startswith("t0:")
        assert tag == keyed_hash.short_tag(EMAIL)
        assert "@" not in tag
        assert EMAIL not in tag

    def test_blank_value_is_a_constant_never_a_raise(self, monkeypatch):
        _no_key(monkeypatch)
        assert keyed_hash.short_tag("") == "t1:empty"
        assert keyed_hash.short_tag("   ") == "t1:empty"
        monkeypatch.setenv(keyed_hash.MASTER_ENV, MASTER)
        assert keyed_hash.short_tag("") == "t1:empty"

    def test_distinct_values_get_distinct_tags(self, monkeypatch):
        monkeypatch.setenv(keyed_hash.MASTER_ENV, MASTER)
        assert keyed_hash.short_tag(EMAIL) != keyed_hash.short_tag("oth***r@example.com")


class TestOptoutFailureLogs:
    def test_auto_add_failure_logs_tag_not_address(self, monkeypatch, caplog):
        monkeypatch.setenv(keyed_hash.MASTER_ENV, MASTER)

        async def boom(*a, **k):
            raise RuntimeError("provider down")

        monkeypatch.setattr("agent.dnc_dispatch.dispatch_approved_dnc_add", boom)
        from agent import optout_auto_add

        with caplog.at_level(logging.WARNING, logger="agent.optout_auto_add"):
            outcome = asyncio.run(optout_auto_add._auto_add(None, None, EMAIL))
        assert outcome.status == "dnc_add_failed"
        warnings = [r for r in caplog.records if "automatic DNC add failed" in r.getMessage()]
        assert len(warnings) == 1
        message = warnings[0].getMessage()
        assert keyed_hash.short_tag(EMAIL) in message
        assert "@" not in message
        assert EMAIL not in message

    def test_escalate_failure_logs_tag_not_address(self, monkeypatch, caplog, tmp_path):
        monkeypatch.setenv(keyed_hash.MASTER_ENV, MASTER)

        async def boom(*a, **k):
            raise RuntimeError("telegram down")

        monkeypatch.setattr("agent.gate_notify.push_optout_alert", boom)
        from agent import optout_sweep

        cfg = SimpleNamespace(profiles_root=tmp_path)
        match = SimpleNamespace(email=EMAIL)
        with caplog.at_level(logging.WARNING, logger="agent.optout_sweep"):
            ok = asyncio.run(optout_sweep._escalate(cfg, "acme", match))
        assert ok is False
        warnings = [r for r in caplog.records if "push_optout_alert failed" in r.getMessage()]
        assert len(warnings) == 1
        message = warnings[0].getMessage()
        assert keyed_hash.short_tag(EMAIL) in message
        assert "@" not in message
        assert EMAIL not in message

    def test_failure_logs_without_key_still_never_leak(self, monkeypatch, caplog, tmp_path):
        _no_key(monkeypatch)

        async def boom(*a, **k):
            raise RuntimeError("telegram down")

        monkeypatch.setattr("agent.gate_notify.push_optout_alert", boom)
        from agent import optout_sweep

        cfg = SimpleNamespace(profiles_root=tmp_path)
        match = SimpleNamespace(email=EMAIL)
        with caplog.at_level(logging.WARNING, logger="agent.optout_sweep"):
            asyncio.run(optout_sweep._escalate(cfg, "acme", match))
        message = next(
            r.getMessage() for r in caplog.records if "push_optout_alert failed" in r.getMessage()
        )
        assert keyed_hash.short_tag(EMAIL) in message
        assert EMAIL not in message
        assert "@" not in message
