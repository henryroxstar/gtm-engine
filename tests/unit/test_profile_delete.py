"""The file half of a company delete (PRD-075 A1-R9, A1-R13.7), without a database.

``gtm_core.profile_delete`` is the one writer the API route and the operator CLI both call. These
tests hold what only it can promise: it never leaves its roots, never follows a symlink, never touches
another company, keeps the opt-outs *before* it removes anything and proves it by re-read, and resumes
after a partial failure. A fictional company (``acme``) and a neighbour (``beta``) throughout.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gtm_core import profile_delete as pd
from gtm_core import suppression as sup
from gtm_core.dispatch_intents import FileIntentStore
from gtm_core.ledgers import Ledgers
from gtm_core.profile_delete_reads import people_not_kept
from gtm_core.prospect_paths import suppression_ledger

PERSON = "person@example.test"
OTHER = "other@example.test"


class Cfg:
    def __init__(self, content_root: Path) -> None:
        self.content_root = content_root


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def tree(tmp_path):
    """Two companies, each with a live folder, content, and (acme only) a staged draft."""
    profiles, content = tmp_path / "profiles", tmp_path / "content"
    for name in ("acme", "beta"):
        _write(profiles / name / "PROFILE.md", f"company: {name}\n")
        _write(profiles / name / "knowledge" / "company.md")
        _write(content / name / "history.jsonl", "")
        _write(content / name / "prospects" / "latest.json", "[]")
        _write(content / name / "prospects" / "master.csv", "a,b\n")
        _write(content / name / "runs" / "r1.json", "{}")
        _write(content / name / ".lock", "")
    _write(profiles / ".staging" / "acme" / "PROFILE.md")
    _write(profiles / "_template" / "knowledge" / "x.md")
    _write(content / "_system" / "history.jsonl", "")
    return type("T", (), {"profiles": profiles, "content": content, "tmp": tmp_path})


def _digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        h.update(str(p.relative_to(root)).encode())
        if p.is_file() and not p.is_symlink():
            h.update(p.read_bytes())
    return h.hexdigest()


def _ledger_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _record(tree, profile: str, *rows: tuple[str, str]) -> None:
    sup.record(
        suppression_ledger(profile, tree.content),
        [sup.Suppression(email=e, reason=r, date="2026-01-02") for e, r in rows],
    )


# ── the plan ──────────────────────────────────────────────────────────────────────────────────


def test_plan_counts_files_by_area_and_changes_nothing(tree):
    before = (_digest(tree.profiles), _digest(tree.content))
    p = pd.plan(
        "acme", profiles_root=tree.profiles, content_root=tree.content, email_tool="Instantly"
    )
    assert p.removes == {
        "company_files": 2,
        "staged_files": 1,
        "prospect_files": 2,
        "working_files": 2,  # history.jsonl and runs/r1.json; the .lock is not counted
    }
    names = [k["what"] for k in p.keeps]
    assert "People who opted out" in names and "Contacts already in Instantly" in names
    assert all({"what", "why", "where_to_act"} <= set(k) for k in p.keeps)
    assert (_digest(tree.profiles), _digest(tree.content)) == before


def test_the_kept_list_names_every_record_the_prd_lists():
    names = " | ".join(k["what"] for k in pd.kept_list("Instantly"))
    for word in ("opted out", "Spend", "published", "Instantly", "admin tables", "machines"):
        assert word in names, word


def test_an_operator_boxs_kept_list_leaves_out_the_server_side_records():
    names = " | ".join(k["what"] for k in pd.kept_list("Instantly", hosted=False))
    assert "Spend" not in names and "admin tables" not in names
    assert "opted out" in names and "machines" in names


# ── confinement ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "name", ["_system", "_workspace", "_template", ".staging", "_x", ".hidden"]
)
def test_a_reserved_or_hidden_name_is_never_deleted(tree, name):
    _write(tree.content / name / "keep.txt")
    _write(tree.profiles / name / "keep.txt")
    before = (_digest(tree.profiles), _digest(tree.content))
    with pytest.raises(pd.DeleteUnsafe):
        pd.remove_files(name, profiles_root=tree.profiles, content_root=tree.content)
    with pytest.raises(pd.DeleteUnsafe):
        pd.plan(name, profiles_root=tree.profiles, content_root=tree.content)
    assert (_digest(tree.profiles), _digest(tree.content)) == before


@pytest.mark.parametrize("name", ["../beta", "a/b", "", ".."])
def test_a_traversal_name_is_refused(tree, name):
    with pytest.raises((pd.DeleteRefused, ValueError)):
        pd.remove_files(name, profiles_root=tree.profiles, content_root=tree.content)


def test_a_symlinked_company_folder_is_refused_and_its_target_survives(tree):
    outside = tree.tmp / "elsewhere"
    _write(outside / "precious.txt")
    (tree.profiles / "acme").rename(tree.tmp / "acme-moved")
    os.symlink(outside, tree.profiles / "acme")
    before = _digest(tree.content)
    with pytest.raises(pd.DeleteUnsafe, match="symlink"):
        pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert (outside / "precious.txt").exists()
    assert _digest(tree.content) == before, "nothing is removed once any path is refused"


def test_a_symlinked_content_folder_is_refused_before_the_company_folder_goes(tree):
    outside = tree.tmp / "elsewhere"
    _write(outside / "precious.txt")
    (tree.content / "acme").rename(tree.tmp / "content-moved")
    os.symlink(outside, tree.content / "acme")
    with pytest.raises(pd.DeleteUnsafe):
        pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert (tree.profiles / "acme" / "PROFILE.md").exists(), "the live folder stays: all or nothing"
    assert (outside / "precious.txt").exists()


def test_a_symlink_inside_the_company_is_unlinked_not_followed(tree):
    outside = tree.tmp / "elsewhere"
    _write(outside / "precious.txt")
    os.symlink(outside, tree.content / "acme" / "prospects" / "link")
    result = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert result.complete
    assert (outside / "precious.txt").exists(), "rmtree never follows a link out of the company"
    assert not (tree.content / "acme" / "prospects").exists()


def test_a_root_that_is_itself_a_link_is_fine_a_drive_backed_content_folder(tree):
    real = tree.tmp / "real-content"
    tree.content.rename(real)
    os.symlink(real, tree.content)
    result = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert result.complete and pd.finish("acme", content_root=tree.content)
    assert not (real / "acme").exists() and (real / "beta" / "history.jsonl").exists()


def test_a_staging_folder_that_is_a_link_out_of_the_workspace_is_refused(tree):
    outside = tree.tmp / "elsewhere"
    _write(outside / "acme" / "precious.txt")
    shutil_rmtree = __import__("shutil").rmtree
    shutil_rmtree(tree.profiles / ".staging")
    os.symlink(outside, tree.profiles / ".staging")
    with pytest.raises(pd.DeleteUnsafe):
        pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert (outside / "acme" / "precious.txt").exists()
    assert (tree.profiles / "acme" / "PROFILE.md").exists(), "all or nothing"


# ── removal ───────────────────────────────────────────────────────────────────────────────────


def test_remove_files_removes_the_three_folders_but_keeps_the_lock_and_the_neighbour(tree):
    beta = (_digest(tree.profiles / "beta"), _digest(tree.content / "beta"))
    template = _digest(tree.profiles / "_template")
    system = _digest(tree.content / "_system")
    result = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert result.complete and result.failed == []
    assert result.removed == {
        "company_files": 2,
        "staged_files": 1,
        "prospect_files": 2,
        "working_files": 2,
    }
    assert not (tree.profiles / "acme").exists()
    assert not (tree.profiles / ".staging" / "acme").exists()
    assert sorted(p.name for p in (tree.content / "acme").iterdir()) == [".lock"]
    assert (_digest(tree.profiles / "beta"), _digest(tree.content / "beta")) == beta
    assert _digest(tree.profiles / "_template") == template
    assert _digest(tree.content / "_system") == system


def test_finish_removes_the_lock_and_the_folder(tree):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert pd.finish("acme", content_root=tree.content) is True
    assert not (tree.content / "acme").exists()
    assert pd.finish("acme", content_root=tree.content) is True, "idempotent"


def test_finish_leaves_a_folder_something_wrote_into_and_says_so(tree):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    _write(tree.content / "acme" / "late.txt")
    assert pd.finish("acme", content_root=tree.content) is False
    assert (tree.content / "acme" / "late.txt").exists()
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert pd.finish("acme", content_root=tree.content) is True


def test_after_finish_returns_false_the_lock_still_exists(tree):
    """F5: a False return must leave the caller's lock file on disk, or the next caller creates and
    locks a fresh one while this caller still holds the company."""
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    lock = tree.content / "acme" / ".lock"
    inode = os.stat(lock).st_ino
    _write(tree.content / "acme" / "late.txt")
    assert pd.finish("acme", content_root=tree.content) is False
    assert lock.exists() and os.stat(lock).st_ino == inode


def test_a_file_landing_after_the_check_puts_the_same_lock_back(tree, monkeypatch):
    """The residue check passes, then a writer lands a file before rmdir: the .lock is moved back,
    the same file (so the caller's flock still holds it), and nothing is left beside the folder."""
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    lock = tree.content / "acme" / ".lock"
    inode = os.stat(lock).st_ino
    real_rmdir = Path.rmdir

    def late_writer(self: Path) -> None:
        _write(self / "late.txt")
        real_rmdir(self)

    monkeypatch.setattr(Path, "rmdir", late_writer)
    assert pd.finish("acme", content_root=tree.content) is False
    assert lock.exists() and os.stat(lock).st_ino == inode
    assert not list(tree.content.glob(".acme*")), "the moved-aside lock was put back"

    monkeypatch.setattr(Path, "rmdir", real_rmdir)
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert pd.finish("acme", content_root=tree.content) is True
    assert not (tree.content / "acme").exists() and not list(tree.content.glob(".acme*"))


def test_a_lock_created_while_the_folder_is_removed_is_not_overwritten(tree, monkeypatch):
    """A new caller of profile_lock creates a fresh .lock between the move and rmdir (so rmdir fails):
    its file is kept, not overwritten by the moved-aside one, and finish raises LockConflict, which is
    not a DeleteRefused (callers must not treat it as an ordinary refusal or retry under it)."""
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    lock = tree.content / "acme" / ".lock"
    old_inode = os.stat(lock).st_ino
    real_rmdir = Path.rmdir
    created: dict[str, int] = {}

    def new_caller_then_rmdir(self: Path) -> None:
        (self / ".lock").write_text("")  # what profile_lock's open('.lock', 'w') does
        created["inode"] = os.stat(self / ".lock").st_ino
        real_rmdir(self)

    monkeypatch.setattr(Path, "rmdir", new_caller_then_rmdir)
    with pytest.raises(pd.LockConflict, match="re-created by another caller"):
        pd.finish("acme", content_root=tree.content)
    assert not issubclass(pd.LockConflict, pd.DeleteRefused)
    assert lock.exists() and os.stat(lock).st_ino == created["inode"] != old_inode
    assert not list(tree.content.glob(".acme*")), "the moved-aside lock was dropped"


def test_a_stale_finishing_file_from_a_crash_is_swept(tree):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    _write(tree.content / ".acme.lock.finishing")
    _write(tree.content / ".beta.lock.finishing")
    assert pd.finish("acme", content_root=tree.content) is True
    assert not (tree.content / "acme").exists()
    assert not (tree.content / ".acme.lock.finishing").exists()
    assert (tree.content / ".beta.lock.finishing").exists(), "another company's is untouched"


def test_a_stale_finishing_file_is_swept_even_when_the_folder_is_not_empty(tree):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    _write(tree.content / ".acme.lock.finishing")
    _write(tree.content / "acme" / "late.txt")
    assert pd.finish("acme", content_root=tree.content) is False
    assert not (tree.content / ".acme.lock.finishing").exists()
    assert (tree.content / "acme" / ".lock").exists()


def test_a_repeat_finish_after_clearing_the_residue_removes_both(tree):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    _write(tree.content / "acme" / "late.txt")
    assert pd.finish("acme", content_root=tree.content) is False
    (tree.content / "acme" / "late.txt").unlink()
    assert pd.finish("acme", content_root=tree.content) is True
    assert not (tree.content / "acme" / ".lock").exists()
    assert not (tree.content / "acme").exists()
    assert not list(tree.content.glob(".acme*"))
    assert (tree.content / "beta" / ".lock").exists(), "the neighbour's lock is untouched"


def test_a_persistent_failure_is_reported_and_a_repeat_call_resumes(tree, monkeypatch):
    real = pd._rmtree
    broken = {"on": True}

    def flaky(path: Path) -> None:
        if broken["on"] and "prospects" in path.parts:
            raise PermissionError(13, "injected", str(path))
        real(path)

    monkeypatch.setattr(pd, "_rmtree", flaky)
    first = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert not first.complete
    assert first.failed and all("prospects" in f for f in first.failed)
    assert not (tree.profiles / "acme").exists(), "files the fault did not touch are gone"
    assert (tree.content / "acme" / "prospects" / "master.csv").exists()
    assert pd.finish("acme", content_root=tree.content) is False

    broken["on"] = False  # the fault clears; a repeat call is the resume
    second = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert second.complete
    assert pd.finish("acme", content_root=tree.content) is True
    assert (tree.profiles / "beta" / "PROFILE.md").exists()


def test_a_transient_failure_is_retried_once(tree, monkeypatch):
    real, calls = pd._rmtree, {"n": 0}

    def once(path: Path) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(5, "flaky", str(path))
        real(path)

    monkeypatch.setattr(pd, "_rmtree", once)
    result = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert result.complete


def test_remove_files_is_idempotent(tree):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    again = pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert again.complete and again.removed.get("company_files", 0) == 0


def test_on_step_names_each_removal_before_it_happens(tree):
    seen = []
    pd.remove_files(
        "acme",
        profiles_root=tree.profiles,
        content_root=tree.content,
        on_step=lambda s: seen.append((s, (tree.profiles / "acme").exists())),
    )
    assert seen[0] == ("company", True) and seen[1][0] == "staged" and seen[-1][0] == "content"


# ── the blocks that read files ────────────────────────────────────────────────────────────────


def _history(tree, profile: str, *rows: dict) -> None:
    led = Ledgers(Cfg(tree.content), profile)
    for row in rows:
        led.append_history(row)


def test_a_recent_enrolment_blocks_with_the_date_it_clears(tree):
    now = datetime(2026, 11, 4, tzinfo=UTC)
    stamp = (now - timedelta(days=30)).isoformat()
    path = tree.content / "acme" / "history.jsonl"
    path.write_text(json.dumps({"event": "enrolled", "ts": stamp, "provider": "instantly"}) + "\n")
    block = pd.enrolment_block("acme", tree.content, now=now)
    assert block is not None
    last, after = block
    assert last == datetime.fromisoformat(stamp)
    assert after == last + timedelta(days=60)


def test_a_failed_enrolment_counts_because_it_may_have_sent(tree):
    now = datetime(2026, 11, 4, tzinfo=UTC)
    stamp = (now - timedelta(days=2)).isoformat()
    (tree.content / "acme" / "history.jsonl").write_text(
        json.dumps({"event": "enroll_failed", "ts": stamp}) + "\n"
    )
    assert pd.enrolment_block("acme", tree.content, now=now) is not None


def test_an_enrolment_61_days_ago_no_longer_blocks(tree):
    now = datetime(2026, 11, 4, tzinfo=UTC)
    stamp = (now - timedelta(days=61)).isoformat()
    (tree.content / "acme" / "history.jsonl").write_text(
        json.dumps({"event": "enrolled", "ts": stamp}) + "\n"
    )
    assert pd.enrolment_block("acme", tree.content, now=now) is None


def test_the_enrolment_ledger_is_read_too(tree):
    from gtm_core.enrolments import path_for

    now = datetime(2026, 11, 4, tzinfo=UTC)
    stamp = (now - timedelta(days=10)).isoformat()
    _write(path_for(tree.content, "acme"), json.dumps({"dispatched_at": stamp}) + "\n")
    assert pd.enrolment_block("acme", tree.content, now=now) is not None


@pytest.mark.parametrize(
    "row",
    [
        {"event": "enrolled", "ts": "not-a-date"},
        {"event": "enrolled", "ts": ""},
        {"event": "enrolled"},
        {"event": "enroll_failed", "ts": None},
    ],
)
def test_an_enrolment_whose_time_cannot_be_read_counts_as_recent(tree, row):
    """A delete must not guess about an enrolment (it may have emailed people): an unreadable time is
    treated as now, so the block holds for the whole window instead of silently clearing."""
    now = datetime(2026, 11, 4, tzinfo=UTC)
    (tree.content / "acme" / "history.jsonl").write_text(json.dumps(row) + "\n")
    block = pd.enrolment_block("acme", tree.content, now=now)
    assert block is not None
    last, after = block
    assert last >= now and after == last + timedelta(days=60)


@pytest.mark.parametrize(
    "line", ['{"dispatched_at": "garbage"}', "{}", "not json at all", '["a", "list"]']
)
def test_an_enrolment_ledger_line_that_cannot_be_read_counts_as_recent(tree, line):
    from gtm_core.enrolments import path_for

    now = datetime(2026, 11, 4, tzinfo=UTC)
    _write(path_for(tree.content, "acme"), line + "\n")
    assert pd.enrolment_block("acme", tree.content, now=now) is not None


def test_an_enrolment_ledger_that_exists_but_cannot_be_read_counts_as_recent(tree):
    from gtm_core.enrolments import path_for

    path_for(tree.content, "acme").mkdir(parents=True)  # a directory where the file should be
    assert pd.enrolment_block("acme", tree.content) is not None


def test_unreadable_lines_that_are_not_enrolments_do_not_block(tree):
    from gtm_core.enrolments import path_for

    now = datetime(2026, 11, 4, tzinfo=UTC)
    (tree.content / "acme" / "history.jsonl").write_text(
        json.dumps({"event": "published", "ts": "not-a-date"}) + "\n"
    )
    _write(path_for(tree.content, "acme"), "\n   \n")  # blank lines are not records
    assert pd.enrolment_block("acme", tree.content, now=now) is None


def test_a_company_that_never_enrolled_anyone_is_not_blocked(tree):
    assert pd.last_enrolled("acme", tree.content) is None
    assert pd.enrolment_block("acme", tree.content) is None


def test_an_unsettled_send_is_listed_and_a_settled_one_is_not(tree):
    store = FileIntentStore(Ledgers(Cfg(tree.content), "acme"))
    claimed = asyncio.run(store.claim("seq1", [PERSON], tool="import"))
    asyncio.run(store.record_outcome(claimed.batch_id, "unknown"))
    open_ = asyncio.run(pd.open_send_batches("acme", tree.content))
    assert [b.batch_id for b in open_] == [claimed.batch_id]
    asyncio.run(store.resolve(claimed.batch_id, "not_sent"))
    assert asyncio.run(pd.open_send_batches("acme", tree.content)) == []


# ── keeping the opt-outs: a hosted workspace ──────────────────────────────────────────────────


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    """A hosted workspace tree: <workspaces root>/<ws>/{profiles,content}."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    ws = tmp_path / "workspaces" / "11111111-1111-1111-1111-111111111111"
    profiles, content = ws / "profiles", ws / "content"
    for name in ("acme", "beta"):
        _write(profiles / name / "PROFILE.md", f"brand_name: {name.title()} Co\n")
        _write(content / name / "history.jsonl", "")
    return type("H", (), {"profiles": profiles, "content": content, "ws": ws})


def _ws_ledger(h) -> Path:
    return h.content / "_workspace" / "suppression.csv"


def test_hosted_opt_outs_move_to_the_workspace_ledger_and_company_exclusions_do_not(hosted):
    sup.record(
        suppression_ledger("acme", hosted.content),
        [
            sup.Suppression(email=PERSON, reason="dnc-optout", date="2026-01-02"),
            sup.Suppression(email=OTHER, reason="competitor", date="2026-01-02"),
        ],
    )
    r = pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert (r.retained, r.candidates, r.destination) == (1, 0, "workspace")
    rows = _ledger_rows(_ws_ledger(hosted))
    assert [(x["email"], x["reason"], x["from_company"]) for x in rows] == [
        (PERSON, "dnc-optout", "Acme Co")
    ]


def test_hosted_a_pending_detection_is_kept_as_an_opt_out(hosted):
    _history(
        hosted,
        "acme",
        {"event": "optout_detected", "email": "Pending@Example.Test", "skill": "optout-watch"},
        {"event": "optout_unreadable", "email": "unread@example.test"},
        {"event": "reply_sent", "email": "someone@example.test"},
    )
    r = pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert (r.retained, r.candidates) == (2, 2)
    rows = {x["email"]: x["reason"] for x in _ledger_rows(_ws_ledger(hosted))}
    assert rows == {"pending@example.test": "dnc-optout", "unread@example.test": "dnc-optout"}


def test_hosted_an_open_ledger_write_failure_is_kept_so_the_delete_cannot_destroy_the_only_record(
    hosted,
):
    """A DNC add whose local ledger write failed leaves a ``dnc.ledger_write_failed`` row naming the
    addresses in the COMPANY's history, and nowhere else. Deleting the company took that row with it
    (re-audit item 7); the delete now carries those addresses into the workspace ledger first."""
    from agent import dnc_ledger_repair as repair

    _history(
        hosted,
        "acme",
        {
            "event": repair.FAILED_EVENT,
            "skill": "dnc-add",
            "profile": "acme",
            "addresses": ["Gap@Example.Test", "second@example.test"],
            "failure_id": "f1",
        },
    )
    r = pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert (r.retained, r.candidates, r.destination) == (2, 2, "workspace")
    rows = {x["email"]: x["reason"] for x in _ledger_rows(_ws_ledger(hosted))}
    assert rows == {"gap@example.test": "dnc-optout", "second@example.test": "dnc-optout"}


def test_the_failure_event_name_the_delete_reads_is_the_one_the_repair_writes():
    from agent import dnc_ledger_repair as repair

    assert pd.LEDGER_WRITE_FAILED_EVENT == repair.FAILED_EVENT


def test_hosted_a_ledger_write_failure_row_that_cannot_be_kept_refuses(hosted, monkeypatch):
    from agent import dnc_ledger_repair as repair

    _history(
        hosted,
        "acme",
        {"event": repair.FAILED_EVENT, "profile": "acme", "addresses": [PERSON], "failure_id": "f"},
    )

    def boom(*a, **k):
        raise sup.LedgerLockTimeout("stuck")

    monkeypatch.setattr(sup, "record", boom)
    with pytest.raises(pd.SuppressionRetentionFailed, match="LedgerLockTimeout"):
        pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)


def test_hosted_the_old_spellings_are_read_too(hosted):
    from gtm_core.prospect_paths import misplaced_suppression_ledgers

    old = misplaced_suppression_ledgers("acme", hosted.content)[0]
    _write(old, "email,reason,date,note\nold@example.test,dnc-optout,2026-01-02,\n")
    r = pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert r.retained == 1
    assert [x["email"] for x in _ledger_rows(_ws_ledger(hosted))] == ["old@example.test"]


def test_hosted_the_neighbours_gate_reads_the_retained_opt_out(hosted):
    _record_hosted(hosted, "acme", PERSON, "dnc-optout")
    pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    pd.remove_files("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    index = sup.load_suppression_index("beta", hosted.content)
    assert index.match({"email": PERSON}) is not None, "beta still excludes the person"
    assert not suppression_ledger("acme", hosted.content).exists(), "acme's own ledger is gone"


def _record_hosted(h, profile, email, reason):
    sup.record(
        suppression_ledger(profile, h.content),
        [sup.Suppression(email=email, reason=reason, date="2026-01-02")],
    )


def test_hosted_retaining_twice_adds_nothing_the_second_time(hosted):
    _record_hosted(hosted, "acme", PERSON, "dnc-optout")
    pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    before = _ws_ledger(hosted).read_text()
    pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert _ws_ledger(hosted).read_text() == before


def test_the_people_a_delete_does_not_keep_are_counted_by_reason_kind_with_no_personal_data(hosted):
    """A company-scoped person row (a fit judgment, a free-text reason naming no opt-out: the owner's
    rule, unchanged) goes with the company. The person deleting it is told how many, and of which kind,
    before confirming: counts and reason codes only, never the free text or an address."""
    sup.record(
        suppression_ledger("acme", hosted.content),
        [
            sup.Suppression(email=PERSON, reason="dnc-optout", date="2026-01-02"),
            sup.Suppression(email="", company_domain="rival.example.test", reason="competitor"),
            sup.Suppression(email=OTHER, reason="eval-wrong-person", date="2026-01-02"),
            sup.Suppression(
                email="a@example.test", reason="met them at the fair", date="2026-01-02"
            ),
            sup.Suppression(
                email="b@example.test", reason="call back in spring", date="2026-01-02"
            ),
            sup.Suppression(
                email="c@example.test", reason="unsubscribed via reply", date="2026-01-02"
            ),
            sup.Suppression(
                email="", name="Pat Example", company_domain="example.test", reason="role-mismatch"
            ),
        ],
    )
    counts = people_not_kept("acme", content_root=hosted.content)
    assert counts == {"eval-wrong-person": 1, "free-text": 2, "role-mismatch": 1}
    assert "fair" not in json.dumps(counts) and "example.test" not in json.dumps(counts)


def test_a_company_with_no_ledger_drops_no_people(hosted):
    assert people_not_kept("acme", content_root=hosted.content) == {}


def test_an_unreadable_ledger_cannot_say_who_is_not_kept(hosted):
    """``None``, not ``{}``: an empty answer would read as "nobody is dropped"."""
    _write(suppression_ledger("acme", hosted.content), "nothing,useful\nx,y\n")
    assert people_not_kept("acme", content_root=hosted.content) is None


def test_hosted_a_company_with_nothing_to_keep_succeeds_and_says_so(hosted):
    r = pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert r.nothing_to_keep and r.retained == 0


def test_hosted_an_unreadable_company_ledger_refuses_with_nothing_removed(hosted):
    ledger = suppression_ledger("acme", hosted.content)
    _write(ledger, "nothing,useful\nx,y\n")  # no `email` column: cannot be read faithfully
    with pytest.raises(pd.SuppressionRetentionFailed):
        pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert (hosted.profiles / "acme" / "PROFILE.md").exists()


def test_hosted_a_symlinked_workspace_ledger_folder_refuses(hosted):
    _record_hosted(hosted, "acme", PERSON, "dnc-optout")
    elsewhere = hosted.ws.parent / "stolen"
    elsewhere.mkdir()
    os.symlink(elsewhere, hosted.content / "_workspace")
    with pytest.raises(pd.SuppressionRetentionFailed):
        pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)
    assert list(elsewhere.iterdir()) == [], "nothing was written through the link"


def test_hosted_a_copy_that_cannot_be_proven_by_re_read_refuses(hosted, monkeypatch):
    """The verification is a re-read, not a trust in the writer: a writer that reports success and
    writes nothing must not let the delete proceed."""
    _record_hosted(hosted, "acme", PERSON, "dnc-optout")
    monkeypatch.setattr(sup, "record", lambda *a, **k: sup.RecordResult(1, 0, 0))
    with pytest.raises(pd.SuppressionRetentionFailed, match="not in workspace"):
        pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)


def test_hosted_a_failed_write_refuses(hosted, monkeypatch):
    _record_hosted(hosted, "acme", PERSON, "dnc-optout")

    def boom(*a, **k):
        raise sup.LedgerLockTimeout("stuck")

    monkeypatch.setattr(sup, "record", boom)
    with pytest.raises(pd.SuppressionRetentionFailed, match="LedgerLockTimeout"):
        pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)


# ── keeping the opt-outs: an operator box ─────────────────────────────────────────────────────


def test_a_box_has_no_workspace_ledger_so_opt_outs_need_a_named_file(tree):
    _record(tree, "acme", (PERSON, "dnc-optout"))
    with pytest.raises(pd.SuppressionRetentionFailed, match="name a ledger file"):
        pd.retain_optouts("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert suppression_ledger("acme", tree.content).exists(), "nothing was touched"


def test_a_box_keeps_opt_outs_in_the_named_file_and_verifies_it(tree):
    _record(tree, "acme", (PERSON, "dnc-optout"), (OTHER, "customer"))
    keep = tree.tmp / "kept" / "acme-optouts.csv"
    r = pd.retain_optouts(
        "acme", profiles_root=tree.profiles, content_root=tree.content, elsewhere=keep
    )
    assert (r.retained, r.destination) == (1, str(keep))
    assert [x["email"] for x in _ledger_rows(keep)] == [PERSON]


def test_a_box_with_no_opt_outs_needs_no_file(tree):
    r = pd.retain_optouts("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert r.nothing_to_keep


def test_retain_refuses_a_reserved_name(tree):
    with pytest.raises(pd.DeleteUnsafe):
        pd.retain_optouts("_system", profiles_root=tree.profiles, content_root=tree.content)


# ── the operator box ──────────────────────────────────────────────────────────────────────────


def test_a_vps_delete_leaves_the_git_managed_profile_folders_alone(tree):
    p = pd.plan(
        "acme", profiles_root=tree.profiles, content_root=tree.content, keep_profile_folders=True
    )
    assert p.removes["company_files"] == 0 and p.removes["staged_files"] == 0
    assert p.removes["prospect_files"] == 2
    profiles_before = _digest(tree.profiles)
    result = pd.remove_files(
        "acme", profiles_root=tree.profiles, content_root=tree.content, keep_profile_folders=True
    )
    assert result.complete
    assert _digest(tree.profiles) == profiles_before, "git pull removes the profile folder, not us"
    assert sorted(p.name for p in (tree.content / "acme").iterdir()) == [".lock"]


def test_the_company_name_is_read_from_the_company_key(tree):
    samples = {
        "plain": ("company: Acme Corp\n", "Acme Corp"),
        "fenced": ("# X\n\n```\ncompany:         Acme Corp\nfoo: bar\n```\n", "Acme Corp"),
        "quoted": ('company: "Acme, Inc."\n', "Acme, Inc."),
        "single": ("company: 'Acme'\n", "Acme"),
        "missing": ("brand_name: Acme\n", None),
        "empty": ("company:\n", None),
    }
    for key, (text, want) in samples.items():
        _write(tree.profiles / key / "PROFILE.md", text)
        assert pd.company_name(tree.profiles, key) == want, key
    assert pd.company_name(tree.profiles, "nobody") is None
    assert pd.company_name(tree.profiles, "../x") is None


def test_the_timers_that_run_a_company_are_found_and_a_neighbours_are_not(tmp_path):
    units = tmp_path / "systemd"
    _write(units / "gtm-dnc-sync.service", "ExecStart=python -m agent.dnc_sync --profile acme\n")
    _write(units / "gtm-dnc-sync.timer", "[Timer]\n")
    _write(units / "gtm-pipeline-beta.service", "ExecStart=python -m agent --profile beta run\n")
    _write(units / "gtm-pipeline-beta.timer", "[Timer]\n")
    _write(units / "gtm-outreach-acme.service", "ExecStart=run\n")  # named for it, no flag
    _write(units / "gtm-outreach-acme.timer", "[Timer]\n")
    _write(units / "gtm-other.service", "ExecStart=python -m agent --profile acme-two\n")
    assert pd.timers_naming("acme", units) == [
        "gtm-dnc-sync.service",
        "gtm-dnc-sync.timer",
        "gtm-outreach-acme.service",
        "gtm-outreach-acme.timer",
    ]
    assert pd.timers_naming("acme", tmp_path / "missing") == []


# ── keeping the spend (§R2): the workers' costs.jsonl outlives the company ──────────────────────


def _cost_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _seed_costs(root: Path, profile: str, *rows: dict) -> None:
    led = Ledgers(Cfg(root), profile)
    for row in rows:
        led.append_cost(row)


def _month_total(root: Path) -> float:
    from gtm_core.ledger_reads import sum_month_costs

    return sum(sum_month_costs(p) for p in root.glob("*/costs.jsonl"))


def test_the_spend_of_a_deleted_company_stays_in_the_workspace_month_total(tree):
    now = datetime.now(UTC).isoformat()
    _seed_costs(
        tree.content,
        "acme",
        {"ts": now, "tool": "tts", "cost_usd": 1.25, "run_id": "run-a"},
        {"ts": now, "tool": "vision", "cost_usd": 0.75},
    )
    _seed_costs(tree.content, "beta", {"ts": now, "tool": "tts", "cost_usd": 4.0})
    before = _month_total(tree.content)
    assert before == pytest.approx(6.0)

    kept = pd.retain_spend("acme", content_root=tree.content)
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)

    assert kept.rows == 2 and kept.copied == 2
    assert not (tree.content / "acme" / "costs.jsonl").exists(), "the company's own ledger is gone"
    assert _month_total(tree.content) == pytest.approx(before), "the cap check still sees the spend"
    kept_rows = _cost_rows(tree.content / "_system" / "costs.jsonl")
    assert [(r["tool"], r["cost_usd"], r["retained_from"]) for r in kept_rows] == [
        ("tts", 1.25, "acme"),
        ("vision", 0.75, "acme"),
    ]
    assert kept_rows[0]["run_id"] == "run-a", "a run's spend stays attributed to the run"


def test_retaining_the_spend_twice_adds_nothing_the_second_time(tree):
    now = datetime.now(UTC).isoformat()
    row = {"ts": now, "tool": "tts", "cost_usd": 2.0}
    _seed_costs(tree.content, "acme", row, row)  # two identical spends are two spends
    first = pd.retain_spend("acme", content_root=tree.content)
    again = pd.retain_spend("acme", content_root=tree.content)
    assert (first.copied, again.copied, again.rows) == (2, 0, 2)
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)  # a third pass
    assert _month_total(tree.content) == pytest.approx(4.0)
    assert len(_cost_rows(tree.content / "_system" / "costs.jsonl")) == 2


def test_a_company_with_no_ledger_needs_no_copy_and_creates_nothing(tree):
    r = pd.retain_spend("acme", content_root=tree.content)
    assert (r.rows, r.copied) == (0, 0)
    assert not (tree.content / "_system" / "costs.jsonl").exists()


def test_remove_files_catches_up_with_a_spend_written_after_the_first_copy(tree):
    now = datetime.now(UTC).isoformat()
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "tts", "cost_usd": 1.0})
    pd.retain_spend("acme", content_root=tree.content)
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "tts", "cost_usd": 2.0})  # a late worker
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert _month_total(tree.content) == pytest.approx(3.0)


def test_a_copy_that_cannot_be_proven_by_re_read_refuses_with_nothing_removed(tree, monkeypatch):
    now = datetime.now(UTC).isoformat()
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "tts", "cost_usd": 1.0})
    monkeypatch.setattr(Ledgers, "_append_jsonl", lambda self, path, record, **k: record)
    with pytest.raises(pd.SpendRetentionFailed, match="not in"):
        pd.retain_spend("acme", content_root=tree.content)
    with pytest.raises(pd.SpendRetentionFailed):
        pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert (tree.content / "acme" / "costs.jsonl").exists()
    assert (tree.profiles / "acme").exists(), "nothing was removed"


def test_a_symlinked_system_folder_refuses_and_writes_nothing_through_it(tree):
    now = datetime.now(UTC).isoformat()
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "tts", "cost_usd": 1.0})
    elsewhere = tree.tmp / "elsewhere"
    elsewhere.mkdir()
    import shutil

    shutil.rmtree(tree.content / "_system")
    (tree.content / "_system").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(pd.SpendRetentionFailed):
        pd.retain_spend("acme", content_root=tree.content)
    assert list(elsewhere.iterdir()) == []


def test_an_unreadable_company_ledger_refuses(tree):
    (tree.content / "acme").mkdir(parents=True, exist_ok=True)
    (tree.content / "acme" / "costs.jsonl").write_bytes(b"\xff\xfe\x00not utf-8\n")
    with pytest.raises(pd.SpendRetentionFailed, match="could not"):
        pd.retain_spend("acme", content_root=tree.content)


def test_retain_spend_refuses_a_reserved_name(tree):
    with pytest.raises(pd.DeleteUnsafe):
        pd.retain_spend("_system", content_root=tree.content)


def test_the_kept_list_says_where_the_spend_stays():
    spend = next(k for k in pd.kept_list("Instantly") if k["what"] == "Spend and usage history")
    assert "total" in spend["why"] and "copied" in spend["why"]


def test_unreadable_spend_lines_are_counted_not_skipped_silently(tree):
    """A torn line (a half-written append) or a line that is no object is never copied, because no total
    reads it. The delete counts them so its outcome can say how many it could not keep."""
    now = datetime.now(UTC).isoformat()
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "tts", "cost_usd": 1.0})
    ledger = tree.content / "acme" / "costs.jsonl"
    torn = '{"ts": "' + now + '", "tool": "vis\n'  # cut off mid-append
    ledger.write_text(ledger.read_text(encoding="utf-8") + torn + "[1, 2]\n\n", encoding="utf-8")
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "vision", "cost_usd": 0.5})

    first = pd.retain_spend("acme", content_root=tree.content)
    again = pd.retain_spend("acme", content_root=tree.content)

    assert (first.rows, first.copied, first.skipped) == (2, 2, 2)
    assert (again.rows, again.copied, again.skipped) == (2, 0, 2), "counted on every pass"
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    assert _month_total(tree.content) == pytest.approx(1.5), (
        "the two readable rows are all there is"
    )


def test_a_clean_ledger_reports_no_unreadable_lines(tree):
    now = datetime.now(UTC).isoformat()
    _seed_costs(tree.content, "acme", {"ts": now, "tool": "tts", "cost_usd": 1.0})
    assert pd.retain_spend("acme", content_root=tree.content).skipped == 0


def test_hosted_a_second_address_for_a_person_another_company_holds_is_kept(hosted):
    """2026-11-05 A1 audit F3: beta already holds the person under one address; acme holds them under
    another. The delete's "proven by re-read" check used to pass on the person match while acme's
    address was never written, so after the delete a check by that address found nothing."""
    person = {"name": "Jo Example", "company_domain": "example.test"}
    sup.record(
        suppression_ledger("beta", hosted.content),
        [
            sup.Suppression(
                email="jo@example.test", reason="dnc-optout", date="2026-01-02", **person
            )
        ],
    )
    pd.retain_optouts("beta", profiles_root=hosted.profiles, content_root=hosted.content)
    sup.record(
        suppression_ledger("acme", hosted.content),
        [
            sup.Suppression(
                email="j.example@example.test", reason="dnc-optout", date="2026-01-02", **person
            )
        ],
    )

    r = pd.retain_optouts("acme", profiles_root=hosted.profiles, content_root=hosted.content)

    assert r.retained == 1
    held = sup.LedgerIndex(sup._workspace_entries(_ws_ledger(hosted)))  # noqa: SLF001
    assert held.match({"email": "j.example@example.test"}) is not None


def test_verify_held_counts_an_address_only_a_person_match_covers_as_missing(tmp_path):
    ledger = tmp_path / "suppression.csv"
    person = {"name": "Jo Example", "company_domain": "example.test"}
    sup.record(ledger, [sup.Suppression(email="jo@example.test", reason="dnc-optout", **person)])
    other = sup.Suppression(email="j.example@example.test", reason="dnc-optout", **person)
    assert pd._verify_held(ledger, [other], workspace=False) == [other]  # noqa: SLF001


def _no_hard_links(*_a, **_k):
    raise PermissionError(1, "Operation not permitted")


def test_without_hard_links_the_same_lock_is_moved_back(tree, monkeypatch):
    """A filesystem without hard links: a file landing mid-rmdir still leaves the caller's own .lock."""
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    lock = tree.content / "acme" / ".lock"
    old_inode = os.stat(lock).st_ino
    real_rmdir = Path.rmdir

    def file_lands_then_rmdir(self: Path) -> None:
        (self / "late.txt").write_text("x")
        real_rmdir(self)

    monkeypatch.setattr(Path, "rmdir", file_lands_then_rmdir)
    monkeypatch.setattr(os, "link", _no_hard_links)
    assert pd.finish("acme", content_root=tree.content) is False
    assert os.stat(lock).st_ino == old_inode
    assert not list(tree.content.glob(".acme*"))


def test_without_hard_links_a_new_lock_is_kept_and_reported(tree, monkeypatch):
    pd.remove_files("acme", profiles_root=tree.profiles, content_root=tree.content)
    lock = tree.content / "acme" / ".lock"
    real_rmdir = Path.rmdir
    created: dict[str, int] = {}

    def new_caller_then_rmdir(self: Path) -> None:
        (self / ".lock").write_text("")
        created["inode"] = os.stat(self / ".lock").st_ino
        real_rmdir(self)

    monkeypatch.setattr(Path, "rmdir", new_caller_then_rmdir)
    monkeypatch.setattr(os, "link", _no_hard_links)
    with pytest.raises(pd.LockConflict):
        pd.finish("acme", content_root=tree.content)
    assert os.stat(lock).st_ino == created["inode"]
    assert not list(tree.content.glob(".acme*"))
