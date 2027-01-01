"""PRD-075 A1 Cut 0a, independent-audit findings D1-D4 and D6-D8.

Each case here is an input the first test set did not contain; every one of them lost or misused an
opt-out. Fixture people are fictional.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from gtm_core import suppression
from gtm_core.prospect_paths import suppression_ledger
from gtm_core.suppression import (
    LedgerFormatError,
    Suppression,
    fold,
    load_index,
    main,
    merge,
    record,
)

HEADER = "email,name,company_domain,reason,date,note\n"


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def reasons(path: Path) -> dict[str, str]:
    return {r["email"]: r["reason"] for r in rows(path) if r["email"]}


def ledger(tmp_path: Path, text: str | bytes = HEADER, name: str = "l.csv") -> Path:
    path = tmp_path / name
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


@pytest.fixture
def tree(tmp_path: Path):
    root = tmp_path / "content"
    base = root / "acme" / "prospects"
    return {
        "root": root,
        "canonical": suppression_ledger("acme", root),
        "pool": base / ".pool" / "suppression.csv",
        "legacy": base / "suppression.csv",
    }


# --- D2: the same person twice in one batch ----------------------------------------------------


def test_a_weaker_then_stronger_entry_for_one_person_in_a_batch_keeps_the_opt_out(tmp_path):
    path = ledger(tmp_path)
    result = record(
        path,
        [
            Suppression("pat@example.test", "eval-disqualified", note="first"),
            Suppression("pat@example.test", "dnc-optout", note="second"),
        ],
    )
    assert reasons(path) == {"pat@example.test": "dnc-optout"}
    assert result.added == 1 and result.upgraded == 0


def test_the_stronger_batch_entry_keeps_the_person_key_the_weaker_one_carried(tmp_path):
    path = ledger(tmp_path)
    record(
        path,
        [
            Suppression(
                "pat@example.test",
                "eval-disqualified",
                name="Pat Example",
                company_domain="acme.example.test",
            ),
            Suppression("pat@example.test", "dnc-optout"),
        ],
    )
    (row,) = rows(path)
    assert (row["reason"], row["name"], row["company_domain"]) == (
        "dnc-optout",
        "Pat Example",
        "acme.example.test",
    )


def test_merging_a_source_that_lists_one_person_twice_into_a_missing_destination(tmp_path):
    src = ledger(
        tmp_path,
        HEADER
        + "pat@example.test,,,eval-disqualified,2026-01-01,\n"
        + "pat@example.test,,,dnc-optout,2026-01-02,\n",
        "src.csv",
    )
    dest = tmp_path / "new" / "box.csv"
    merge(src, dest)
    assert reasons(dest) == {"pat@example.test": "dnc-optout"}


def test_merging_that_source_into_an_existing_ledger_does_not_report_a_phantom_upgrade(tmp_path):
    src = ledger(
        tmp_path,
        HEADER
        + "pat@example.test,,,eval-disqualified,2026-01-01,\n"
        + "pat@example.test,,,dnc-optout,2026-01-02,\n",
        "src.csv",
    )
    dest = ledger(tmp_path, HEADER + "box@example.test,,,dnc-optout,2026-01-01,\n", "box.csv")
    merge(src, dest)
    assert reasons(dest) == {"box@example.test": "dnc-optout", "pat@example.test": "dnc-optout"}


# --- D3: a ledger whose last line has no newline -----------------------------------------------


def test_record_into_a_ledger_without_a_trailing_newline_keeps_both_rows(tmp_path):
    path = ledger(tmp_path, HEADER + "first@example.test,,,eval-disqualified,2026-01-01,seeded")
    record(path, [Suppression("second@example.test", "dnc-optout")])
    assert reasons(path) == {
        "first@example.test": "eval-disqualified",
        "second@example.test": "dnc-optout",
    }


def test_merge_into_a_ledger_without_a_trailing_newline_keeps_both_rows(tmp_path):
    dest = ledger(tmp_path, HEADER + "box@example.test,,,dnc-optout,2026-01-01,seeded", "box.csv")
    src = ledger(tmp_path, HEADER + "laptop@example.test,,,competitor,2026-01-01,\n", "src.csv")
    merge(src, dest)
    assert reasons(dest) == {"box@example.test": "dnc-optout", "laptop@example.test": "competitor"}


# --- D1/D7: a file this reader cannot read is never treated as an empty one --------------------


@pytest.mark.parametrize(
    "text",
    [
        b"\xef\xbb\xbfemail,name,company_domain,reason,date,note\na@example.test,,,dnc-optout,2026-01-01,\n",
        b"Email,Name,Company_Domain,Reason,Date,Note\na@example.test,,,dnc-optout,2026-01-01,\n",
        b"a@example.test,,,dnc-optout,2026-01-01,\n",
        b"email;name;company_domain;reason;date;note\na@example.test;;;dnc-optout;2026-01-01;\n",
    ],
    ids=["bom", "capitalised", "headerless", "semicolons"],
)
class TestUnusualOldFiles:
    def test_fold_never_deletes_an_old_file_it_could_not_fully_read(self, tree, text):
        tree["pool"].parent.mkdir(parents=True, exist_ok=True)
        tree["pool"].write_bytes(text)
        readable = text.startswith((b"\xef\xbb\xbf", b"Email"))
        if readable:
            fold("acme", tree["root"])
            assert "a@example.test" in reasons(tree["canonical"])
        else:
            with pytest.raises(LedgerFormatError):
                fold("acme", tree["root"])
            aside = tree["pool"].with_name(tree["pool"].name + suppression.FOLDING_SUFFIX)
            assert aside.read_bytes() == text, "the only copy of an opt-out was changed or lost"
            assert not tree["canonical"].exists()

    def test_merge_from_it_is_loud_or_complete_never_silently_empty(self, tmp_path, text):
        src = ledger(tmp_path, text, "src.csv")
        dest = ledger(tmp_path, HEADER + "box@example.test,,,dnc-optout,2026-01-01,\n", "box.csv")
        try:
            merge(src, dest)
        except LedgerFormatError:
            assert reasons(dest) == {"box@example.test": "dnc-optout"}
        else:
            assert reasons(dest).get("a@example.test") == "dnc-optout"


def test_record_refuses_a_destination_it_cannot_read_instead_of_writing_a_blank_row(tmp_path):
    path = ledger(tmp_path, b"email;reason\nheld@example.test;dnc-optout\n")
    before = path.read_bytes()
    with pytest.raises(LedgerFormatError):
        record(path, [Suppression("new@example.test", "dnc-optout")])
    assert path.read_bytes() == before


def test_record_into_a_bom_ledger_adds_the_row_once(tmp_path):
    path = ledger(
        tmp_path,
        b"\xef\xbb\xbf" + (HEADER + "held@example.test,,,eval-disqualified,2026-01-01,\n").encode(),
    )
    first = record(path, [Suppression("new@example.test", "dnc-optout")])
    again = record(path, [Suppression("new@example.test", "dnc-optout")])
    assert (first.added, again.added) == (1, 0)
    assert reasons(path) == {
        "held@example.test": "eval-disqualified",
        "new@example.test": "dnc-optout",
    }


def test_record_into_a_capitalised_header_ledger_writes_real_values(tmp_path):
    path = ledger(tmp_path, b"Email,Name,Company_Domain,Reason,Date,Note\n")
    record(path, [Suppression("new@example.test", "dnc-optout", date="2026-02-02")])
    assert reasons(path) == {"new@example.test": "dnc-optout"}


def test_fold_proof_counts_rows_it_read_against_rows_in_the_file(tree):
    """A data row with no key at all cannot be held anywhere; the file stays until a human looks."""
    tree["pool"].parent.mkdir(parents=True, exist_ok=True)
    tree["pool"].write_text(
        HEADER + "a@example.test,,,dnc-optout,2026-01-01,\n" + ",,,dnc-optout,2026-01-01,mystery\n"
    )
    with pytest.raises(LedgerFormatError):
        fold("acme", tree["root"])
    aside = tree["pool"].with_name(tree["pool"].name + suppression.FOLDING_SUFFIX)
    assert aside.is_file() and "mystery" in aside.read_text()


def test_fold_keeps_a_snapshot_of_what_it_removes(tree):
    tree["pool"].parent.mkdir(parents=True, exist_ok=True)
    tree["pool"].write_text(HEADER + "a@example.test,,,dnc-optout,2026-01-01,\n")
    fold("acme", tree["root"])
    snaps = list((tree["canonical"].parent / ".snapshots").glob("suppression-folded-*"))
    assert snaps and "a@example.test" in snaps[0].read_text()


def test_the_merge_cli_exits_nonzero_on_an_unreadable_source(tmp_path, capsys):
    src = ledger(tmp_path, b"a@example.test,,,dnc-optout,2026-01-01,\n", "src.csv")
    dest = tmp_path / "box.csv"
    assert main(["merge", "--from", str(src), "--into", str(dest)]) == 2
    assert not dest.exists()


# --- D8: a legacy four-column ledger ------------------------------------------------------------


def test_a_legacy_header_ledger_is_widened_when_a_row_needs_the_person_columns(tmp_path):
    path = ledger(tmp_path, "email,reason,date,note\nold@example.test,customer,2026-01-01,keep\n")
    record(
        path,
        [Suppression("", "dnc-optout", name="Lee Test", company_domain="acme.example.test")],
    )
    held = rows(path)
    assert {r["email"] for r in held} == {"old@example.test", ""}
    assert any(r["name"] == "Lee Test" and r["reason"] == "dnc-optout" for r in held)
    assert load_index(path).covers(
        Suppression("", "dnc-optout", name="Lee Test", company_domain="acme.example.test")
    )


def test_fold_completes_into_a_legacy_header_canonical_ledger(tree):
    tree["canonical"].parent.mkdir(parents=True, exist_ok=True)
    tree["canonical"].write_text("email,reason,date,note\nold@example.test,customer,2026-01-01,\n")
    tree["pool"].parent.mkdir(parents=True, exist_ok=True)
    tree["pool"].write_text(
        HEADER + ",Lee Test,acme.example.test,dnc-optout,2026-01-01,person only\n"
    )
    first = fold("acme", tree["root"])
    second = fold("acme", tree["root"])
    assert first.removed == 1 and (second.added, second.removed) == (0, 0)
    assert sum(1 for r in rows(tree["canonical"]) if r["name"] == "Lee Test") == 1


def test_a_legacy_header_is_left_alone_when_no_row_needs_the_new_columns(tmp_path):
    path = ledger(tmp_path, "email,reason,date,note\nold@example.test,customer,2026-01-01,keep\n")
    record(path, [Suppression("new@example.test", "dnc-optout")])
    assert path.read_text().splitlines()[0] == "email,reason,date,note"


# --- D6: a person-level opt-out must not close the company-wide row ------------------------------


def test_a_person_opt_out_keeps_the_company_wide_exclusion_of_the_domain(tmp_path):
    path = ledger(
        tmp_path, HEADER + "x@rival.example.test,,rival.example.test,competitor,2026-01-01,\n"
    )
    record(path, [Suppression("x@rival.example.test", "dnc-optout", date="2026-02-02")])
    index = load_index(path)
    other = {"email": "z@rival.example.test", "company_domain": "rival.example.test"}
    assert index.match(other) is not None, "another contact at the competitor is now sendable"
    assert reasons(path)["x@rival.example.test"] == "dnc-optout"


def test_the_company_wide_row_is_not_duplicated_on_a_second_upgrade(tmp_path):
    path = ledger(
        tmp_path,
        HEADER
        + ",,rival.example.test,competitor,2026-01-01,\n"
        + "x@rival.example.test,,rival.example.test,competitor,2026-01-01,\n",
    )
    record(path, [Suppression("x@rival.example.test", "dnc-optout")])
    domain_rows = [r for r in rows(path) if not r["email"] and r["company_domain"]]
    assert len(domain_rows) == 1


# --- D4: the enrolment guard counts opt-outs, not every excluded row ----------------------------


def test_open_optout_emails_ignores_local_exclusions_in_the_ledger(tree):
    from gtm_core.email_tool_set import open_optout_emails

    tree["canonical"].parent.mkdir(parents=True, exist_ok=True)
    tree["canonical"].write_text(
        HEADER
        + "client@client.example.test,,,customer,2026-01-01,\n"
        + "rival@rival.example.test,,,competitor,2026-01-01,\n"
        + "wrong@acme.example.test,,,role-mismatch,2026-01-01,\n"
        + "gone@example.test,,,dnc-optout,2026-01-01,\n"
    )
    assert open_optout_emails(tree["root"], "acme") == ["gone@example.test"]


# --- PRD-075 A1 remediation, Task 22 (audit 7c): the gate loader reads a company ledger in full or refuses.
# Before: a semicolon header, a headerless file and a row with values but no key all loaded as "nothing
# suppressed", so a gate sent to an address the company had excluded.


@pytest.fixture
def hosted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    from gtm_core.paths import workspace_content_root

    root = workspace_content_root("ws-0001")
    (root / "acme").mkdir(parents=True)
    led = suppression_ledger("acme", root)
    led.parent.mkdir(parents=True)
    return root, led


@pytest.mark.parametrize(
    "text",
    [
        "mail;why\nstop@example.test;dnc-optout\n",  # semicolon header
        "stop@example.test,dnc-optout\n",  # no header
        "email,reason\n,dnc-optout\n",  # a row with values and no key
    ],
    ids=["semicolon-header", "headerless", "row-with-no-key"],
)
@pytest.mark.parametrize("hosted_root", [True, False], ids=["c1", "c2"])
def test_the_gate_loader_refuses_a_company_ledger_it_cannot_read(
    text, hosted_root, hosted, tmp_path
):
    root, led = hosted
    if not hosted_root:  # a C2/C3 content root: no workspace ledger, the company ledger alone
        root = tmp_path / "laptop" / "content"
        led = suppression_ledger("acme", root)
        led.parent.mkdir(parents=True)
    led.write_text(text)
    with pytest.raises(suppression.CompanyLedgerUnreadable):
        suppression.load_suppression_index("acme", root)
    with pytest.raises(LedgerFormatError):  # every gate that refuses on a format error refuses here
        suppression.load_suppression_entries("acme", root)


def test_the_gate_loader_ignores_blank_and_comment_lines(hosted):
    root, led = hosted
    led.write_text(
        HEADER + "\n#note: a hand comment,,,,,\n,,,,,\nstop@example.test,,,dnc-optout,,\n\n"
    )
    idx = suppression.load_suppression_index("acme", root)
    assert idx.match({"email": "stop@example.test"}) is not None


def test_the_gate_loader_reads_a_missing_company_ledger_as_empty(hosted):
    root, led = hosted
    assert not led.exists()
    assert not suppression.load_suppression_index("acme", root)


# --- PRD-075 A1 remediation, Task 28 (audit F9): rows that could never match ---------------------------


def test_record_refuses_an_address_the_reader_would_treat_as_a_comment(tmp_path):
    """The reader skips a row whose address starts with `#`, so writing one would store an opt-out that no
    gate can ever see. It is refused before anything is written."""
    path = tmp_path / "suppression.csv"
    with pytest.raises(ValueError, match="comment"):
        record(path, [Suppression(email="#odd@example.test", reason="dnc-optout")])
    assert not path.exists()
    with pytest.raises(ValueError, match="comment"):  # also when a person key rides along
        record(
            path,
            [
                Suppression(
                    email=" #odd@example.test",
                    name="Pat Example",
                    company_domain="example.test",
                    reason="dnc-optout",
                )
            ],
        )
    assert not path.exists()


@pytest.mark.parametrize("weaker_first", [True, False], ids=["weaker-first", "stronger-first"])
def test_the_index_keeps_the_stronger_reason_for_one_address(weaker_first):
    weak = Suppression(email="a@example.test", reason="eval-disqualified")
    strong = Suppression(email="a@example.test", reason="dnc-optout")
    index = suppression.LedgerIndex([weak, strong] if weaker_first else [strong, weak])
    assert index.match({"email": "a@example.test"}).reason == "dnc-optout"


def test_the_index_keeps_the_stronger_reason_for_one_person():
    person = {"name": "Pat Example", "company_domain": "example.test"}
    weak = Suppression(email="p1@example.test", reason="eval-disqualified", **person)
    strong = Suppression(email="p2@example.test", reason="dnc-optout", **person)
    index = suppression.LedgerIndex([weak, strong])
    assert index.match(
        {"first": "Pat", "last": "Example", "company_domain": "example.test"}
    ).reason == ("dnc-optout")
    assert index.match({"email": "p1@example.test"}).reason == "dnc-optout"  # via the shared entry


@pytest.mark.parametrize(
    "spelling",
    [
        "Jane <jane@example.test>",
        "jane@example.test.",
        '"Jane Doe" <Jane@Example.test.>',
        " JANE@example.test ",
    ],
)
def test_a_display_name_or_a_trailing_dot_still_matches_the_address(spelling):
    index = suppression.LedgerIndex([Suppression(email="jane@example.test", reason="dnc-optout")])
    assert index.match({"email": spelling}) is not None


def test_a_plus_address_is_a_different_mailbox_by_contract():
    """`jane+x@` is deliberately not folded to `jane@`: that is a decision about mailboxes, not a bug, so a
    row for one does not suppress the other. Pinned so changing it is a reviewed decision."""
    index = suppression.LedgerIndex([Suppression(email="jane@example.test", reason="dnc-optout")])
    assert index.match({"email": "jane+x@example.test"}) is None
    index = suppression.LedgerIndex([Suppression(email="jane+x@example.test", reason="dnc-optout")])
    assert index.match({"email": "jane@example.test"}) is None
