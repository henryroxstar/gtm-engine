"""PRD-075 A1-R13.2/R13.3: the fold and the union merge.

Both are the same operation as ``record``: a union with opt-out precedence, under the ledger lock.
Fixture people are fictional.
"""

from __future__ import annotations

import csv
import threading
from pathlib import Path

import pytest

from gtm_core import suppression
from gtm_core.prospect_paths import suppression_ledger
from gtm_core.suppression import Suppression, fold, main, merge, record

COLS = "email,name,company_domain,reason,date,note\n"


def emails_and_reasons(path: Path) -> dict[str, str]:
    with path.open(newline="", encoding="utf-8") as fh:
        return {r["email"]: r["reason"] for r in csv.DictReader(fh)}


def seed(path: Path, *rows: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(COLS + "".join(rows), encoding="utf-8")


def row(email: str, reason: str, name: str = "", domain: str = "") -> str:
    return f"{email},{name},{domain},{reason},2026-01-01,seeded\n"


@pytest.fixture
def tree(tmp_path: Path):
    """A content root holding one profile with both old spellings of the ledger."""
    root = tmp_path / "content"
    base = root / "acme" / "prospects"
    return {
        "root": root,
        "canonical": suppression_ledger("acme", root),
        "pool": base / ".pool" / "suppression.csv",  # the spelling the API and dnc_add wrote
        "legacy": base / "suppression.csv",  # the spelling email_tool_set read
    }


def test_fold_moves_both_old_spellings_into_the_canonical_file_and_removes_them(tree):
    seed(tree["canonical"], row("keep@example.test", "eval-disqualified"))
    seed(tree["pool"], row("a@example.test", "dnc-optout"))
    seed(tree["legacy"], row("b@example.test", "contacted-prior"))

    result = fold("acme", tree["root"])

    assert emails_and_reasons(tree["canonical"]) == {
        "keep@example.test": "eval-disqualified",
        "a@example.test": "dnc-optout",
        "b@example.test": "contacted-prior",
    }
    assert not tree["pool"].exists() and not tree["legacy"].exists()
    assert result.removed == 2 and result.added == 2
    assert (tree["canonical"].parent / suppression.FOLD_MARKER).is_file()


def test_fold_keeps_the_opt_out_when_the_canonical_file_holds_a_weaker_reason(tree):
    """QA-1: this is the case that used to drop the opt-out and then delete the only copy."""
    person = {"name": "Pat Example", "domain": "acme.example.test"}
    seed(tree["canonical"], row("person@example.test", "eval-disqualified", **person))
    seed(tree["pool"], row("person@example.test", "dnc-optout", **person))

    fold("acme", tree["root"])

    assert emails_and_reasons(tree["canonical"]) == {"person@example.test": "dnc-optout"}


def test_fold_can_be_re_run_after_an_interruption(tree):
    """Half-done: the rows were appended but the old file was never removed."""
    seed(tree["canonical"], row("a@example.test", "dnc-optout"))
    seed(tree["pool"], row("a@example.test", "dnc-optout"))

    fold("acme", tree["root"])
    again = fold("acme", tree["root"])

    assert emails_and_reasons(tree["canonical"]) == {"a@example.test": "dnc-optout"}
    assert not tree["pool"].exists()
    assert (again.added, again.removed) == (0, 0)


def test_the_marker_records_completion_but_never_stops_a_later_run(tree):
    """QA-5: an old-spelling file can reappear (a stale mirror, an older build) after the marker."""
    seed(tree["canonical"], row("a@example.test", "dnc-optout"))
    fold("acme", tree["root"])
    seed(tree["pool"], row("late@example.test", "dnc-optout"))

    fold("acme", tree["root"])

    assert "late@example.test" in emails_and_reasons(tree["canonical"])
    assert not tree["pool"].exists()


def test_fold_never_removes_an_old_file_it_failed_to_fold(tree, monkeypatch):
    seed(tree["pool"], row("a@example.test", "dnc-optout"))

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("gtm_core.suppression.folding.record", boom)
    with pytest.raises(OSError):
        fold("acme", tree["root"])
    aside = tree["pool"].with_name(tree["pool"].name + suppression.FOLDING_SUFFIX)
    assert aside.is_file() and "a@example.test" in aside.read_text(), (
        "the only copy of an opt-out was lost"
    )


def test_the_next_run_finishes_what_an_interrupted_one_left(tree, monkeypatch):
    seed(tree["pool"], row("a@example.test", "dnc-optout"))
    real = suppression.record
    monkeypatch.setattr(
        "gtm_core.suppression.folding.record", lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
    )
    with pytest.raises(OSError):
        fold("acme", tree["root"])
    monkeypatch.setattr("gtm_core.suppression.folding.record", real)

    fold("acme", tree["root"])

    assert emails_and_reasons(tree["canonical"]) == {"a@example.test": "dnc-optout"}
    assert not list(tree["pool"].parent.glob("suppression.csv*")), "nothing left behind"


def test_a_row_an_old_build_writes_after_the_rename_is_not_lost(tree, monkeypatch):
    """The old file is renamed aside before it is read, so an old-build writer that appends afterwards
    recreates the old path with a fresh file, which the next run folds. Reading then unlinking left a
    window in which that row was deleted unread."""
    seed(tree["pool"], row("first@example.test", "dnc-optout"))
    real = suppression.record

    def record_then_old_writer_appends(path, entries):
        result = real(path, entries)
        seed(tree["pool"], row("late@example.test", "dnc-optout"))  # an old build, mid-fold
        return result

    monkeypatch.setattr("gtm_core.suppression.folding.record", record_then_old_writer_appends)
    fold("acme", tree["root"])
    monkeypatch.setattr("gtm_core.suppression.folding.record", real)
    assert tree["pool"].is_file(), "the late row's file must survive this run"

    fold("acme", tree["root"])
    assert set(emails_and_reasons(tree["canonical"])) == {"first@example.test", "late@example.test"}


def test_a_company_level_opt_out_upgrades_a_domain_only_judgment(tree):
    """The fold's proof is about strength, not presence: a domain held as ``competitor`` must end up
    ``dnc-optout`` when the old file carries the opt-out for that domain."""
    seed(tree["canonical"], row("", "competitor", domain="rival.example.test"))
    seed(tree["pool"], row("", "dnc-optout", domain="rival.example.test"))

    fold("acme", tree["root"])

    with tree["canonical"].open(newline="", encoding="utf-8") as fh:
        reasons = [r["reason"] for r in csv.DictReader(fh)]
    assert reasons == ["dnc-optout"]


def test_fold_with_nothing_to_fold_writes_nothing(tree):
    seed(tree["canonical"], row("a@example.test", "dnc-optout"))
    result = fold("acme", tree["root"])
    assert (result.added, result.removed) == (0, 0)
    assert not (tree["canonical"].parent / suppression.FOLD_MARKER).exists()


def test_the_cli_requires_an_explicit_content_root(tree):
    with pytest.raises(SystemExit) as exc:
        main(["fold", "--profile", "acme"])
    assert exc.value.code == 2


def test_the_cli_folds(tree, capsys):
    seed(tree["pool"], row("a@example.test", "dnc-optout"))
    assert main(["fold", "--profile", "acme", "--content-root", str(tree["root"])]) == 0
    assert "a@example.test" in emails_and_reasons(tree["canonical"])
    assert "folded" in capsys.readouterr().out


# --- merge -------------------------------------------------------------------------------------


def test_merge_keeps_a_row_written_on_the_box_and_adds_the_laptops_rows(tmp_path):
    """ST-2: ``cp -p`` replaced the box's ledger with the laptop's, erasing the box-only opt-out."""
    box, laptop = tmp_path / "box.csv", tmp_path / "laptop.csv"
    seed(box, row("box-only@example.test", "dnc-optout"))
    seed(laptop, row("laptop@example.test", "competitor"))

    merge(laptop, box)

    assert emails_and_reasons(box) == {
        "box-only@example.test": "dnc-optout",
        "laptop@example.test": "competitor",
    }
    assert emails_and_reasons(laptop) == {"laptop@example.test": "competitor"}, (
        "the source is read-only"
    )


def test_merge_never_lets_a_laptop_judgment_replace_a_box_opt_out(tmp_path):
    box, laptop = tmp_path / "box.csv", tmp_path / "laptop.csv"
    person = {"name": "Pat Example", "domain": "acme.example.test"}
    seed(box, row("person@example.test", "dnc-optout", **person))
    seed(laptop, row("person@example.test", "eval-disqualified", **person))

    merge(laptop, box)

    assert emails_and_reasons(box) == {"person@example.test": "dnc-optout"}


def test_merge_upgrades_a_box_row_when_the_laptop_holds_the_opt_out(tmp_path):
    box, laptop = tmp_path / "box.csv", tmp_path / "laptop.csv"
    seed(box, row("person@example.test", "eval-disqualified"))
    seed(laptop, row("person@example.test", "dnc-optout"))

    merge(laptop, box)

    assert emails_and_reasons(box) == {"person@example.test": "dnc-optout"}


def test_merge_creates_the_destination_when_the_box_has_no_ledger_yet(tmp_path):
    laptop = tmp_path / "laptop.csv"
    seed(laptop, row("a@example.test", "dnc-optout"))
    merge(laptop, tmp_path / "new" / "box.csv")
    assert emails_and_reasons(tmp_path / "new" / "box.csv") == {"a@example.test": "dnc-optout"}


def test_a_missing_source_is_a_hard_failure_not_an_empty_merge(tmp_path, capsys):
    rc = main(
        ["merge", "--from", str(tmp_path / "absent.csv"), "--into", str(tmp_path / "box.csv")]
    )
    assert rc == 2
    assert not (tmp_path / "box.csv").exists()


def test_an_append_that_starts_during_a_merge_is_not_lost(tmp_path):
    """EA-5: the merge reads, decides and writes under the lock; so does ``record``."""
    box, laptop = tmp_path / "box.csv", tmp_path / "laptop.csv"
    seed(laptop, *(row(f"l{i}@example.test", "competitor") for i in range(200)))
    errors: list[BaseException] = []

    def appender() -> None:
        try:
            for i in range(25):
                record(box, [Suppression(email=f"live{i}@example.test", reason="dnc-optout")])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=appender)
    t.start()
    merge(laptop, box)
    t.join()

    held = emails_and_reasons(box)
    assert not errors
    assert len(held) == 225 and all(f"live{i}@example.test" in held for i in range(25))


def test_migrate_takes_the_ledger_lock(tmp_path, monkeypatch):
    """``migrate`` rewrites the ledger; a concurrent ``record`` must not interleave with it."""
    ledger = tmp_path / "suppression.csv"
    seed(ledger, row("a@example.test", "dnc-optout"))
    source = tmp_path / "pool.csv"
    source.write_text(
        "email,first,last,company_domain\na@example.test,Pat,Example,acme.example.test\n"
    )
    taken: list[Path] = []
    real = suppression.ledger_lock

    def spy(path: Path):
        taken.append(path)
        return real(path)

    monkeypatch.setattr("gtm_core.suppression.backfill.ledger_lock", spy)
    suppression.migrate(ledger, source)
    assert ledger in taken
