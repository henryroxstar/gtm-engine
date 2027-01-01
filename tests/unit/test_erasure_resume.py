"""PRD-116 ER-R2/ER-R3, the file stores: an erasure that stops part-way can be run again to the end.

The person has a second address that only files hold. Each test stops a run at one point and then
runs it again with the same id, asked by the first address alone, as a person retrying would.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from gtm_core import erasure_files, keyed_hash
from gtm_core.erasure import ErasureRefused, Subject, erase_files
from gtm_core.erasure_subject import Receipt
from gtm_core.locks import profile_lock

EMAIL = "dana.renner@forgeworks.example"
SECOND = "d.renner@halyards.example"
THIRD = "dana@tidewater.example"
BYSTANDER = "sam.renner@halyards.example"


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)


def _csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=sorted({k for r in rows for k in r}))
        writer.writeheader()
        writer.writerows(rows)


def _addresses_in(path: Path) -> set[str]:
    with path.open(newline="", encoding="utf-8") as fh:
        return {v for row in csv.DictReader(fh) for v in row.values() if v and "@" in v}


def _addresses(root: Path) -> set[str]:
    """Every address still in a prospect file."""
    return set().union(*(_addresses_in(p) for p in root.rglob("prospects/*.csv")))


def _tree(root: Path) -> None:
    """``a-link`` sorts first and links the first address to the second; ``b-link`` links the second
    to the third; the other files hold one address each."""
    home = root / "acme" / "prospects"
    _csv(home / "a-link.csv", [{"email": EMAIL, "secondary_email": SECOND}])
    _csv(home / "b-link.csv", [{"email": SECOND, "secondary_email": THIRD}])
    _csv(home / "c-second.csv", [{"email": SECOND}, {"email": BYSTANDER}])
    _csv(home / "d-third.csv", [{"email": THIRD}])


def _erase(root: Path, tmp_path: Path, **kwargs):
    return erase_files(
        root,
        Subject(EMAIL),
        workspace_id="local",
        erasure_log=tmp_path / "witness" / "erasure-log.jsonl",
        **kwargs,
    )


@pytest.mark.parametrize("stop_after", [1, 2, 3])
def test_er_r2_a_run_stopped_part_way_still_finds_the_other_addresses(
    tmp_path, monkeypatch, stop_after
):
    root = tmp_path / "content"
    _tree(root)
    sweep, done = erasure_files._sweep_one, []

    def _dies(path, *args):
        if path.suffix == ".csv" and len(done) == stop_after:
            raise OSError("disk went away")
        sweep(path, *args)
        if path.suffix == ".csv":
            done.append(path.name)

    with monkeypatch.context() as broken:
        broken.setattr(erasure_files, "_sweep_one", _dies)
        with pytest.raises(OSError):
            _erase(root, tmp_path, erasure_id="er-0000000000000001")
    _erase(root, tmp_path, erasure_id="er-0000000000000001")

    assert _addresses(root) == {BYSTANDER}


def test_er_r2_a_busy_company_is_found_before_anything_is_erased(tmp_path):
    root = tmp_path / "content"
    _tree(root)
    _csv(root / "beta" / "prospects" / "e.csv", [{"email": EMAIL}])
    before = _addresses(root)

    with profile_lock(root, "beta"), pytest.raises(ErasureRefused, match="busy"):
        _erase(root, tmp_path)

    assert _addresses(root) == before


def test_er_r1_a_failed_database_step_leaves_the_files_that_link_the_addresses(tmp_path):
    root = tmp_path / "content"
    _tree(root)

    def _database_down() -> None:
        raise OSError("database went away")

    with pytest.raises(OSError):
        _erase(root, tmp_path, erasure_id="er-0000000000000001", before_links=_database_down)

    left = sorted(p.name for p in (root / "acme" / "prospects").glob("*.csv") if _addresses_in(p))
    assert left == ["a-link.csv", "b-link.csv", "c-second.csv"], "only the unlinked address went"
    _erase(root, tmp_path, erasure_id="er-0000000000000001")
    assert _addresses(root) == {BYSTANDER}


class _Unreachable:
    def list_keys(self, prefix: str):
        raise OSError("storage unreachable")

    def read(self, key: str) -> bytes:
        raise AssertionError("never read")

    def delete(self, key: str) -> None:
        raise AssertionError("never deleted")


def test_er_r2_unreachable_storage_stops_the_run_before_the_first_write(tmp_path):
    root = tmp_path / "content"
    _tree(root)
    before = _addresses(root)

    with pytest.raises(OSError):
        _erase(root, tmp_path, storage=_Unreachable())

    assert _addresses(root) == before
    assert not (root / "acme" / "suppression.csv").exists(), "no kept row was written either"


def test_er_r3_a_torn_journal_line_is_cut_and_the_resumed_run_records_after_it(tmp_path):
    journal = tmp_path / "er-0000000000000001.deleted.jsonl"
    whole = {"company": "acme", "kind": "document", "path_hash": "a" * 64}
    journal.write_text(json.dumps(whole) + '\n{"company": "acme", "ki', encoding="utf-8")
    receipt = Receipt(
        "er-0000000000000001", "local", False, hash_scope=keyed_hash.SINGLE_TENANT_SCOPE
    )

    receipt.resume(journal)
    receipt.note_document("acme/accounts/northwind/brief.docx")

    lines = journal.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["kind"] for line in lines] == ["document", "document"]
    assert len(receipt.deleted_documents) == 2


def test_er_r3_a_journal_line_that_is_corrupt_in_the_middle_still_stops_the_run(tmp_path):
    journal = tmp_path / "er-0000000000000001.deleted.jsonl"
    whole = {"company": "acme", "kind": "document", "path_hash": "a" * 64}
    journal.write_text("not json\n" + json.dumps(whole) + "\n", encoding="utf-8")

    with pytest.raises(ValueError):
        Receipt("er-0000000000000001", "local", False).resume(journal)
