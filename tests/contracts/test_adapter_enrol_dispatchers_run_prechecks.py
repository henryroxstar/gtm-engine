"""Every enrol dispatcher behind the shared adapter runs ``agent.enroll_adapter._prechecks``.

``agent.email_dispatch.dispatch_approved_enrollment`` hands every non-Saleshandy draft to
``agent.enroll_provider.adapter_for``: an entry of ``ADAPTER_ENROLL_DISPATCHERS`` when one is registered,
else the shared path. ``_prechecks`` is where the PRD-081 ``GE-R9(b)`` suppression re-check, the lane and
records rules, the paused-campaign check and the copy match live for those vendors, so a dispatcher that
skipped it would enrol past all of them. This probes each one (and the shared path) with ``_prechecks``
refusing, and holds that it was asked and that nothing reached the vendor.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agent import enroll_adapter
from agent.email_dispatch import EnrollDispatchOutcome
from agent.enroll_provider import ADAPTER_ENROLL_DISPATCHERS, adapter_for
from tests.support_intents import attach

_PROBE = "refused by the contract probe"
_UNREGISTERED = "probe-vendor"


class _NoVendor:
    """An adapter any call on which fails the test: the probe must refuse before the vendor."""

    PROVIDER = _UNREGISTERED
    MAX_ENROLL_ROWS = 400

    def __init__(self, *_a, **_k):
        pass

    def __getattr__(self, name):
        raise AssertionError(f"the vendor was asked {name!r} before the prechecks refused")


def _dispatchers() -> dict[str, object]:
    return {**ADAPTER_ENROLL_DISPATCHERS, _UNREGISTERED: adapter_for(_UNREGISTERED)}


def _probe(dispatcher, provider: str, monkeypatch, tmp_path) -> tuple[list[str], object]:
    """Run ``dispatcher`` with ``_prechecks`` refusing; return (who asked the prechecks, the outcome)."""
    asked: list[str] = []

    async def _refusing(adapter, cfg, ledgers, draft):
        asked.append(provider)
        return _PROBE, False

    monkeypatch.setattr(enroll_adapter, "_prechecks", _refusing)
    monkeypatch.setattr(enroll_adapter, "get_adapter_class", lambda _p: _NoVendor)
    cfg = SimpleNamespace(content_root=tmp_path, **{f"{provider}_api_key": "probe-key"})
    ledgers = attach(SimpleNamespace(profile="probe", history=[], append_history=lambda _r: None))
    draft = {
        "tool": "import_prospects_to_sequence",
        "provider": provider,
        "sequence_id": "cmp-probe",
        "prospect_list": [{"Email": "probe@example.test"}],
        "steps": [],
    }
    return asked, asyncio.run(dispatcher(cfg, ledgers, draft=draft, dry_run=False))


@pytest.mark.parametrize("provider", sorted(_dispatchers()))
def test_each_adapter_enrol_dispatcher_runs_the_prechecks(provider, monkeypatch, tmp_path):
    asked, out = _probe(_dispatchers()[provider], provider, monkeypatch, tmp_path)

    assert asked == [provider], f"{provider}'s enrol dispatcher never ran _prechecks"
    assert isinstance(out, EnrollDispatchOutcome) and out.ok is False


def test_the_probe_catches_a_dispatcher_that_skips_the_prechecks(monkeypatch, tmp_path):
    """The probe discriminates (§R18): a dispatcher that enrols without ``_prechecks`` is seen."""

    async def _bypass(cfg, ledgers, *, draft, dry_run=False, intents=None):
        return EnrollDispatchOutcome(ok=True, status="enrolled")

    asked, out = _probe(_bypass, _UNREGISTERED, monkeypatch, tmp_path)

    assert asked == [] and isinstance(out, EnrollDispatchOutcome) and out.ok is True
