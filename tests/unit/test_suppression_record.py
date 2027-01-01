"""PRD-075 A1-R13.8: ``record()`` is the one writer of a suppression ledger.

Opt-out precedence, a lock, and failures that raise. Fixture people are fictional.
"""

from __future__ import annotations

import csv
import threading
from pathlib import Path

import pytest

from gtm_core import suppression
from gtm_core.suppression import Suppression, record

PERSON = {
    "email": "person@example.test",
    "name": "Pat Example",
    "company_domain": "acme.example.test",
}


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_an_opt_out_replaces_a_weaker_reason_instead_of_being_dropped(tmp_path):
    """QA-1: the dedupe used to skip any covered person, so the opt-out was lost behind the weaker row."""
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="eval-disqualified", note="wrong buyer", **PERSON)])
    result = record(
        ledger, [Suppression(reason="dnc-optout", note="mirrored by dnc_add", **PERSON)]
    )

    assert (result.added, result.upgraded) == (0, 1)
    held = rows(ledger)
    assert len(held) == 1 and held[0]["reason"] == "dnc-optout"
    assert "wrong buyer" in held[0]["note"], "the earlier note is kept"
    assert suppression.load(ledger)["person@example.test"].reason == "dnc-optout"


def test_a_weaker_reason_never_replaces_an_opt_out(tmp_path):
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    result = record(ledger, [Suppression(reason="eval-disqualified", **PERSON)])

    assert (result.added, result.upgraded, result.skipped) == (0, 0, 1)
    assert [r["reason"] for r in rows(ledger)] == ["dnc-optout"]


def test_the_same_person_at_a_second_address_is_recognised_by_the_person_key(tmp_path):
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="eval-disqualified", **PERSON)])
    other = dict(PERSON, email="pat@acme.example.test")
    record(ledger, [Suppression(reason="dnc-optout", **other)])
    # Both addresses are held as opt-outs: the matched row is upgraded, and the address that opted
    # out is written too so an address-keyed check finds it (second audit, N4).
    assert {r["email"]: r["reason"] for r in rows(ledger)} == {
        PERSON["email"]: "dnc-optout",
        "pat@acme.example.test": "dnc-optout",
    }


def test_new_people_are_appended_with_one_header(tmp_path):
    ledger = tmp_path / ".pool" / "suppression.csv"
    result = record(ledger, [Suppression(email="a@example.test", reason="dnc-optout")])
    result2 = record(ledger, [Suppression(email="b@example.test", reason="dnc-optout")])
    assert (result.added, result2.added) == (1, 1)
    assert ledger.read_text(encoding="utf-8").count("email,") == 1
    assert [r["email"] for r in rows(ledger)] == ["a@example.test", "b@example.test"]


def test_a_legacy_four_column_ledger_keeps_its_columns(tmp_path):
    ledger = tmp_path / "suppression.csv"
    ledger.write_text("email,reason,date,note\nold@example.test,eval-disqualified,2026-01-01,x\n")
    record(ledger, [Suppression(email="old@example.test", reason="dnc-optout")])
    record(
        ledger,
        [
            Suppression(
                email="new@example.test", reason="dnc-optout", name="N", company_domain="d.test"
            )
        ],
    )
    assert list(rows(ledger)[0]) == ["email", "reason", "date", "note"]
    assert {r["email"]: r["reason"] for r in rows(ledger)} == {
        "old@example.test": "dnc-optout",
        "new@example.test": "dnc-optout",
    }


def test_concurrent_writers_all_land_under_one_header(tmp_path):
    """EA-5/QA-4: no lock meant two first writers each wrote a header, or one append was lost."""
    ledger = tmp_path / "suppression.csv"
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(8):
                record(ledger, [Suppression(email=f"w{n}-{i}@example.test", reason="dnc-optout")])
        except BaseException as exc:  # noqa: BLE001 — surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert not errors
    assert len(rows(ledger)) == 48
    assert (
        ledger.read_text(encoding="utf-8").count("email,reason")
        + ledger.read_text(encoding="utf-8").count("email,name")
        == 1
    )


def test_a_failed_write_raises_it_is_never_swallowed(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    with pytest.raises(OSError):
        record(
            blocker / "suppression.csv", [Suppression(email="a@example.test", reason="dnc-optout")]
        )


def test_append_is_record(tmp_path):
    """Existing callers keep ``append``; it must get the same precedence and lock."""
    ledger = tmp_path / "suppression.csv"
    suppression.record(ledger, [Suppression(reason="eval-disqualified", **PERSON)])
    added, _, skipped = suppression.record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    assert [r["reason"] for r in rows(ledger)] == ["dnc-optout"]
    assert added == 0


# ── a held person at a second address (2026-11-05 A1 audit: F3, R53) ─────────────────────────────
# Matching a person by name and domain is what makes a suppression survive a change of address
# format. But a row whose address is not itself held must still be written: every address-only check
# (a check by email, a pool row with no name, the provider reconcile) would otherwise miss it.

SECOND = dict(PERSON, email="pat@acme.example.test")


def test_an_equal_strength_second_address_for_a_held_person_is_written(tmp_path):
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    result = record(ledger, [Suppression(reason="dnc-optout", **SECOND)])

    assert result.added == 1
    assert {r["email"] for r in rows(ledger)} == {PERSON["email"], SECOND["email"]}
    assert suppression.load_index(ledger).match({"email": SECOND["email"]}) is not None


def test_a_held_address_is_still_skipped_not_duplicated(tmp_path):
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    result = record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    assert (result.added, result.skipped) == (0, 1)
    assert len(rows(ledger)) == 1


def test_a_weaker_reason_at_a_second_address_is_not_written_over_an_opt_out(tmp_path):
    """The person is an opt-out; a weaker row at another address would make a lookup by that address
    answer "eval-disqualified" instead. The person key already holds them as the opt-out."""
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    result = record(ledger, [Suppression(reason="eval-disqualified", **SECOND)])
    assert (result.added, result.skipped) == (0, 1)
    assert [r["reason"] for r in rows(ledger)] == ["dnc-optout"]


def test_the_fold_still_deletes_an_old_file_whose_weaker_row_an_opt_out_holds(tmp_path):
    """The fold's proof and record() share one rule, so a row record() rightly skips does not leave the
    old file stuck forever."""
    canonical = tmp_path / "sequences" / ".pool" / "suppression.csv"
    record(canonical, [Suppression(reason="dnc-optout", **PERSON)])
    aside = tmp_path / ".pool" / ("suppression.csv" + suppression.FOLDING_SUFFIX)
    record(aside, [Suppression(reason="eval-disqualified", **SECOND)])
    suppression._fold_one(aside, canonical)  # noqa: SLF001
    assert not aside.exists()


def test_the_fold_keeps_an_old_file_address_the_canonical_holds_only_by_person(tmp_path):
    canonical = tmp_path / "sequences" / ".pool" / "suppression.csv"
    record(canonical, [Suppression(reason="dnc-optout", **PERSON)])
    aside = tmp_path / ".pool" / ("suppression.csv" + suppression.FOLDING_SUFFIX)
    record(aside, [Suppression(reason="dnc-optout", **SECOND)])

    suppression._fold_one(aside, canonical)  # noqa: SLF001 — the fold step under test

    assert not aside.exists()
    assert suppression.load_index(canonical).match({"email": SECOND["email"]}) is not None


def test_the_nightly_merge_carries_a_second_address_across(tmp_path):
    laptop = tmp_path / "laptop.csv"
    box = tmp_path / "box.csv"
    record(box, [Suppression(reason="dnc-optout", **PERSON)])
    record(laptop, [Suppression(reason="dnc-optout", **SECOND)])

    suppression.merge(laptop, box)

    assert suppression.load_index(box).match({"email": SECOND["email"]}) is not None


@pytest.mark.parametrize(
    ("held", "batch", "expected"),
    [
        # nothing held: each entry is a new row
        ([], [("person@example.test", "eval-disqualified")], (1, 0, 0)),
        # held weaker, arrives as an opt-out: upgraded in place
        (
            [("person@example.test", "eval-disqualified")],
            [("person@example.test", "dnc-optout")],
            (0, 1, 0),
        ),
        # the same person at a second address: one entry, though it upgrades a row AND writes one
        (
            [("person@example.test", "eval-disqualified")],
            [("pat@acme.example.test", "dnc-optout")],
            (0, 1, 0),
        ),
        # listed twice in one batch, weaker first: written once, as the opt-out
        (
            [],
            [("person@example.test", "eval-disqualified"), ("person@example.test", "dnc-optout")],
            (1, 1, 0),
        ),
        # already held at this strength
        (
            [("person@example.test", "dnc-optout")],
            [("person@example.test", "eval-disqualified")],
            (0, 0, 1),
        ),
    ],
)
def test_the_item_counts_always_sum_to_the_entries_passed(tmp_path, held, batch, expected):
    """#568: ``items`` says what happened to each entry, so the three counts sum to the entries even
    where the row counts do not (an upgrade that also writes an address; an in-batch upgrade)."""
    ledger = tmp_path / "suppression.csv"
    if held:
        record(ledger, [Suppression(reason=r, **dict(PERSON, email=e)) for e, r in held])
    result = record(ledger, [Suppression(reason=r, **dict(PERSON, email=e)) for e, r in batch])
    assert tuple(result.items) == expected
    assert sum(result.items) == len(batch)


def test_an_opt_out_reaches_the_disk_owner_only_before_record_returns(tmp_path, monkeypatch):
    """LW-T4c (PRD-091 LW-R4 row 2, Phase B): new ledger is 0600 via fchmod before first write, no chmod, fsync per write."""
    import os
    import stat

    ledger = tmp_path / "suppression.csv"
    events: list[str] = []
    real_fchmod = os.fchmod
    real_chmod = os.chmod
    real_write = os.write
    real_fsync = os.fsync
    synced_file_inodes: list[tuple[int, int]] = []

    def spy_fchmod(fd: int, mode: int) -> None:
        if ledger.exists():
            st = os.fstat(fd)
            lst = os.stat(ledger)
            if (st.st_dev, st.st_ino) == (lst.st_dev, lst.st_ino):
                events.append(f"os.fchmod:{oct(mode)}")
        real_fchmod(fd, mode)

    def spy_chmod(path, mode, *args, **kwargs):
        if Path(path) == ledger:
            events.append(f"os.chmod:{oct(mode)}")
        return real_chmod(path, mode, *args, **kwargs)

    def spy_write(fd: int, data: bytes) -> int:
        if ledger.exists():
            st = os.fstat(fd)
            lst = os.stat(ledger)
            if (st.st_dev, st.st_ino) == (lst.st_dev, lst.st_ino):
                events.append(f"os.write:mode={oct(st.st_mode & 0o777)}:size={st.st_size}")
        return real_write(fd, data)

    def spy_fsync(fd: int) -> None:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            synced_file_inodes.append((st.st_dev, st.st_ino))
            events.append("os.fsync:file")
        real_fsync(fd)

    monkeypatch.setattr(os, "fchmod", spy_fchmod)
    monkeypatch.setattr(os, "chmod", spy_chmod)
    monkeypatch.setattr(os, "write", spy_write)
    monkeypatch.setattr(os, "fsync", spy_fsync)

    record(ledger, [Suppression(email="pat@fixture.example", reason="dnc-optout")])
    assert "os.fchmod:0o600" in events
    assert "os.write:mode=0o600:size=0" in events
    assert events.index("os.fchmod:0o600") < events.index("os.write:mode=0o600:size=0")
    assert events.index("os.write:mode=0o600:size=0") < events.index("os.fsync:file")
    assert not any(e.startswith("os.chmod") for e in events)
    st = os.stat(ledger)
    assert (st.st_dev, st.st_ino) in synced_file_inodes

    synced_file_inodes.clear()
    events.clear()
    record(ledger, [Suppression(email="lee@fixture.example", reason="dnc-optout")])
    assert (st.st_dev, st.st_ino) in synced_file_inodes
    assert not any(e.startswith("os.chmod") for e in events)


def test_the_bytes_the_glue_and_the_header_are_unchanged(tmp_path):
    """LW-T4d (PRD-091): CSV bytes, CRLF line endings, header-once, and fragment glue match."""
    import io

    ledger = tmp_path / "suppression.csv"
    e1 = Suppression(email="Pat@Fixture.Example", reason="dnc-optout", date="2026-08-20")
    e2 = Suppression(email="lee@fixture.example", reason="eval-disqualified", date="2026-08-21")
    record(ledger, [e1])
    record(ledger, [e2])

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=suppression.COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerow(
        {
            "email": "pat@fixture.example",
            "reason": "dnc-optout",
            "date": "2026-08-20",
            "note": "",
            "name": "",
            "company_domain": "",
            "from_company": "",
            "email_hash": "",
            "person_hash": "",
            "key_id": "",
        }
    )
    writer.writerow(
        {
            "email": "lee@fixture.example",
            "reason": "eval-disqualified",
            "date": "2026-08-21",
            "note": "",
            "name": "",
            "company_domain": "",
            "from_company": "",
            "email_hash": "",
            "person_hash": "",
            "key_id": "",
        }
    )
    assert ledger.read_bytes() == buf.getvalue().encode("utf-8")
    assert b"\r\n" in ledger.read_bytes()

    # Fragment without trailing newline gets a newline glued before the new row.
    frag_ledger = tmp_path / "frag.csv"
    header = ",".join(suppression.COLUMNS) + "\r\n"
    frag = b"a@x.example,dnc-o"
    frag_ledger.write_bytes(header.encode("utf-8") + frag)
    record(frag_ledger, [e1])
    data = frag_ledger.read_bytes()
    assert data.startswith(header.encode("utf-8") + frag + b"\n")
    assert any(r["email"] == "pat@fixture.example" for r in rows(frag_ledger))


def test_preexisting_empty_ledger_at_0644_becomes_0600_before_first_write(tmp_path, monkeypatch):
    """Pre-existing 0-byte 0o644 suppression.csv is fchmod'd to 0o600 before first write without os.chmod."""
    import os

    ledger = tmp_path / "suppression.csv"
    ledger.write_bytes(b"")
    os.chmod(ledger, 0o644)
    assert (ledger.stat().st_mode & 0o777) == 0o644

    events: list[str] = []
    real_fchmod = os.fchmod
    real_chmod = os.chmod
    real_write = os.write

    def spy_fchmod(fd: int, mode: int) -> None:
        st = os.fstat(fd)
        lst = os.stat(ledger)
        if (st.st_dev, st.st_ino) == (lst.st_dev, lst.st_ino):
            events.append(f"os.fchmod:{oct(mode)}")
        real_fchmod(fd, mode)

    def spy_chmod(path, mode, *args, **kwargs):
        if Path(path) == ledger:
            events.append(f"os.chmod:{oct(mode)}")
        return real_chmod(path, mode, *args, **kwargs)

    def spy_write(fd: int, data: bytes) -> int:
        st = os.fstat(fd)
        lst = os.stat(ledger)
        if (st.st_dev, st.st_ino) == (lst.st_dev, lst.st_ino):
            events.append(f"os.write:mode={oct(st.st_mode & 0o777)}:size={st.st_size}")
        return real_write(fd, data)

    monkeypatch.setattr(os, "fchmod", spy_fchmod)
    monkeypatch.setattr(os, "chmod", spy_chmod)
    monkeypatch.setattr(os, "write", spy_write)

    record(ledger, [Suppression(email="pat@fixture.example", reason="dnc-optout")])
    assert "os.fchmod:0o600" in events
    assert "os.write:mode=0o600:size=0" in events
    assert events.index("os.fchmod:0o600") < events.index("os.write:mode=0o600:size=0")
    assert not any(e.startswith("os.chmod") for e in events)
    assert (ledger.stat().st_mode & 0o777) == 0o600
