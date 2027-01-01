"""A provider add whose local ledger write failed is still a handled opt-out (PRD-075 A1-R13.8).

The provider holds the address, the ``dnc_added`` history row exists (so the address is no longer an
open candidate), and the operator is told about the ledger by the alert. Treating it as unhandled
would raise a second approval for an address that is already on the provider's list.
"""

from __future__ import annotations

import asyncio
import csv
import dataclasses
import json
from pathlib import Path

import pytest

from agent.dnc_dispatch import DncDispatchOutcome
from agent.optout_auto_add import outcome_handled


@pytest.mark.parametrize("status", ["added", "added_ledger_failed"])
def test_the_provider_holding_the_address_is_handled(status):
    assert outcome_handled(DncDispatchOutcome(ok=True, status=status)) is True


@pytest.mark.parametrize(
    "outcome",
    [
        DncDispatchOutcome(ok=False, status="dnc_add_failed"),
        DncDispatchOutcome(ok=False, status="disabled"),
        DncDispatchOutcome(ok=True, status="dry_run"),
        DncDispatchOutcome(ok=True, status="nothing_to_do"),
    ],
)
def test_anything_else_is_not(outcome):
    assert outcome_handled(outcome) is False


# --- PRD-075 A1 remediation, Task 25 (audit 7b, D-G): through the sweep, end to end -------------------
# Sweep 1: a clear opt-out is added; the local write fails once. The add stays handled (no approval
# signal) and a `dnc.ledger_write_failed` row names the address. Sweep 2: nothing new in the inbox, the
# local write works again, and the repair writes both ledgers with NO provider DNC call.

_PAGE = {"totalItems": 1, "currentPage": 1, "itemsPerPage": 100, "totalPages": 1}


@dataclasses.dataclass
class _Cfg:
    content_root: Path
    profiles_root: Path = Path("/nonexistent")
    telegram_bot_token: str = "test-token"
    saleshandy_api_key: str = "test-key"


def _stub_provider(monkeypatch) -> list:
    """The sweep's inbox and the provider's DNC endpoints; returns the DNC calls made."""
    dnc_calls: list = []
    held: list[str] = []

    async def fake_call(method, path, *, params=None, json_body=None, api_key=None):
        if path == "/dnc" or path.startswith("/dnc/"):
            dnc_calls.append((method, path))
        if method == "GET" and path == "/dnc":
            return json.dumps({"payload": [{"id": "L1"}]})
        if method == "POST" and path == "/dnc":
            held.extend(json_body["items"])
            return json.dumps({"message": "ok"})
        if path.startswith("/dnc/"):
            details = [{"value": v, "type": "email"} for v in held]
            return json.dumps({"payload": {"dncListDetails": details, "meta": _PAGE}})
        return "{}"

    async def inbox(**kw):
        item = {"id": "t1", "lastMessageAt": "2026-09-24T14:00:00Z"}
        return json.dumps({"message": "ok", "payload": {"items": [item]}})

    async def thread(thread_id):
        msg = {"from": "sam@lee.example", "body": "Stop", "direction": "inbound"}
        body = {"id": "t1", "subject": "re: hi", "messages": [msg]}
        return json.dumps({"message": "ok", "payload": body})

    async def push(*a, **k):
        return True

    async def no_dispatch(cfg, profile, *, only=None, may_start=None, run_pack=None):
        return None

    from agent import optout_sweep

    monkeypatch.setattr("agent.mcp.saleshandy.server._call", fake_call)
    monkeypatch.setattr("agent.mcp.saleshandy.server.get_inbox_threads", inbox)
    monkeypatch.setattr("agent.mcp.saleshandy.server.get_thread", thread)
    monkeypatch.setattr("agent.gate_notify.push_optout_alert", push)
    monkeypatch.setattr(optout_sweep, "_dispatch_signals", no_dispatch)
    monkeypatch.setenv("GTM_DNC_ADD_ENABLED", "true")
    return dnc_calls


def _history(root: Path, profile: str) -> list[dict]:
    path = root / profile / "history.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


def _emails(path: Path) -> dict[str, str]:
    with path.open(newline="", encoding="utf-8") as fh:
        return {r["email"]: r["reason"] for r in csv.DictReader(fh)}


def test_the_next_sweep_repairs_a_failed_local_write_without_a_provider_call(tmp_path, monkeypatch):
    from agent import optout_sweep
    from gtm_core import suppression
    from gtm_core.paths import workspace_content_root
    from gtm_core.prospect_paths import suppression_ledger, workspace_suppression_ledger

    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root("ws-0001")
    (root / "acme").mkdir(parents=True)
    dnc_calls = _stub_provider(monkeypatch)
    real, calls = suppression.record_optouts, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        return real(*a, **k)

    monkeypatch.setattr(suppression, "record_optouts", flaky)
    cfg = _Cfg(content_root=root)

    assert asyncio.run(optout_sweep.run("acme", cfg=cfg)) == 0
    rows = _history(root, "acme")
    auto = [r for r in rows if r.get("event") == "optout_auto_add"]
    assert [r["status"] for r in auto] == ["added_ledger_failed"]
    failed = [r for r in rows if r.get("event") == "dnc.ledger_write_failed"]
    assert [r["addresses"] for r in failed] == [["sam@lee.example"]]
    signals = [r for r in rows if r.get("signal_type") == "optout_detected"]
    assert signals == [], "a handled add raised an approval signal"
    assert not suppression_ledger("acme", root).exists()
    assert dnc_calls, "control: the add reached the provider"
    before = len(dnc_calls)

    assert asyncio.run(optout_sweep.run("acme", cfg=cfg)) == 0
    assert len(dnc_calls) == before, "the repair reached the provider"
    assert _emails(suppression_ledger("acme", root)) == {"sam@lee.example": "dnc-optout"}
    assert _emails(workspace_suppression_ledger(root)) == {"sam@lee.example": "dnc-optout"}
    repaired = [r for r in _history(root, "acme") if r.get("event") == "dnc.ledger_write_repaired"]
    assert [r["repairs"] for r in repaired] == [failed[0]["failure_id"]]
