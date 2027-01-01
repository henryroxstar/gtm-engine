"""The vendor-neutral do-not-contact ADD (Instantly, Smartlead, lemlist), driven by a fake adapter.

Properties held for every vendor: the kill switch comes first; the brain can narrow the list and never
widen it; a ledger row exists only after a re-read shows the address on the vendor's list; there is no
removal call; and a profile that has moved to another vendor refuses the old approval.
"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest

from agent import dnc_dispatch
from agent.mcp.sequencer.adapter import SequencerAdapter


class FakeAdapter(SequencerAdapter):
    PROVIDER = "instantly"
    held: set = set()
    calls: list = []
    add_result = '{"ok": true}'
    accept_but_ignore = False
    read_error = False

    async def dnc_values(self):
        FakeAdapter.calls.append(("read",))
        return "[sequencer-error] HTTP 500" if FakeAdapter.read_error else set(FakeAdapter.held)

    async def dnc_add(self, values):
        FakeAdapter.calls.append(("add", tuple(values)))
        if not FakeAdapter.accept_but_ignore and not FakeAdapter.add_result.startswith("[seq"):
            FakeAdapter.held |= set(values)
        return FakeAdapter.add_result


@dataclasses.dataclass
class _Cfg:
    content_root: Path
    instantly_api_key: str | None = "k"
    saleshandy_api_key: str | None = "s"


class _Ledgers:
    def __init__(self, rows=(), profile="example"):
        self._rows, self.written, self.profile = list(rows), [], profile

    def iter_history(self):
        return iter(self._rows)

    def append_history(self, record):
        self.written.append(record)
        self._rows.append(record)


def _optout(email):
    return {"event": "optout_detected", "email": email}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GTM_DNC_ADD_ENABLED", "true")
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "saleshandy,instantly")
    monkeypatch.setattr("agent.dnc_adapter.get_adapter_class", lambda _p: FakeAdapter)
    monkeypatch.setattr(
        "gtm_core.capability_preflight.read_email_tool", lambda *_a, **_k: "instantly"
    )
    FakeAdapter.held, FakeAdapter.calls = set(), []
    FakeAdapter.add_result, FakeAdapter.accept_but_ignore, FakeAdapter.read_error = (
        '{"ok": true}',
        False,
        False,
    )


def _run(tmp_path, rows, draft, **kw):
    ledgers = _Ledgers(rows)
    out = asyncio.run(
        dnc_dispatch.dispatch_approved_dnc_add(
            _Cfg(tmp_path), ledgers, draft={"provider": "instantly", **draft}, **kw
        )
    )
    return out, ledgers


def test_an_evidenced_address_is_added_read_back_and_recorded_with_its_vendor(tmp_path):
    out, ledgers = _run(
        tmp_path, [_optout("dana@acme.example")], {"addresses": ["Dana@Acme.example "]}
    )
    assert (out.status, out.ok, out.added) == ("added", True, ("dana@acme.example",))
    assert FakeAdapter.held == {"dana@acme.example"}
    row = ledgers.written[-1]
    assert row["event"] == "dnc_added" and row["provider"] == "instantly"
    assert row["confirmed_by_read_back"] is True


def test_a_failed_local_write_is_surfaced_on_the_adapter_path_too(tmp_path, monkeypatch):
    """The vendor already holds the address, so this is not a failed add; but the local gates do not see
    it. The adapter path used to log a warning and report plain success (PRD-075 A1-R13.8)."""

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("gtm_core.suppression.writer.record", boom)
    out, _ = _run(tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]})
    assert (out.ok, out.status) == (True, "added_ledger_failed")
    assert out.added == ("dana@acme.example",)
    assert "disk full" in out.operator_line()


def test_the_draft_can_narrow_the_ledger_but_never_widen_it(tmp_path):
    out, _ = _run(
        tmp_path,
        [_optout("dana@acme.example")],
        {"addresses": ["dana@acme.example", "rival@competitor.example"]},
    )
    assert out.added == ("dana@acme.example",) and out.refused == ("rival@competitor.example",)
    assert "rival@competitor.example" not in FakeAdapter.held


def test_an_address_with_no_open_row_adds_nothing(tmp_path):
    out, _ = _run(tmp_path, [], {"addresses": ["rival@competitor.example"]})
    assert (out.status, out.ok) == ("nothing_to_do", False)
    assert [c for c in FakeAdapter.calls if c[0] == "add"] == []


@pytest.mark.parametrize("value", [None, "", "false", "0", "no", "off", "TRUEISH"])
def test_the_kill_switch_is_checked_before_anything_reaches_the_vendor(
    tmp_path, monkeypatch, value
):
    if value is None:
        monkeypatch.delenv("GTM_DNC_ADD_ENABLED")
    else:
        monkeypatch.setenv("GTM_DNC_ADD_ENABLED", value)
    out, _ = _run(tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]})
    assert out.status == "disabled" and FakeAdapter.calls == []


def test_a_vendor_that_accepts_but_does_not_hold_the_address_records_nothing(tmp_path):
    FakeAdapter.accept_but_ignore = True
    out, ledgers = _run(
        tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]}
    )
    assert (out.status, out.ok) == ("dnc_add_failed", False)
    assert ledgers.written == []


def test_an_unreadable_read_back_records_nothing(tmp_path):
    FakeAdapter.read_error = True
    out, ledgers = _run(
        tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]}
    )
    assert not out.ok and ledgers.written == []


def test_a_vendor_error_on_the_write_records_nothing(tmp_path):
    FakeAdapter.add_result = "[sequencer-error] HTTP 400"
    out, ledgers = _run(
        tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]}
    )
    assert (out.status, out.ok) == ("dnc_add_failed", False) and ledgers.written == []


def test_an_address_the_vendor_already_holds_is_not_sent_again_but_is_still_recorded(tmp_path):
    FakeAdapter.held = {"dana@acme.example"}
    out, ledgers = _run(
        tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]}
    )
    assert out.ok and [c for c in FakeAdapter.calls if c[0] == "add"] == []
    assert ledgers.written[-1]["event"] == "dnc_added"


def test_a_dry_run_reaches_nothing(tmp_path):
    out, _ = _run(
        tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]}, dry_run=True
    )
    assert out.status == "dry_run" and FakeAdapter.calls == []


def test_an_approval_for_one_vendor_is_refused_after_the_profile_moves(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "gtm_core.capability_preflight.read_email_tool", lambda *_a, **_k: "saleshandy"
    )
    out, _ = _run(tmp_path, [_optout("dana@acme.example")], {"addresses": ["dana@acme.example"]})
    assert out.status == "dnc_add_failed" and FakeAdapter.calls == []


def test_a_missing_key_is_not_configured(tmp_path):
    ledgers = _Ledgers([_optout("dana@acme.example")])
    out = asyncio.run(
        dnc_dispatch.dispatch_approved_dnc_add(
            _Cfg(tmp_path, instantly_api_key=None),
            ledgers,
            draft={"provider": "instantly", "addresses": ["dana@acme.example"]},
        )
    )
    assert out.status == "not_configured"


def test_the_vendor_write_happens_inside_the_dnc_context():
    import ast

    source = Path(__import__("agent.dnc_adapter", fromlist=["x"]).__file__).read_text()
    fn = next(
        n
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "_write_and_read_back"
    )
    inside = {
        getattr(c.func, "attr", "")
        for w in ast.walk(fn)
        if isinstance(w, ast.With)
        for c in ast.walk(w)
        if isinstance(c, ast.Call)
    }
    assert "dnc_add" in inside


def test_no_removal_call_exists_in_the_adapter_dnc_module():
    source = Path(__import__("agent.dnc_adapter", fromlist=["x"]).__file__).read_text().lower()
    for word in ("remove", "delete", "resubscribe", "unsuppress"):
        assert f".{word}" not in source and f"def {word}" not in source


# --- PRD-075 A1 remediation, Task 25 (audit 7b, D-G): the adapter path records the failure and is repaired
# locally, with no vendor call.


def test_the_adapter_path_records_the_failure_and_the_repair_calls_no_vendor(tmp_path, monkeypatch):
    import csv

    from agent.dnc_ledger_repair import repair_ledger_writes
    from agent.ledgers import Ledgers
    from gtm_core import suppression
    from gtm_core.prospect_paths import suppression_ledger

    real, calls = suppression.record_optouts, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        return real(*a, **k)

    monkeypatch.setattr(suppression, "record_optouts", flaky)
    ledgers = Ledgers(_Cfg(tmp_path), "example")
    ledgers.append_history(_optout("dana@acme.example"))
    out = asyncio.run(
        dnc_dispatch.dispatch_approved_dnc_add(
            _Cfg(tmp_path),
            ledgers,
            draft={"provider": "instantly", "addresses": ["dana@acme.example"]},
        )
    )
    assert out.status == "added_ledger_failed"
    failed = [r for r in ledgers.iter_history() if r.get("event") == "dnc.ledger_write_failed"]
    assert len(failed) == 1 and failed[0]["addresses"] == ["dana@acme.example"]
    vendor_calls = list(FakeAdapter.calls)

    assert repair_ledger_writes(tmp_path, "example") == 1
    assert FakeAdapter.calls == vendor_calls, "the repair reached the vendor"
    with suppression_ledger("example", tmp_path).open(newline="", encoding="utf-8") as fh:
        assert [(r["email"], r["reason"]) for r in csv.DictReader(fh)] == [
            ("dana@acme.example", "dnc-optout")
        ]
