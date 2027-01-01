"""PRD-075 A1-R13.4-6 and 8 (Cut 0b): the defects the independent audit of the workspace ledger found.

Each test drives the shape the audit's red-team repro used and asserts the safe behaviour:

* the wave gate's own-company accounting is not diluted by another company's opt-outs;
* a broken company ledger does not stop an opt-out reaching the workspace ledger;
* an entry no gate could ever match is refused at the writer;
* the workspace reconcile never follows a symlink out of the workspace;
* a mixed-case company reason keeps its company-wide exclusion on an upgrade;
* a workspace row with no usable key fails the loader closed;
* ``company_label`` reads ``brand_name`` only from PROFILE.md's fenced config blocks (the "front matter"
  ``agent.profiles.read_profile_field`` describes), never from a prose line.

Every person and company here is fictional.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

import pytest

from gtm_core import suppression as s
from gtm_core import wave_gate as wg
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
    root = workspace_content_root("ws-0010")
    for slug in ("acme", "beta"):
        (root / slug).mkdir(parents=True)
        (root.parent / "profiles" / slug).mkdir(parents=True)
    return root


# ── 1. wave gate: identifiable = this company's rows ──────────────────────────────────────────


def test_another_companys_opt_out_does_not_reconcile_this_companys_count(c1):
    s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    # beta counted one opt-out it never named anywhere.
    wg.append_report(
        wg.WaveReport(wave="w1", date="2026-11-01", sends=40, opt_outs=1), "beta", content_root=c1
    )
    assert wg.optout_reconciliation("beta", c1) == (1, 0)
    ok, message = wg.check("beta", content_root=c1)
    assert not ok, message


def test_the_send_path_still_excludes_another_companys_opt_out(c1):
    s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    assert wg.unsuppressed_optouts([OPTED_OUT], "beta", c1) == []


# ── 2. a failed company write still reaches the workspace ledger ──────────────────────────────


def _break(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("addr;why\nfoo;bar\n", encoding="utf-8")  # no email/reason column


def test_a_broken_company_ledger_still_writes_the_workspace_ledger_then_raises(c1):
    _break(suppression_ledger("acme", c1))
    with pytest.raises(s.LedgerFormatError):
        s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    hit = s.load_index(workspace_suppression_ledger(c1)).match({"email": OPTED_OUT})
    assert hit is not None and hit.reason == "dnc-optout"


def test_a_company_scoped_row_is_not_sent_to_the_workspace_when_the_company_write_fails(c1):
    _break(suppression_ledger("acme", c1))
    with pytest.raises(s.LedgerFormatError):
        s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="competitor")])
    assert not workspace_suppression_ledger(c1).exists()


def test_a_broken_workspace_ledger_still_writes_the_company_ledger_then_raises(c1):
    _break(workspace_suppression_ledger(c1))
    with pytest.raises(s.LedgerFormatError):
        s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    assert s.load_index(suppression_ledger("acme", c1)).match({"email": OPTED_OUT}) is not None


def test_both_ledgers_broken_raises_with_both_failures(c1):
    _break(suppression_ledger("acme", c1))
    _break(workspace_suppression_ledger(c1))
    with pytest.raises(s.LedgerFormatError) as exc:
        s.record_optouts("acme", c1, [Suppression(email=OPTED_OUT, reason="dnc-optout")])
    # The company failure, carrying the workspace one as its cause and in a note.
    assert str(suppression_ledger("acme", c1)) in str(exc.value)
    assert isinstance(exc.value.__cause__, s.LedgerFormatError)
    assert str(workspace_suppression_ledger(c1)) in str(exc.value.__cause__)
    assert any(str(workspace_suppression_ledger(c1)) in n for n in exc.value.__notes__)


# ── 3. record() refuses an entry nothing could ever match ─────────────────────────────────────


@pytest.mark.parametrize(
    "entry",
    [
        Suppression(email="", name="Pat Example", reason="unsubscribed"),
        Suppression(email="", name="", company_domain="", reason="unsubscribed"),
        Suppression(email="   ", name="", reason="dnc-optout"),
    ],
)
def test_record_refuses_an_entry_with_no_usable_key(c1, entry):
    led = suppression_ledger("acme", c1)
    with pytest.raises(ValueError, match="no usable key"):
        s.record(led, [entry], workspace=workspace_suppression_ledger(c1), from_company="Acme")
    assert not led.exists() and not workspace_suppression_ledger(c1).exists()


def test_record_accepts_a_name_with_its_company_domain(c1):
    led = suppression_ledger("acme", c1)
    item = Suppression(email="", name="Pat Example", company_domain="example.test", reason="x")
    assert s.record(led, [item]).added == 1


# ── 4. a free-text reason stays with its company (owner, 2026-11-04) ──────────────────────────


@pytest.mark.parametrize(
    ("reason", "wide"),
    [
        ("adjacent competitor - builds same product", False),
        ("Too small for acme", False),
        ("dnc-optout", True),
        ("do-not-email", True),  # an unknown CODE still errs toward not contacting
        ("", True),
    ],
)
def test_only_a_reason_code_can_go_workspace_wide(reason, wide):
    assert s.is_workspace_wide(reason) is wide


def test_a_free_text_domain_row_stays_company_only_through_intake_and_reconcile(c1, caplog):
    domain_row = Suppression(
        email="", company_domain="prospect.example.test", reason="Too small for acme"
    )
    s.record_optouts("acme", c1, [domain_row])
    result = s.fold_workspace(c1)
    assert (result.added, result.upgraded) == (0, 0)
    assert "workspace_rows_added" not in caplog.text
    assert not workspace_suppression_ledger(c1).exists()
    probe = {"email": "cto@prospect.example.test", "company_domain": "prospect.example.test"}
    assert s.load_suppression_index("beta", c1).match(probe) is None
    assert s.load_suppression_index("acme", c1).match(probe) is not None


def test_an_opt_out_and_an_unknown_code_still_go_wide(c1):
    s.record_optouts(
        "acme",
        c1,
        [
            Suppression(email=OPTED_OUT, reason="dnc-optout"),
            Suppression(email="other@example.test", reason="do-not-email"),
        ],
    )
    beta = s.load_suppression_index("beta", c1)
    assert beta.match({"email": OPTED_OUT}) is not None
    assert beta.match({"email": "other@example.test"}) is not None


# ── 5. the workspace reconcile never follows a symlink out of the workspace ───────────────────


def test_fold_workspace_skips_a_symlinked_company_folder(c1, tmp_path):
    other = workspace_content_root("ws-0011")
    s.record(suppression_ledger("victim", other), [Suppression(email=OPTED_OUT, reason="x")])
    os.symlink(other / "victim", c1 / "planted")
    result = s.fold_workspace(c1)
    ws = workspace_suppression_ledger(c1)
    assert not ws.exists() or all(r["email"] != OPTED_OUT for r in rows(ws))
    assert any(f.startswith("planted:") for f in result.failed), result.failed


def test_fold_workspace_skips_a_symlinked_ledger_file(c1):
    other = workspace_content_root("ws-0011")
    s.record(suppression_ledger("victim", other), [Suppression(email=OPTED_OUT, reason="x")])
    led = suppression_ledger("acme", c1)
    led.parent.mkdir(parents=True)
    os.symlink(suppression_ledger("victim", other), led)
    result = s.fold_workspace(c1)
    ws = workspace_suppression_ledger(c1)
    assert not ws.exists() or all(r["email"] != OPTED_OUT for r in rows(ws))
    assert any(f.startswith("acme:") for f in result.failed), result.failed


# ── 7. a mixed-case company reason keeps its company-wide exclusion on an upgrade ─────────────


def test_a_mixed_case_competitor_keeps_its_domain_exclusion_on_upgrade(c1):
    led = suppression_ledger("acme", c1)
    led.parent.mkdir(parents=True)
    led.write_text(
        "email,name,company_domain,reason,date,note\n"
        "pat@rival.example.test,Pat Example,rival.example.test,Competitor,2026-10-01,typed\n",
        encoding="utf-8",
    )
    s.record(led, [Suppression(email="pat@rival.example.test", reason="dnc-optout")])
    other = {"email": "other@rival.example.test", "company_domain": "rival.example.test"}
    hit = s.load_index(led).match(other)
    assert hit is not None and hit.reason == "competitor"


# ── 8. a workspace row with no usable key fails the loader closed ─────────────────────────────


def test_a_workspace_row_with_no_usable_key_refuses_the_loader(c1):
    ws = workspace_suppression_ledger(c1)
    ws.parent.mkdir(parents=True)
    ws.write_text(
        "email,name,company_domain,reason,date,from_company\n"
        ",Pat Example,,unsubscribed,2026-11-01,Acme\n",
        encoding="utf-8",
    )
    with pytest.raises(s.WorkspaceLedgerUnreadable):
        s.load_suppression_index("beta", c1)


# ── 10. company_label reads the fenced config blocks only ─────────────────────────────────────


def _profile(root: Path, text: str) -> Path:
    (root / "acme").mkdir()
    (root / "acme" / "PROFILE.md").write_text(text, encoding="utf-8")
    return root


def test_company_label_ignores_a_brand_name_line_outside_the_config_blocks(tmp_path):
    text = "# Acme\n\nbrand_name: Not The Name\n\n```\nname: Pat Example\n```\n"
    assert s.company_label(_profile(tmp_path, text), "acme") == "acme"


def test_company_label_reads_brand_name_from_the_config_block(tmp_path):
    text = (
        "# Acme\n\nbrand_name: Not The Name\n\n"
        "```\ncompany:    Acme\nbrand_name: Acme Fixture Co   # shown on decks\n```\n"
    )
    assert s.company_label(_profile(tmp_path, text), "acme") == "Acme Fixture Co"


def test_company_label_reads_a_bare_key_value_profile(tmp_path):
    text = "brand_name: Acme Fixture Co\n"
    assert s.company_label(_profile(tmp_path, text), "acme") == "Acme Fixture Co"
