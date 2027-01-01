"""PRD-075 A1 re-audit item 8: the DNC ledger repair beside a company delete.

The boot repair and the sweep wrote a company's ledger without the company lock and without asking
whether the company was still live, so a repair running beside a delete could leave a folder holding
opt-out data after the company was gone. Fictional names only.
"""

from __future__ import annotations

import csv
from types import SimpleNamespace

import pytest

from agent import dnc_ledger_repair as repair
from agent.ledgers import Ledgers
from gtm_core import suppression
from gtm_core.locks import profile_lock
from gtm_core.paths import workspace_content_root
from gtm_core.prospect_paths import suppression_ledger, workspace_suppression_ledger

# a suite about other rules than PRD-086 HS-R6 (086-D13): every workspace may run unisolated
pytestmark = pytest.mark.usefixtures("isolation_lifted")

GAP = "gap@example.test"


@pytest.fixture
def c1(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root("ws-0001")
    root.mkdir(parents=True)
    return root


def _emails(path):
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as fh:
        return {r["email"]: r["reason"] for r in csv.DictReader(fh)}


def _open_failure(root, profile="acme", address=GAP):
    cfg = SimpleNamespace(content_root=root)
    repair.record_failure(cfg, Ledgers(cfg, profile), [address], company_live=True, error="OSError")


def _events(root, profile):
    led = Ledgers(SimpleNamespace(content_root=root), profile)
    return [r.get("event") for r in led.iter_history()]


def test_a_held_company_lock_skips_the_repair_and_writes_nothing(c1):
    _open_failure(c1)
    with profile_lock(c1, "acme"):
        assert repair.repair_ledger_writes(c1, "acme") == 0
    assert not suppression_ledger("acme", c1).exists()
    assert not workspace_suppression_ledger(c1).exists()
    assert "dnc.ledger_write_repaired" not in _events(c1, "acme")
    # the row stayed open: the next pass, with the lock free, repairs it
    assert repair.repair_ledger_writes(c1, "acme") == 1
    assert _emails(workspace_suppression_ledger(c1)) == {GAP: "dnc-optout"}


def test_a_not_live_company_is_repaired_into_the_workspace_ledger_only(c1):
    """The boot pass asks the caller's liveness test. A company being deleted is not live, so its row goes
    to the workspace ledger and the company's own folder gets no ledger."""
    _open_failure(c1)
    asked = []

    def live_of(profile):
        asked.append(profile)
        return False

    assert repair.repair_ledger_writes(c1, "acme", live_of=live_of) == 1
    assert asked == ["acme"]
    assert _emails(workspace_suppression_ledger(c1)) == {GAP: "dnc-optout"}
    assert not (c1 / "acme" / "prospects").exists(), "the repair wrote into a company being deleted"
    assert "dnc.ledger_write_repaired" in _events(c1, "_system")


def test_a_liveness_test_that_cannot_answer_counts_as_not_live(c1):
    _open_failure(c1)

    def down(profile):
        raise ConnectionError("database unreachable")

    assert repair.repair_ledger_writes(c1, "acme", live_of=down) == 1
    assert _emails(workspace_suppression_ledger(c1)) == {GAP: "dnc-optout"}
    assert not (c1 / "acme" / "prospects").exists()


def test_a_live_company_is_still_repaired_into_both_ledgers(c1):
    _open_failure(c1)
    assert repair.repair_ledger_writes(c1, "acme", live_of=lambda p: True) == 1
    assert _emails(suppression_ledger("acme", c1)) == {GAP: "dnc-optout"}
    assert _emails(workspace_suppression_ledger(c1)) == {GAP: "dnc-optout"}


def test_the_boot_pass_hands_each_workspace_its_own_liveness_test(c1):
    _open_failure(c1)
    seen = []

    def live_of(workspace_id, profile):
        seen.append((workspace_id, profile))
        return False

    assert repair.repair_all_workspaces(c1.parent.parent, live_of=live_of) == 1
    assert seen == [("ws-0001", "acme")]
    assert not (c1 / "acme" / "prospects").exists()


def test_a_company_with_nothing_open_is_not_looked_up(c1):
    """No failure row, no liveness question (the boot pass must not query the database per company)."""
    Ledgers(SimpleNamespace(content_root=c1), "acme").append_history({"event": "x"})

    def never(workspace_id, profile):
        raise AssertionError("asked about a company with nothing to repair")

    assert repair.repair_all_workspaces(c1.parent.parent, live_of=never) == 0


def test_the_company_ledger_write_refuses_to_create_a_missing_company_folder(c1):
    entry = suppression.Suppression(email=GAP, reason="dnc-optout")
    with pytest.raises(FileNotFoundError, match="acme"):
        suppression.record_optouts(
            "acme", c1, [entry], company_live=True, require_company_folder=True
        )
    assert not (c1 / "acme").exists(), "the write created the company folder"
    assert not workspace_suppression_ledger(c1).exists(), "nothing is half-written"


def test_a_company_folder_deleted_before_the_write_is_not_recreated(c1, monkeypatch):
    """The folder is there when the failure row is read and gone when the repair writes (the delete
    finished in between): the repair must not bring it back with an opt-out ledger in it."""
    _open_failure(c1)
    import shutil

    real = repair._repair_one

    def delete_then_repair(*a, **k):
        shutil.rmtree(c1 / "acme")
        return real(*a, **k)

    monkeypatch.setattr(repair, "_repair_one", delete_then_repair)
    assert repair.repair_ledger_writes(c1, "acme") == 1
    assert not (c1 / "acme").exists(), "the repair brought the deleted company's folder back"
    assert _emails(workspace_suppression_ledger(c1)) == {GAP: "dnc-optout"}, "the opt-out is kept"


def test_intake_still_creates_the_folder_of_a_live_company_that_has_none_yet(c1):
    """Only the repair refuses to create it; a first opt-out for a live company must still be written."""
    entry = suppression.Suppression(email=GAP, reason="dnc-optout")
    suppression.record_optouts("acme", c1, [entry], company_live=True)
    assert _emails(suppression_ledger("acme", c1)) == {GAP: "dnc-optout"}
