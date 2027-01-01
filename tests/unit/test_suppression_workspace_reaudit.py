"""PRD-075 A1-R13.4-6 (Cut 0b): the defects the second audit of the workspace ledger found.

* the email-tool switch check (``open_optout_emails``) reads through the one loader, so it sees another
  company's opt-out on a hosted workspace and refuses on a ledger it cannot read;
* a symlinked workspace ledger folder or file is refused on write, fold and read, so one workspace's
  opt-outs (its PII) never land in another's;
* a company lock timeout after the workspace row was written says so;
* research drops are recorded as ``dropped-in-research``, the verdict kept in the note;
* a free-text reason that names an opt-out still goes workspace-wide (owner default).

Every person and company here is fictional.
"""

from __future__ import annotations

import csv
import fcntl
import os
from pathlib import Path

import pytest

from gtm_core import suppression as s
from gtm_core.paths import workspace_content_root
from gtm_core.prospect_paths import suppression_ledger, workspace_suppression_ledger
from gtm_core.suppression import Suppression

OPTED_OUT = "person@example.test"


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture
def c1(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root("ws-0020")
    for slug in ("acme", "beta"):
        (root / slug).mkdir(parents=True)
        (root.parent / "profiles" / slug).mkdir(parents=True)
    return root


# ── A. open_optout_emails reads through the one loader ─────────────────────────────────────────


def test_open_optout_emails_sees_another_companys_opt_out_on_c1(c1):
    from gtm_core.email_tool_set import open_optout_emails

    s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    assert OPTED_OUT in open_optout_emails(c1, "beta")


def test_open_optout_emails_refuses_when_the_workspace_ledger_cannot_be_read(c1):
    from gtm_core.email_tool_set import open_optout_emails

    ws = workspace_suppression_ledger(c1)
    ws.parent.mkdir(parents=True)
    ws.write_text("addr;why\nfoo;bar\n", encoding="utf-8")
    with pytest.raises(s.WorkspaceLedgerUnreadable):
        open_optout_emails(c1, "beta")


def test_open_optout_emails_refuses_when_the_company_ledger_cannot_be_read(c1):
    from gtm_core.email_tool_set import open_optout_emails

    led = suppression_ledger("beta", c1)
    s.record(led, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    os.chmod(led, 0)
    try:
        # A gate-loader refusal (A1 remediation Task 22: the company read is the gate loader's, which
        # names the file it cannot read rather than passing the bare OSError up).
        with pytest.raises(s.CompanyLedgerUnreadable):
            open_optout_emails(c1, "beta")
    finally:
        os.chmod(led, 0o600)


# ── B. a symlinked workspace ledger is refused on write, fold and read ─────────────────────────


@pytest.fixture
def other_ws(c1) -> Path:
    """Another workspace whose ledger already holds a row; ``c1``'s ledger will be pointed at it."""
    other = workspace_content_root("ws-0021")
    (other / "victim").mkdir(parents=True)
    s.record_optouts("victim", other, [Suppression(email="held@example.test", reason="dnc-optout")])
    return other


@pytest.fixture(params=["folder", "file"])
def planted(request, c1, other_ws) -> Path:
    target = workspace_suppression_ledger(other_ws)
    mine = c1 / target.parent.name
    if request.param == "folder":
        os.symlink(target.parent, mine)
    else:
        mine.mkdir()
        os.symlink(target, mine / target.name)
    return target


def test_a_symlinked_workspace_ledger_refuses_the_write(c1, planted):
    before = planted.read_bytes()
    with pytest.raises(s.WorkspaceLedgerUnsafe):
        s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    assert planted.read_bytes() == before


def test_a_symlinked_workspace_ledger_refuses_the_fold(c1, planted):
    s.record(suppression_ledger("acme", c1), [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    before = planted.read_bytes()
    with pytest.raises(s.WorkspaceLedgerUnsafe):
        s.fold_workspace(c1)
    assert planted.read_bytes() == before
    (report,) = [r for r in s.fold_all_workspaces(c1.parent.parent) if r["workspace"] == "ws-0020"]
    assert "WorkspaceLedgerUnsafe" in report["error"]
    assert planted.read_bytes() == before


def test_a_symlinked_workspace_ledger_fails_the_gate_loader_closed(c1, planted):
    with pytest.raises(s.WorkspaceLedgerUnreadable):
        s.load_suppression_index("beta", c1)
    with pytest.raises(s.WorkspaceLedgerUnreadable):
        s.match_scoped({"email": "held@example.test"}, c1)


def test_a_workspace_ledger_folder_that_is_a_real_folder_is_fine(c1):
    s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    assert s.load_suppression_index("beta", c1).match({"email": OPTED_OUT}) is not None


# ── C. a company lock timeout after the workspace write says what was saved ────────────────────


def test_a_company_lock_timeout_says_the_workspace_ledger_was_written(c1):
    led = suppression_ledger("acme", c1)
    led.parent.mkdir(parents=True)
    with (led.parent / s.LOCK_NAME).open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        with pytest.raises(s.LedgerLockTimeout) as exc:
            s.record(
                led,
                [Suppression(email=OPTED_OUT, reason="dnc-optout")],
                workspace=workspace_suppression_ledger(c1),
                from_company="Acme",
                lock_timeout=0.2,
            )
    assert exc.value.written == ("workspace",)
    assert [r["email"] for r in rows(workspace_suppression_ledger(c1))] == [OPTED_OUT]


def test_a_company_lock_timeout_with_nothing_wide_wrote_nothing(c1):
    led = suppression_ledger("acme", c1)
    led.parent.mkdir(parents=True)
    with (led.parent / s.LOCK_NAME).open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        with pytest.raises(s.LedgerLockTimeout) as exc:
            s.record(
                led,
                [Suppression(email=OPTED_OUT, reason="competitor")],
                workspace=workspace_suppression_ledger(c1),
                lock_timeout=0.2,
            )
    assert getattr(exc.value, "written", ()) == ()


# ── E. research drops are written as dropped-in-research, the verdict in the note ──────────────


def test_a_research_drop_is_company_scoped_and_keeps_its_verdict_in_the_note(c1):
    from gtm_core.ledger_integrity import enforce_drop_suppression

    item = {
        "company": "Faraway Example",
        "domain": "faraway.example.test",
        "email": "lead@faraway.example.test",
        "verdict": "drop",
        "verdict_reason": "out-of-region",
    }
    assert enforce_drop_suppression("acme", [item], content_root=c1) == 1
    (row,) = rows(suppression_ledger("acme", c1))
    assert row["reason"] == "dropped-in-research"
    assert "out-of-region" in row["note"] and "Faraway Example" in row["note"]
    s.fold_workspace(c1)
    assert not workspace_suppression_ledger(c1).exists()
    assert s.load_suppression_index("beta", c1).match({"email": item["email"]}) is None


# ── F. free text that names an opt-out still goes workspace-wide (owner default) ───────────────


@pytest.mark.parametrize(
    ("reason", "wide"),
    [
        ("dnc optout", True),
        ("dnc\xa0optout", True),
        ("unsubscribed via reply", True),
        ("dnc-optout (replied STOP)", True),
        ("asked us to opt out\tby email", True),
        ("Adjudicated unbuyable during verification", False),
        ("Too small for acme", False),
    ],
)
def test_free_text_that_names_an_opt_out_goes_workspace_wide(reason, wide):
    assert s.is_workspace_wide(reason) is wide
