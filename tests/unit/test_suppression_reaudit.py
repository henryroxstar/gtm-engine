"""PRD-075 A1 Cut 0a, second audit (2026-11-04): findings N1, N2, N4, N5 and the surviving mutants.

Each test names the finding or mutant it pins. Fictional fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core import suppression
from gtm_core.prospect_paths import suppression_ledger
from gtm_core.suppression import LedgerFormatError, Suppression, fold, load, load_index, record

HEADER = "email,name,company_domain,reason,date,note\n"


def _old_file(root: Path, body: str) -> Path:
    old = root / "acme/prospects/.pool/suppression.csv"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text(HEADER + body, encoding="utf-8")
    return old


# --- N1: one batch carrying a company row and an opt-out for the same person ---------------------


def test_n1_one_batch_keeps_the_company_wide_exclusion(tmp_path):
    ledger = tmp_path / "s.csv"
    record(
        ledger,
        [
            Suppression(
                email="x@rival.example.test",
                company_domain="rival.example.test",
                reason="competitor",
            ),
            Suppression(email="x@rival.example.test", reason="dnc-optout"),
        ],
    )
    index = load_index(ledger)
    assert load(ledger)["x@rival.example.test"].reason == "dnc-optout"
    assert index.match({"email": "colleague@rival.example.test"}) is not None, (
        "the company-wide exclusion was lost when the person became an opt-out"
    )


def test_n1_the_fold_of_such_a_file_keeps_the_company_covered(tmp_path):
    _old_file(
        tmp_path,
        "x@rival.example.test,,rival.example.test,competitor,2026-01-01,\n"
        "x@rival.example.test,,,dnc-optout,2026-02-01,\n",
    )
    fold("acme", tmp_path)
    assert load_index(suppression_ledger("acme", tmp_path)).match(
        {"email": "colleague@rival.example.test"}
    )


# --- N2: reasons compare case-blind -------------------------------------------------------------


def test_n2_a_capitalised_opt_out_outranks_a_weaker_reason_in_the_fold(tmp_path):
    canon = suppression_ledger("acme", tmp_path)
    canon.parent.mkdir(parents=True)
    canon.write_text(HEADER + "v@example.test,,,eval-disqualified,2026-01-01,\n", encoding="utf-8")
    _old_file(tmp_path, "v@example.test,,,DNC-OptOut,2026-02-01,hand-entered\n")
    fold("acme", tmp_path)
    assert load(canon)["v@example.test"].reason == "dnc-optout"


def test_n2_reasons_are_written_lower_case(tmp_path):
    ledger = tmp_path / "s.csv"
    record(ledger, [Suppression(email="w@example.test", reason=" DNC-OptOut ")])
    assert "dnc-optout" in ledger.read_text(encoding="utf-8")


# --- N4: a person-key upgrade also records the address that opted out ---------------------------


def test_n4_the_opting_out_address_is_held_by_address(tmp_path):
    ledger = tmp_path / "s.csv"
    ledger.write_text(
        HEADER + "a1@acme.example.test,Ann Test,acme.example.test,eval-disqualified,2026-01-01,\n",
        encoding="utf-8",
    )
    record(
        ledger,
        [
            Suppression(
                email="a2@acme.example.test",
                name="Ann Test",
                company_domain="acme.example.test",
                reason="dnc-optout",
            )
        ],
    )
    held = load(ledger)
    assert held["a2@acme.example.test"].reason == "dnc-optout"
    assert held["a1@acme.example.test"].reason == "dnc-optout"


# --- N5: a ledger with no `reason` column is refused, not half-written ---------------------------


def test_n5_record_refuses_a_ledger_without_a_reason_column(tmp_path):
    ledger = tmp_path / "s.csv"
    ledger.write_text("email,date,note\nr@example.test,2026-01-01,\n", encoding="utf-8")
    before = ledger.read_bytes()
    with pytest.raises(LedgerFormatError):
        record(ledger, [Suppression(email="s@example.test", reason="dnc-optout")])
    assert ledger.read_bytes() == before


# --- mutant R3: the upgrade matches a mixed-case address on disk ---------------------------------


def test_r3_upgrade_of_a_mixed_case_address_lands_on_disk(tmp_path):
    ledger = tmp_path / "s.csv"
    ledger.write_text(
        HEADER + "Case@Example.test,,,eval-disqualified,2026-01-01,\n", encoding="utf-8"
    )
    result = record(ledger, [Suppression(email="case@example.test", reason="dnc-optout")])
    assert result.upgraded == 1
    assert [r.reason for r in load(ledger).values()] == ["dnc-optout"]


# --- mutant R7: the index follows a pending entry that was superseded ---------------------------


def test_r7_three_entries_for_one_person_in_one_batch_write_one_row(tmp_path):
    ledger = tmp_path / "s.csv"
    result = record(
        ledger,
        [
            Suppression(email="p@example.test", reason="eval-disqualified"),
            Suppression(email="p@example.test", reason="dnc-optout"),
            Suppression(email="p@example.test", reason="eval-wrong-person"),
        ],
    )
    assert (result.added, result.skipped) == (1, 1)
    assert load(ledger)["p@example.test"].reason == "dnc-optout"
    assert ledger.read_text(encoding="utf-8").count("p@example.test") == 1


# --- mutants F1–F3: the fold proves the rows are held before it deletes the old file ------------


def _broken_writers():
    def noop(path, entries):
        return suppression.RecordResult(0, 0, 0)

    def weaker(path, entries):
        return real_record(
            path, [e.__class__(**{**e.__dict__, "reason": "eval-disqualified"}) for e in entries]
        )

    def dropper(path, entries):
        return real_record(path, list(entries)[1:])

    real_record = suppression.record
    return {"noop": noop, "weaker": weaker, "dropper": dropper}


@pytest.mark.parametrize("kind", ["noop", "weaker", "dropper"])
def test_f_the_fold_refuses_to_delete_when_the_writer_did_not_hold_every_row(
    tmp_path, monkeypatch, kind
):
    _old_file(
        tmp_path,
        "one@example.test,,,dnc-optout,2026-01-01,\ntwo@example.test,,,dnc-optout,2026-01-01,\n",
    )
    monkeypatch.setattr("gtm_core.suppression.folding.record", _broken_writers()[kind])
    with pytest.raises(RuntimeError, match="not held as strongly"):
        fold("acme", tmp_path)
    aside = tmp_path / "acme/prospects/.pool/suppression.csv.folding"
    assert aside.exists(), "the only copy of the opt-outs was deleted"
    assert "one@example.test" in aside.read_text(encoding="utf-8")
