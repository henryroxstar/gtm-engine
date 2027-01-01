"""T18 (PRD-081 GE-R16): the erasure receipt names what the platform cannot delete.

With two sequencers connected, the receipt lists both with the step the tenant must take at each, the
deleted deliverable files, the rows left readable until an opt-out is mirrored, the backups line and
the kept suppression record — the owner's hashed row (081-OD-6 b): a keyed hash with its key id, the
reason ``gdpr-erased`` and the date. The erasure makes no Do Not Contact add (081-OD-1): the receipt
tells the tenant what to remove at each sequencer instead.

The receipt holds no readable copy of the person, nor of anyone else, by construction rather than by
masking (D13 review, 2026-11-16): a deleted file is its company folder and a keyed hash of its path,
never its name, and an erasure id is one the job made, never one a caller chose.

The hosted job's leg is ``tests/backend/test_erasure_receipt_hosted.py`` (withheld from the
open-source tree with the job). Fixtures are fictional (``gtm_core.fictionalize``).
"""

from __future__ import annotations

import ast
import json
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from gtm_core import keyed_hash, suppression
from gtm_core.erasure import (
    ErasureRefused,
    Subject,
    _cli,
    erase_files,
    new_erasure_id,
    receipt_path,
    write_receipt,
)
from gtm_core.ledgers import Ledgers
from gtm_core.optout_sets import DNC_ADDED_EVENT
from gtm_core.sequencer_vocab import PROVIDERS

REPO = Path(__file__).resolve().parents[2]
EMAIL = "robin.ortega@northwind.example"
ALIAS = "casey@marlowe.example"
NAME = "Robin Ortega"
DOMAIN = "northwind.example"
OTHER = "quinn.nakamura@northwind.example"
SUBJECT = Subject(email=EMAIL, name=NAME, domain=DOMAIN)
EID = "er-00000000000000d1"
#: Every readable form of the person, or of the other person a deleted file is named after, that a
#: receipt could carry: addresses, local parts, the name in each spelling a path takes, each word.
NEEDLES = (
    EMAIL,
    ALIAS,
    "robin",
    "ortega",
    "ortéga",
    "casey",
    "marlowe",
    "quinn",
    "nakamura",
    "notes4",
)


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)


def _office(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    member = "word/document.xml" if path.suffix == ".docx" else "ppt/slides/slide1.xml"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr(member, f"<doc><p><w:t>{text}</w:t></p></doc>")


class FakeStorage:
    def __init__(self, objects: dict[str, bytes]):
        self.objects = dict(objects)

    def list_keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.objects if k.startswith(prefix))

    def read(self, key: str) -> bytes:
        return self.objects[key]

    def delete(self, key: str) -> None:
        del self.objects[key]


def _seed(root: Path, *, mention: str = NAME) -> FakeStorage:
    """Two companies. Every deleted file's name leaks a shape a mask missed (D13 review): the name
    run together with another word, a word and a digit, a digit between words, an address, a folder
    in reversed order, and a file named after ANOTHER person that mentions this one. An alias address
    sits on a row carrying the person's name and domain; one opt-out is not yet mirrored."""
    pool = root / "acme" / "prospects" / "ready-to-load.csv"
    pool.parent.mkdir(parents=True, exist_ok=True)
    pool.write_text(
        "email,first,last,company_domain\n"
        f"{EMAIL},Robin,Ortega,{DOMAIN}\n"
        f"{ALIAS},Robin,Ortega,{DOMAIN}\n"
        f"{OTHER},Quinn,Nakamura,{DOMAIN}\n",
        encoding="utf-8",
    )
    accounts = root / "acme" / "accounts" / "northwind"
    _office(accounts / "RobinOrtegaNotes.docx", f"Call notes for {mention}")
    _office(accounts / "ortega2.docx", f"Second call with {mention}")
    _office(accounts / f"{EMAIL}.docx", f"Reply from {EMAIL}")
    _office(root / "acme" / "people" / "quinn-nakamura.docx", f"Quinn met {mention}")
    _office(root / "beta" / "accounts" / "northwind" / "Ortega_Robin" / "deck.pptx", mention)
    _office(accounts / "quinn-only.docx", "Quinn Nakamura's own notes")
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "enrolled", "email": EMAIL, "subject": "Intro"})
    led.append_history(
        {"event": "optout_detected", "email": EMAIL, "subject": "Re: Intro", "snippet": "stop"}
    )
    return FakeStorage(
        {
            f"w1/content/acme/exports/{ALIAS}.json": b"{}",
            "w1/content/beta/notes4robin.csv": f"email\n{ALIAS}\n".encode(),
            "w1/content/beta/other.csv": f"email\n{OTHER}\n".encode(),
        }
    )


def _log(tmp_path: Path) -> Path:
    return tmp_path / "data" / "erasure" / "local" / "erasure-log.jsonl"


def _erase(tmp_path: Path, subject: Subject = SUBJECT, mention: str = NAME, **kw):
    root = tmp_path / "content"
    storage = _seed(root, mention=mention)
    receipt = erase_files(
        root,
        subject,
        workspace_id="local",
        erasure_log=_log(tmp_path),
        erasure_id=EID,
        storage=storage,
        storage_prefix="w1/",
        today="2026-11-15",
        **kw,
    )
    return root, receipt


def _no_one_in(text: str) -> None:
    low = text.lower()
    for needle in NEEDLES:
        assert needle not in low, needle


def test_t18_both_connected_sequencers_are_listed_with_the_step_at_each(tmp_path):
    _, receipt = _erase(tmp_path, sequencers=("instantly", "saleshandy"))
    out = receipt.to_dict()
    steps = {s["sequencer"]: s for s in out["sequencer_steps"]}
    assert sorted(steps) == ["instantly", "saleshandy"]
    for slug, vendor, campaign, dnc_list in (
        ("saleshandy", "Saleshandy", "sequence", "Do Not Contact list"),
        ("instantly", "Instantly", "campaign", "Blocklist"),
    ):
        step = steps[slug]["step"]
        assert steps[slug]["vendor"] == vendor
        assert f"In {vendor}" in step and f"delete them from every {campaign}" in step
        # never implies the person is gone there: the platform removed nothing at the sequencer
        assert f"removed nothing in {vendor}" in step and f"added nothing to its {dnc_list}" in step
    assert "removed nothing at any sequencer" in out["do_not_contact_add"]
    assert "added nobody to any sequencer's do-not-contact list" in out["do_not_contact_add"]
    assert "not reached" in out["not_reached"].lower()


def test_t18_unknown_sequencers_lists_every_one_and_says_so(tmp_path):
    _, receipt = _erase(tmp_path)
    out = receipt.to_dict()
    assert [s["sequencer"] for s in out["sequencer_steps"]] == list(PROVIDERS)
    assert "could not tell which sequencers" in out["sequencers_note"]
    _, receipt = _erase(tmp_path / "none", sequencers=())
    out = receipt.to_dict()
    assert out["sequencer_steps"] == [] and "No sequencer is connected" in out["sequencers_note"]


def test_t18_the_receipt_lists_deleted_files_readable_rows_backups_and_the_kept_record(tmp_path):
    _, receipt = _erase(tmp_path, sequencers=("saleshandy", "lemlist"))
    out = receipt.to_dict()
    # each deleted file is listed, by its company folder and a keyed hash of its path, never a name
    scope = keyed_hash.SINGLE_TENANT_SCOPE
    deleted = (
        "acme/accounts/northwind/RobinOrtegaNotes.docx",
        "acme/accounts/northwind/ortega2.docx",
        f"acme/accounts/northwind/{EMAIL}.docx",
        "acme/people/quinn-nakamura.docx",
        "beta/accounts/northwind/Ortega_Robin/deck.pptx",
    )
    assert sorted(out["deleted_documents"], key=lambda d: d["path_hash"]) == sorted(
        (
            {
                "company": p.split("/")[0],
                "path_hash": keyed_hash.keyed_hash("erasure-receipt-path", p, scope=scope),
            }
            for p in deleted
        ),
        key=lambda d: d["path_hash"],
    )
    assert out["documents_deleted_per_company"] == {"acme": 4, "beta": 1}
    assert out["counts"]["documents"] == 5 and len(out["storage_deleted"]) == 2
    assert all(set(s) == {"path_hash"} for s in out["storage_deleted"])
    assert out["optouts_left_readable"] == 1 and "readable" in out["optouts_left_readable_note"]
    # backups: never more than the code does — replay (D11) is not built yet
    assert "covered once replay ships (D11)" in out["backups"]
    assert "not covered yet" in out["backups"]
    # the kept record: one per address (the one named and the alias found), keyed hash, key id,
    # reason, date — and the key id is the one the kept rows carry
    assert out["kept_record"] == {
        "rows": 2,
        "key_id": keyed_hash.key_id(scope),
        "reason": suppression.ERASED_REASON,
        "date": "2026-11-15",
    }
    assert "keyed hash" in out["kept_row"] and "never contacted again" in out["kept_row"]


@pytest.mark.parametrize(
    ("subject", "mention"),
    [
        pytest.param(SUBJECT, NAME, id="name-and-address"),
        pytest.param(Subject(email=EMAIL), EMAIL, id="email-only-request"),
        pytest.param(Subject(email=EMAIL, name="Robin Ortéga"), "Robin Ortéga", id="accented-name"),
    ],
)
def test_t18_no_readable_copy_of_anyone_in_the_receipt(tmp_path, subject, mention):
    """Every file name the D13 review found leaking (``RobinOrtegaNotes``, ``ortega2``,
    ``notes4robin``, an email-only request that never masks the name, an accented name behind an
    ASCII slug, a file named after somebody else) is deleted, and none of it reaches the receipt."""
    root, receipt = _erase(tmp_path, subject, mention, sequencers=("saleshandy",))
    assert receipt.counts["documents"] >= 4
    saved = write_receipt(root, receipt)
    _no_one_in(json.dumps(receipt.to_dict(), ensure_ascii=False))
    _no_one_in(saved.read_text(encoding="utf-8"))
    _no_one_in(saved.relative_to(root).as_posix())


@pytest.mark.parametrize("chosen", ["ortega2", "robin-ortega-1", "er-0018", "ER-00000000000000D1"])
def test_t18_only_an_id_the_job_made_is_accepted(tmp_path, chosen, capsys, monkeypatch):
    """A caller-chosen id becomes a file name and a log key: only the job's own shape is accepted."""
    root = tmp_path / "content"
    _seed(root)
    with pytest.raises(ErasureRefused, match="the erasure job makes"):
        erase_files(
            root, SUBJECT, workspace_id="local", erasure_log=_log(tmp_path), erasure_id=chosen
        )
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: _log(tmp_path))
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--content-root", str(root)]
    assert _cli([*argv, "--erasure-id", chosen]) == 2
    assert not _log(tmp_path).exists()
    made = new_erasure_id()
    erase_files(root, SUBJECT, workspace_id="local", erasure_log=_log(tmp_path), erasure_id=made)


def test_t18_the_erasure_makes_no_do_not_contact_add(tmp_path, monkeypatch, capsys):
    import agent.dnc_adapter
    import agent.dnc_dispatch

    calls: list[str] = []

    def _refuse(name):
        async def _call(*_a, **_k):
            calls.append(name)
            raise AssertionError(f"the erasure called {name}")

        return _call

    monkeypatch.setattr(agent.dnc_dispatch, "dispatch_approved_dnc_add", _refuse("saleshandy"))
    monkeypatch.setattr(agent.dnc_dispatch, "_add_items", _refuse("add_items"))
    monkeypatch.setattr(agent.dnc_adapter, "dispatch_adapter_dnc_add", _refuse("adapter"))
    root = tmp_path / "content"
    _seed(root)
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--name", NAME]
    argv += ["--domain", DOMAIN, "--content-root", str(root), "--erasure-id", EID]
    argv += ["--sequencer", "saleshandy", "--sequencer", "smartlead"]
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: _log(tmp_path))
    assert _cli(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert calls == []
    added = [
        row
        for hist in root.rglob("history.jsonl")
        for row in map(json.loads, hist.read_text(encoding="utf-8").splitlines())
        if row.get("event") == DNC_ADDED_EVENT
    ]
    assert added == [], "an erasure adds nobody to a do-not-contact list"
    assert [s["sequencer"] for s in out["sequencer_steps"]] == ["saleshandy", "smartlead"]
    assert "Global Block List" in out["sequencer_steps"][1]["step"]
    assert out["saved_as"] == f"_system/erasures/{EID}.json" and out["save_error"] == ""
    # and no erasure module can reach an add (the hosted job's module: tests/backend, withheld)
    for rel in (
        "gtm_core/erasure.py",
        "gtm_core/erasure_files.py",
        "gtm_core/erasure_ledgers.py",
        "gtm_core/erasure_subject.py",
    ):
        assert_no_dnc_add_path(REPO / rel)


def assert_no_dnc_add_path(path: Path) -> None:
    """``path`` imports no do-not-contact add path and names none of its entry points."""
    forbidden = {"agent.dnc_dispatch", "agent.dnc_adapter", "agent.optout_auto_add"}
    names = {"dispatch_approved_dnc_add", "dispatch_adapter_dnc_add", "add_dnc_items"}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            assert node.module not in forbidden, (path.name, node.module)
        elif isinstance(node, ast.Import):
            assert not {a.name for a in node.names} & forbidden, path.name
        elif isinstance(node, ast.Name | ast.Attribute):
            assert getattr(node, "id", getattr(node, "attr", "")) not in names, path.name
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert node.value not in names, path.name


def test_t18_the_receipt_is_saved_inside_the_content_root_and_never_overwritten(tmp_path):
    root, receipt = _erase(tmp_path, sequencers=("saleshandy",))
    first = write_receipt(root, receipt)
    assert first == root / "_system" / "erasures" / f"{EID}.json"
    assert first.resolve().is_relative_to(root.resolve())
    second = write_receipt(root, receipt)  # a resumed run keeps the first run's receipt
    assert second == root / "_system" / "erasures" / f"{EID}.2.json" and first.exists()
    assert json.loads(first.read_text(encoding="utf-8"))["erasure_id"] == EID
    # a single-tenant tree never gains the hosted marker
    assert not (root / "_workspace").exists()


def test_t18_a_hosted_receipt_sits_where_the_tenant_export_lists_it(tmp_path, monkeypatch):
    ws = str(uuid.UUID(int=18))
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = tmp_path / "workspaces" / ws / "content"
    root.mkdir(parents=True)
    assert receipt_path(root, EID) == root / "_workspace" / "erasures" / f"{EID}.json"


def test_t18_a_receipt_is_not_written_through_a_link(tmp_path):
    root, receipt = _erase(tmp_path, sequencers=("saleshandy",))
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (root / "_system").mkdir(exist_ok=True)
    (root / "_system" / "erasures").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ErasureRefused):
        write_receipt(root, receipt)
    assert list(outside.iterdir()) == []


def test_t18_a_receipt_that_cannot_be_kept_is_still_printed_and_says_so(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "content"
    _seed(root)
    (tmp_path / "elsewhere").mkdir()
    (root / "_system").mkdir()
    (root / "_system" / "erasures").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: _log(tmp_path))
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--content-root", str(root)]
    assert _cli(argv) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["saved_as"] is None and "not kept" in out["save_error"]
    assert out["counts"]["documents"] >= 1, "the erasure itself finished"


def test_t18_a_dry_run_writes_no_receipt(tmp_path, monkeypatch, capsys):
    root = tmp_path / "content"
    _seed(root)
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: _log(tmp_path))
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--content-root", str(root)]
    assert _cli([*argv, "--dry-run", "--sequencer", "lemlist"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] and out["sequencer_steps"][0]["vendor"] == "lemlist"
    assert out["saved_as"] is None and not (root / "_system" / "erasures").exists()


# ── R16 (verify fixes 2026-11-16): the verifier result, the id to resume with, a resumed list ──────


def test_r16_the_receipt_carries_the_ledger_verifier_result(tmp_path):
    """PRD §6: the receipt holds the ledger verifier result for each ledger the erasure rewrote."""
    _, receipt = _erase(tmp_path, sequencers=())
    out = receipt.to_dict()
    assert out["ledger_verification"] == [
        {"ledger": "acme/history.jsonl", "ok": True, "redacted_lines": 1, "breaks": []}
    ]
    _, preview = _erase(tmp_path / "preview", sequencers=(), dry_run=True)
    assert preview.to_dict()["ledger_verification"] == [], "a preview rewrites no ledger"


def test_r16_a_run_stopped_part_way_prints_its_id_and_the_resumed_receipt_lists_every_document(
    tmp_path, monkeypatch, capsys
):
    """The refusal says "run again with the same erasure id", so it prints the id; and the documents
    the stopped run already deleted (company ``acme``, before ``beta``'s files failed) are listed in
    the resumed run's receipt, from a record written beside the erasure log before each delete.

    A busy company is found before the first write, so it deletes nothing (PRD-116 ER-R2)."""
    import re

    from gtm_core import erasure
    from gtm_core.locks import profile_lock

    root = tmp_path / "content"
    _seed(root)
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: _log(tmp_path))
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--name", NAME]
    argv += ["--domain", DOMAIN, "--content-root", str(root), "--sequencer", "saleshandy"]
    document = root / "acme" / "accounts" / "northwind" / "ortega2.docx"
    with profile_lock(root, "beta"):
        assert _cli(argv) == 2
    assert "busy" in capsys.readouterr().err
    assert document.exists(), "a busy company must leave every company's files as they were"

    sweep_tree = erasure.sweep_tree

    def _beta_fails(folder, *args, **kwargs):
        if folder.name == "beta":
            raise OSError("disk went away")
        sweep_tree(folder, *args, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(erasure, "sweep_tree", _beta_fails)
        assert _cli(argv) == 1
    err = capsys.readouterr().err
    printed = re.findall(r"er-[0-9a-f]{16}", err)
    assert printed, err
    assert not document.exists(), "the stopped run had already deleted acme's documents"
    assert _cli([*argv, "--erasure-id", printed[0]]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["erasure_id"] == printed[0]
    assert out["documents_deleted_per_company"] == {"acme": 4, "beta": 1}
    assert out["counts"]["documents"] == 5 and len(out["deleted_documents"]) == 5
    _no_one_in(json.dumps(out, ensure_ascii=False))


# ── Review of 9a7987ad (2026-11-16): the verifier counts, and a resumed list is true ─────────────────


def test_review_a_ledger_that_does_not_verify_makes_the_receipt_incomplete(
    tmp_path, monkeypatch, capsys
):
    """Every chained ledger of every company is verified on a real run, the ones this erasure did
    not change too, and one that does not verify makes the receipt incomplete and the exit non-zero."""
    root = tmp_path / "content"
    _seed(root)
    led = Ledgers(SimpleNamespace(content_root=root), "beta")
    led.append_history({"event": "note", "subject": "kept"})
    led.append_history({"event": "note", "subject": "kept too"})
    path = root / "beta" / "history.jsonl"
    path.write_text(path.read_text("utf-8").replace('"kept"', '"edited"', 1), "utf-8")
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: _log(tmp_path))
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--content-root", str(root)]
    assert _cli(argv) == 2
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    verdicts = {v["ledger"]: v["ok"] for v in out["ledger_verification"]}
    assert verdicts == {"acme/history.jsonl": True, "beta/history.jsonl": False}
    assert out["complete"] is False and "not verify" in out["not_covered_note"]
    assert "er-" in captured.err


class _FailOnceStorage(FakeStorage):
    def __init__(self, objects: dict[str, bytes]):
        super().__init__(objects)
        self.failed = False

    def delete(self, key: str) -> None:
        if not self.failed:
            self.failed = True
            raise OSError("storage unavailable")
        super().delete(key)


def test_review_a_resumed_run_verifies_the_ledgers_the_stopped_run_rewrote(tmp_path):
    root = tmp_path / "content"
    storage = _seed(root)
    flaky = _FailOnceStorage(storage.objects)
    kw = {
        "workspace_id": "local",
        "erasure_log": _log(tmp_path),
        "erasure_id": EID,
        "storage_prefix": "w1/",
    }
    with pytest.raises(OSError):
        erase_files(root, SUBJECT, storage=flaky, **kw)  # ledgers rewritten, then storage failed
    receipt = erase_files(root, SUBJECT, storage=flaky, **kw)
    assert receipt.ledger_verification == [
        {"ledger": "acme/history.jsonl", "ok": True, "redacted_lines": 1, "breaks": []}
    ]
    assert receipt.to_dict()["complete"] is True


def test_review_a_journalled_file_still_there_after_the_resume_is_not_listed(tmp_path, monkeypatch):
    """A deletion is journalled before the unlink, so a stopped run can journal a file it never
    removed. The resumed receipt lists only what is really gone."""
    root = tmp_path / "content"
    storage = _seed(root)
    target = root / "acme" / "accounts" / "northwind" / "ortega2.docx"
    unlink = Path.unlink

    def _flaky(self, *a, **k):
        if self.name == target.name:
            raise OSError("file busy")
        return unlink(self, *a, **k)

    kw = {
        "workspace_id": "local",
        "erasure_log": _log(tmp_path),
        "erasure_id": EID,
        "storage_prefix": "w1/",
    }
    monkeypatch.setattr(Path, "unlink", _flaky)
    with pytest.raises(OSError):
        erase_files(root, SUBJECT, storage=storage, **kw)
    monkeypatch.setattr(Path, "unlink", unlink)
    _office(target, "Second call with somebody else")  # edited in between: no longer theirs
    receipt = erase_files(root, SUBJECT, storage=storage, **kw)
    assert target.exists()
    scope = keyed_hash.SINGLE_TENANT_SCOPE
    gone = keyed_hash.keyed_hash(
        "erasure-receipt-path", "acme/accounts/northwind/RobinOrtegaNotes.docx", scope=scope
    )
    kept = keyed_hash.keyed_hash(
        "erasure-receipt-path", "acme/accounts/northwind/ortega2.docx", scope=scope
    )
    listed = [d["path_hash"] for d in receipt.deleted_documents]
    assert gone in listed and kept not in listed
    assert receipt.counts["documents"] == len(listed) == 4


def test_the_journal_keeps_its_mode_its_link_refusal_and_its_fsync(tmp_path, monkeypatch):
    """LW-T5d (PRD-091 LW-R5 row 7): 0600 journal in 0700 folder, symlink refused, os.fsync per entry."""
    import os
    import stat

    from gtm_core.erasure_subject import Receipt

    journal_dir = tmp_path / "secure" / "erasure"
    journal = journal_dir / f"{EID}.deleted.jsonl"

    real_fsync = os.fsync
    synced_file_inodes: list[tuple[int, int]] = []

    def spy_fsync(fd: int) -> None:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            synced_file_inodes.append((st.st_dev, st.st_ino))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy_fsync)

    r = Receipt(erasure_id=EID, workspace_id="local", dry_run=False, journal=journal)
    r.note_document("acme/doc1.docx")
    assert (journal_dir.stat().st_mode & 0o777) == 0o700
    assert (journal.stat().st_mode & 0o777) == 0o600
    st = journal.stat()
    assert (st.st_dev, st.st_ino) in synced_file_inodes

    synced_file_inodes.clear()
    r.note_document("acme/doc2.docx")
    assert (st.st_dev, st.st_ino) in synced_file_inodes

    # Symlinked journal path must raise OSError and never touch target.
    target = tmp_path / "outside.jsonl"
    target.write_bytes(b"untouched\n")
    link_journal = journal_dir / f"{EID}-link.deleted.jsonl"
    link_journal.symlink_to(target)
    r_link = Receipt(erasure_id=EID, workspace_id="local", dry_run=False, journal=link_journal)
    with pytest.raises(OSError):
        r_link.note_document("acme/doc3.docx")
    assert target.read_bytes() == b"untouched\n"


def _ast_call_names(node: ast.AST) -> set[str]:
    out: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            if isinstance(sub.func, ast.Name):
                out.add(sub.func.id)
            elif isinstance(sub.func, ast.Attribute):
                out.add(sub.func.attr)
    return out


def _handler_catches_value_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    return any(
        isinstance(sub, ast.Name) and sub.id in ("ValueError", "Exception", "BaseException")
        for sub in ast.walk(handler.type)
    )


def _assert_no_value_error_wraps_note_document(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls_by_fn = {n.name: _ast_call_names(n) for n in tree.body if isinstance(n, ast.FunctionDef)}

    def reaches_note_document(seed: set[str]) -> bool:
        seen, queue = set(seed), list(seed)
        while queue:
            cur = queue.pop()
            if cur == "note_document":
                return True
            for nxt in calls_by_fn.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(
            _handler_catches_value_error(h) for h in node.handlers
        ):
            for stmt in node.body:
                assert not reaches_note_document(_ast_call_names(stmt)), ast.dump(stmt)


def test_a_journal_ending_mid_line_stops_before_the_deletion_it_would_record(
    tmp_path, monkeypatch, capsys
):
    """LW-T5g (PRD-091 LW-R5 row 7): torn journal refuses before unlink, exits 2 with next step."""
    from gtm_core import erasure_files
    from gtm_core.append_only import TornTailRefused
    from gtm_core.erasure_subject import Receipt, deletion_journal

    root = tmp_path / "content"
    doc = root / "acme" / "accounts" / "northwind" / "RobinOrtegaNotes.docx"
    _office(doc, f"Call notes for {NAME}")

    log_path = _log(tmp_path)
    journal = deletion_journal(log_path, EID)
    journal.parent.mkdir(parents=True, exist_ok=True)
    # Two runs of the same erasure id: run 1 resumed cleanly, then a fragment landed mid-run.
    r1 = Receipt(erasure_id=EID, workspace_id="local", dry_run=False)
    r1.resume(journal)
    r1.note_document("acme/other.docx")
    r2 = Receipt(erasure_id=EID, workspace_id="local", dry_run=False)
    r2.resume(journal)
    torn_bytes = journal.read_bytes() + b'{"kind": "document", "company": "acme"'
    journal.write_bytes(torn_bytes)

    with pytest.raises(TornTailRefused):
        erasure_files._delete_document(doc, r2, root)
    assert doc.exists()
    assert journal.read_bytes() == torn_bytes

    # CLI path: after resume succeeds, a mid-run torn tail stops before deleting and exits 2.
    root2 = tmp_path / "content2"
    doc2 = root2 / "acme" / "accounts" / "northwind" / "RobinOrtegaNotes.docx"
    _office(doc2, f"Call notes for {NAME}")
    log2 = tmp_path / "data2" / "erasure" / "local" / "erasure-log.jsonl"
    journal2 = deletion_journal(log2, EID)
    real_resume = Receipt.resume

    def tear_after_resume(self, jpath: Path) -> None:
        real_resume(self, jpath)
        jpath.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        jpath.write_bytes(b'{"kind": "document", "half')

    monkeypatch.setattr(Receipt, "resume", tear_after_resume)
    monkeypatch.setattr("gtm_core.paths.resolve_erasure_log", lambda _ws: log2)
    rc = _cli(
        [
            "erase-contact",
            "--workspace",
            "local",
            "--email",
            EMAIL,
            "--name",
            NAME,
            "--domain",
            DOMAIN,
            "--content-root",
            str(root2),
            "--erasure-id",
            EID,
        ]
    )
    assert rc == 2
    err = capsys.readouterr().err
    assert "refused:" in err
    assert "ends mid-line" in err
    assert "erasure journal" in err
    assert doc2.exists()
    assert journal2.read_bytes() == b'{"kind": "document", "half'

    _assert_no_value_error_wraps_note_document(REPO / "gtm_core" / "erasure_files.py")
