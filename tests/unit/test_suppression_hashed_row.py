"""The file read path matches the hashed kept row of an erased person (PRD-081 GE-R13, 081-OD-6 b).

Owner decision 2026-11-15: the one suppression row kept for an erased person holds a keyed hash of
the address and of name plus domain, the reason ``gdpr-erased`` and a date, nothing readable. No
state may land in which a suppression read path misses that row, so ``LedgerIndex.match`` (every
gate's reader, through ``load_suppression_index`` and ``match_scoped``) compares hashes, and a check
that holds a hashed row it cannot compare (no key) answers "suppressed".
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from gtm_core import keyed_hash, suppression
from gtm_core.prospect_paths import suppression_ledger as ledger
from gtm_core.suppression import ERASED_REASON, Suppression

KEY = "k" * 48
EMAIL = "Dana.Renner@forgeworks.example"
NAME = "Dana Renner"
DOMAIN = "forgeworks.example"
WS = "3f0c1d9e-6a55-4c1e-9f3a-2b7d8e9f0a11"


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, KEY)
    monkeypatch.delenv(keyed_hash.RUN_SCOPE_ENV, raising=False)
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)


def _write_ledger(path: Path, rows: list[dict], columns=suppression.COLUMNS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _kept_row(scope: str) -> Suppression:
    return suppression.erased_row(EMAIL, NAME, DOMAIN, scope=scope, date="2026-11-15")


def _single_tenant(tmp_path: Path) -> Path:
    root = tmp_path / "content"
    entry = _kept_row(keyed_hash.SINGLE_TENANT_SCOPE)
    assert suppression.erase_from_ledger(
        ledger("acme", root),
        emails=[EMAIL],
        name=NAME,
        domain=DOMAIN,
        kept=[entry],
        columns=suppression.COLUMNS,
    ) == (0, 1)
    return root


def test_the_kept_row_holds_no_readable_value(tmp_path):
    root = _single_tenant(tmp_path)
    text = (ledger("acme", root)).read_text(encoding="utf-8").lower()
    for readable in (EMAIL.lower(), NAME.lower(), DOMAIN, "renner"):
        assert readable not in text
    assert ERASED_REASON in text
    assert "2026-11-15" in text


@pytest.mark.parametrize(
    "row",
    [
        {"email": EMAIL},
        {"email": EMAIL.upper()},
        {"email": f"Dana <{EMAIL.lower()}>"},
        {"name": "dana  renner", "company_domain": DOMAIN.upper()},
        {"first": "Dana", "last": "Renner", "company_domain": DOMAIN},
    ],
)
def test_every_gate_reader_matches_the_erased_person(tmp_path, row):
    root = _single_tenant(tmp_path)
    hit = suppression.load_suppression_index("acme", root).match(row)
    assert hit is not None and hit.reason == ERASED_REASON


def test_someone_else_is_not_matched(tmp_path):
    root = _single_tenant(tmp_path)
    index = suppression.load_suppression_index("acme", root)
    assert index.match({"email": "sam.renner@halyards.example"}) is None
    assert index.match({"name": "Robin Nakamura", "company_domain": DOMAIN}) is None


def test_a_check_with_no_key_and_a_hashed_row_fails_closed(tmp_path, monkeypatch):
    root = _single_tenant(tmp_path)
    monkeypatch.delenv(keyed_hash.MASTER_ENV)
    hit = suppression.load_suppression_index("acme", root).match(
        {"email": "sam.renner@halyards.example"}
    )
    assert hit is not None and hit.reason == suppression.HASH_UNAVAILABLE_REASON


def test_a_check_with_no_key_and_no_hashed_row_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv(keyed_hash.MASTER_ENV)
    root = tmp_path / "content"
    _write_ledger(
        ledger("acme", root),
        [{"email": "sam.renner@halyards.example", "reason": "dnc-optout"}],
    )
    index = suppression.load_suppression_index("acme", root)
    assert index.match({"email": "robin@halyards.example"}) is None
    assert index.match({"email": "sam.renner@halyards.example"}).reason == "dnc-optout"


def test_hosted_workspace_ledger_row_covers_every_company(tmp_path):
    root = tmp_path / "workspaces" / WS / "content"
    (root / "acme").mkdir(parents=True)
    (root / "beta").mkdir(parents=True)
    ws_ledger = suppression.workspace_ledger_of(root)
    assert ws_ledger is not None
    suppression.erase_from_ledger(
        ws_ledger,
        emails=[EMAIL],
        name=NAME,
        domain=DOMAIN,
        kept=[_kept_row(WS)],
        columns=suppression.WORKSPACE_COLUMNS,
    )
    for company in ("acme", "beta"):
        hit = suppression.load_suppression_index(company, root).match({"email": EMAIL})
        assert hit is not None and hit.reason == ERASED_REASON, company
    scoped = suppression.match_scoped({"email": EMAIL}, root, "acme")
    assert scoped is not None and scoped[0] == "workspace"


def test_a_hosted_run_matches_with_its_own_workspace_key_only(tmp_path, monkeypatch):
    root = tmp_path / "workspaces" / WS / "content"
    (root / "acme").mkdir(parents=True)
    suppression.erase_from_ledger(
        suppression.workspace_ledger_of(root),
        emails=[EMAIL],
        name=NAME,
        domain=DOMAIN,
        kept=[_kept_row(WS)],
        columns=suppression.WORKSPACE_COLUMNS,
    )
    other = "9b2e4c71-0d3f-4a8e-b5c6-1e2f3a4b5c6d"
    run_key, other_key = keyed_hash.run_scope_key(WS), keyed_hash.run_scope_key(other)
    monkeypatch.delenv(keyed_hash.MASTER_ENV)
    monkeypatch.setenv("GTM_WORKSPACE_ID", WS)
    monkeypatch.setenv(keyed_hash.RUN_SCOPE_ENV, run_key)
    index = suppression.load_suppression_index("acme", root)
    assert index.match({"email": EMAIL}).reason == ERASED_REASON
    assert index.match({"email": "sam.renner@halyards.example"}) is None
    # a run of another workspace holds no key for this one: every row is held, never let through
    monkeypatch.setenv("GTM_WORKSPACE_ID", other)
    monkeypatch.setenv(keyed_hash.RUN_SCOPE_ENV, other_key)
    assert (
        suppression.load_suppression_index("acme", root)
        .match({"email": "sam.renner@halyards.example"})
        .reason
        == suppression.HASH_UNAVAILABLE_REASON
    )


def test_erase_removes_readable_rows_and_keeps_others(tmp_path):
    path = ledger("acme", tmp_path / "content")
    _write_ledger(
        path,
        [
            {"email": EMAIL.lower(), "reason": "contacted-no-reply", "note": "seq 4"},
            {"name": NAME, "company_domain": DOMAIN, "reason": "eval-wrong-person"},
            {"email": "sam.renner@halyards.example", "reason": "dnc-optout"},
        ],
    )
    removed, added = suppression.erase_from_ledger(
        path,
        emails=[EMAIL],
        name=NAME,
        domain=DOMAIN,
        kept=[_kept_row(keyed_hash.SINGLE_TENANT_SCOPE)],
        columns=suppression.COLUMNS,
    )
    assert (removed, added) == (2, 1)
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [r["reason"] for r in rows] == ["dnc-optout", ERASED_REASON]
    # idempotent: a re-run removes nothing and adds no second kept row
    assert suppression.erase_from_ledger(
        path,
        emails=[EMAIL],
        name=NAME,
        domain=DOMAIN,
        kept=[_kept_row(keyed_hash.SINGLE_TENANT_SCOPE)],
        columns=suppression.COLUMNS,
    ) == (0, 0)


def test_a_later_write_keeps_the_hashed_row_and_a_new_optout_is_still_recorded(tmp_path):
    root = _single_tenant(tmp_path)
    path = ledger("acme", root)
    # a fresh opt-out from the same address after the erasure: new data, recorded readable so the
    # provider mirror can carry it (T4f's last leg)
    result = suppression.record(path, [Suppression(email=EMAIL, reason="dnc-optout")])
    assert result.added == 1
    reasons = sorted(e.reason for e in suppression._read_entries(path))
    assert reasons == ["dnc-optout", ERASED_REASON]
    assert (
        suppression.load_suppression_index("acme", root)
        .match({"name": NAME, "company_domain": DOMAIN})
        .reason
        == ERASED_REASON
    )


def test_the_kept_row_survives_a_merge(tmp_path):
    root = _single_tenant(tmp_path)
    dest = ledger("beta", tmp_path / "content")
    suppression.merge(ledger("acme", root), dest)
    hit = suppression.load_suppression_index("beta", tmp_path / "content").match({"email": EMAIL})
    assert hit is not None and hit.reason == ERASED_REASON
    # and twice is still one row
    suppression.merge(ledger("acme", root), dest)
    assert len(suppression._read_entries(dest)) == 1


def test_the_apply_and_verify_commands_see_a_hosted_erased_person(tmp_path, capsys):
    """D8 re-review, finding 1: the email-sequence skill runs ``apply``/``verify`` with the company's
    ledger; on a hosted tree the kept rows live in the workspace ledger, so the commands must read
    through the one gate loader or an erased person reads as sendable."""
    root = tmp_path / "workspaces" / WS / "content"
    (root / "acme").mkdir(parents=True)
    suppression.erase_from_ledger(
        suppression.workspace_ledger_of(root),
        emails=[EMAIL],
        name=NAME,
        domain=DOMAIN,
        kept=[_kept_row(WS)],
        columns=suppression.WORKSPACE_COLUMNS,
    )
    company = ledger("acme", root)
    _write_ledger(company, [{"email": "sam.renner@halyards.example", "reason": "dnc-optout"}])
    pool = tmp_path / "pool.csv"
    with pool.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["email", "suppression"])
        writer.writeheader()
        writer.writerow({"email": EMAIL, "suppression": ""})
    args = ["--ledger", str(company), "--target", str(pool)]
    assert suppression.main(["verify", *args]) == 1, "the erased person must not read as sendable"
    assert suppression.main(["apply", *args]) == 0
    with pool.open(encoding="utf-8") as fh:
        assert [r["suppression"] for r in csv.DictReader(fh)] == [ERASED_REASON]
    assert suppression.main(["verify", *args]) == 0
    # a file that is not a company's own ledger on a hosted tree would miss the workspace ledger
    stray = root / "acme" / "stray.csv"
    _write_ledger(stray, [{"email": "sam.renner@halyards.example", "reason": "dnc-optout"}])
    assert suppression.main(["verify", "--ledger", str(stray), "--target", str(pool)]) == 1
    assert "workspace ledger" in capsys.readouterr().err


def test_every_kept_row_names_the_key_it_was_made_under(tmp_path):
    root = _single_tenant(tmp_path)
    with ledger("acme", root).open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["key_id"] for r in rows] == [keyed_hash.key_id(keyed_hash.SINGLE_TENANT_SCOPE)]


def test_a_changed_key_fails_closed_and_says_so_without_the_value(tmp_path, monkeypatch, caplog):
    """Finding 3 of the D8 review: a rotated key must never read as 'not suppressed'."""
    root = _single_tenant(tmp_path)
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "z" * 48)
    with caplog.at_level("ERROR"):
        hit = suppression.load_suppression_index("acme", root).match({"email": EMAIL})
        other = suppression.load_suppression_index("acme", root).match(
            {"email": "sam.renner@halyards.example"}
        )
    assert hit.reason == other.reason == suppression.HASH_UNAVAILABLE_REASON
    logged = " ".join(r.getMessage() for r in caplog.records if r.levelname == "ERROR")
    assert keyed_hash.MASTER_ENV in logged and "z" * 48 not in logged


# ── C2 (verify fix 2026-11-16): an erasure by address alone keeps the name-plus-domain protection ──
OPTED_OUT = "alex.halvorsen@quarry.example"
OTHER_ADDRESS = "alex@quarry.example"
RESOURCED = {
    "email": OTHER_ADDRESS,
    "first": "Alex",
    "last": "Halvorsen",
    "company_domain": "quarry.example",
}


@pytest.mark.parametrize("hosted", [False, True], ids=["operator-tree", "hosted-tree"])
def test_c2_an_email_only_erasure_keeps_the_person_key_of_every_removed_row(
    tmp_path, monkeypatch, hosted
):
    """A ``dnc-optout`` row held by name and domain covers the person at ANY address. Erasing them by
    the address alone removed that readable row and kept only the address's digest, so a re-sourced
    address passed every gate. The kept rows now carry a person digest for every name and domain on
    a row the erasure removes, one per distinct pair."""
    from gtm_core.erasure import Subject, erase_files

    if hosted:
        monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
        root = tmp_path / "workspaces" / WS / "content"
        held = root / "_workspace" / "suppression.csv"
        columns, workspace = suppression.WORKSPACE_COLUMNS, WS
        (root / "acme").mkdir(parents=True)
    else:
        root = tmp_path / "content"
        held = ledger("acme", root)
        columns, workspace = suppression.COLUMNS, "local"
    rows = [
        {
            "email": OPTED_OUT,
            "name": "Alex Halvorsen",
            "company_domain": "quarry.example",
            "reason": "dnc-optout",
            "date": "2026-01-01",
        },
        {
            "email": OPTED_OUT,
            "name": "A. Halvorsen-Moe",
            "company_domain": "quarry.example",
            "reason": "eval-wrong-person",
            "date": "2026-02-01",
        },
    ]
    _write_ledger(held, rows, columns)
    index = suppression.load_suppression_index("acme", root)
    assert index.match(RESOURCED).reason == "dnc-optout"

    log = tmp_path / "erasure" / workspace / "erasure-log.jsonl"
    erase_files(
        root,
        Subject(email=OPTED_OUT),
        workspace_id=workspace,
        erasure_log=log,
        erasure_id="er-00000000000000c2",
    )

    index = suppression.load_suppression_index("acme", root)
    for asked in (
        RESOURCED,
        {"email": "", "name": "Alex Halvorsen", "company_domain": "quarry.example"},
        {
            "email": "ahm@quarry.example",
            "name": "A. Halvorsen-Moe",
            "company_domain": "quarry.example",
        },
        {"email": OPTED_OUT},
    ):
        hit = index.match(asked)
        assert hit is not None and hit.reason == ERASED_REASON, asked
    text = held.read_text(encoding="utf-8").lower()
    for readable in (OPTED_OUT, "halvorsen", "quarry.example"):
        assert readable not in text
    # one person digest per distinct pair, and a re-run writes no second row
    entries = suppression._read_entries(held)
    assert len({e.person_hash for e in entries} - {""}) == 2
    erase_files(
        root,
        Subject(email=OPTED_OUT),
        workspace_id=workspace,
        erasure_log=log,
        erasure_id="er-00000000000000c2",
    )
    assert len(suppression._read_entries(held)) == len(entries)


def test_c2_a_colleague_on_a_row_that_only_mentions_the_person_is_not_blocked(tmp_path):
    """Review of 9a7987ad, finding 4: a colleague's row that holds the erased person's address only
    in another field (``manager_email``) is not the person's row. Neither its name and domain nor its
    own address become the person's: the colleague stays sendable at any address."""
    from gtm_core.erasure import Subject, erase_files

    root = tmp_path / "content"
    pool = root / "acme" / "prospects" / "pool.csv"
    pool.parent.mkdir(parents=True)
    pool.write_text(
        "email,first,last,company_domain,manager_email\n"
        f"quinn.okafor@quarry.example,Quinn,Okafor,quarry.example,{OPTED_OUT}\n"
        f"{OPTED_OUT},Alex,Halvorsen,quarry.example,\n",
        encoding="utf-8",
    )
    log = tmp_path / "erasure" / "local" / "erasure-log.jsonl"
    receipt = erase_files(
        root,
        Subject(email=OPTED_OUT),
        workspace_id="local",
        erasure_log=log,
        erasure_id="er-00000000000000c4",
    )
    index = suppression.load_suppression_index("acme", root)
    for asked in (
        {"email": "quinn.okafor@quarry.example"},
        {
            "email": "q.okafor@quarry.example",
            "first": "Quinn",
            "last": "Okafor",
            "company_domain": "quarry.example",
        },
    ):
        assert index.match(asked) is None, asked
    # the person themself is held at another address, by their own row's name and domain
    assert index.match(RESOURCED).reason == ERASED_REASON
    # one row: their address, carrying their own name with domain; nothing of the colleague's
    assert receipt.kept_record["rows"] == 1


REPLIED_FROM = "a.renner@quarry.example"


@pytest.mark.parametrize("hosted", [False, True], ids=["operator-tree", "hosted-tree"])
def test_c2_a_request_by_the_replied_from_address_finds_the_work_address(
    tmp_path, monkeypatch, hosted
):
    """Re-review of ca257a85, item 4: the person's own addresses are found through every field the
    ledger rewrite treats as a row's own address (``replied_from``, ``recipient_key`` too), not only
    ``email``-like ones. Given only the address they replied from, the erasure finds the work address
    on their reply row, erases its rows and keeps a row for it, so every gate holds it afterwards."""
    from gtm_core.erasure import Subject, erase_files

    if hosted:
        monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
        root, workspace = tmp_path / "workspaces" / WS / "content", WS
    else:
        root, workspace = tmp_path / "content", "local"
    replies = root / "acme" / "prospects" / "replies.jsonl"
    replies.parent.mkdir(parents=True)
    replies.write_text(
        json.dumps({"email": OPTED_OUT, "replied_from": REPLIED_FROM, "snippet": "please stop"})
        + "\n",
        encoding="utf-8",
    )
    pool = root / "acme" / "prospects" / "pool.csv"
    pool.write_text(f"email,first,last\n{OPTED_OUT},Alex,Halvorsen\n", encoding="utf-8")
    log = tmp_path / "erasure" / workspace / "erasure-log.jsonl"
    receipt = erase_files(
        root,
        Subject(email=REPLIED_FROM),
        workspace_id=workspace,
        erasure_log=log,
        erasure_id="er-00000000000000c5",
    )
    assert receipt.kept_record["rows"] == 2, "the replied-from address and the work address"
    index = suppression.load_suppression_index("acme", root)
    for address in (OPTED_OUT, REPLIED_FROM):
        hit = index.match({"email": address})
        assert hit is not None and hit.reason == ERASED_REASON, address
    assert OPTED_OUT not in pool.read_text(encoding="utf-8")
    assert replies.read_text(encoding="utf-8") == ""
