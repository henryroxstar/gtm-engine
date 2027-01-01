"""PRD-075 A1-R13.4-5 (Cut 0b): the C1 workspace opt-out ledger, written at intake.

T29b (no workspace ledger on C2/C3), T50 (intake reaches the workspace ledger), T50b (partial failure,
concurrency, a company that is not live), D5 (the ledger lock waits a bounded time), and T28's workspace
half (``fold --workspace``, the re-runnable reconcile). Every person and company here is fictional.
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import threading
import time
from pathlib import Path

import pytest

from gtm_core import suppression
from gtm_core.paths import _safe_segment, workspace_content_root
from gtm_core.prospect_paths import (
    misplaced_suppression_ledgers,
    suppression_ledger,
    workspace_suppression_ledger,
)
from gtm_core.suppression import Suppression, record, record_optouts

PERSON = {"email": "person@example.test", "name": "Pat Example", "company_domain": "example.test"}
WS = "ws-0001"


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def header(path: Path) -> list[str]:
    with path.open(newline="", encoding="utf-8") as fh:
        return next(csv.reader(fh))


@pytest.fixture
def c1(tmp_path, monkeypatch) -> Path:
    """A hosted (C1) workspace content root with two companies, ``acme`` and ``beta``."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root(WS)
    for slug, brand in (("acme", "Acme Fixture Co"), ("beta", "Beta Fixture Co")):
        prof = root.parent / "profiles" / slug
        prof.mkdir(parents=True)
        (prof / "PROFILE.md").write_text(f"```\nbrand_name: {brand}\n```\n", encoding="utf-8")
        (root / slug).mkdir(parents=True)
    return root


@pytest.fixture
def c2(tmp_path, monkeypatch) -> Path:
    """The single-tenant layout: one content root, not under the workspaces root."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = tmp_path / "content"
    (root / "acme").mkdir(parents=True)
    (root / "beta").mkdir(parents=True)
    return root


# ── 0b.1 / T29b: the path, the reserved slug, and no workspace ledger on C2/C3 ─────────────────────


def test_the_workspace_ledger_path_has_no_default():
    with pytest.raises(TypeError):
        workspace_suppression_ledger()  # type: ignore[call-arg]


def test_the_workspace_ledger_lives_under_the_reserved_folder(tmp_path):
    assert workspace_suppression_ledger(tmp_path) == tmp_path / "_workspace" / "suppression.csv"


def test_workspace_is_a_reserved_slug_everywhere():
    from agent.onboard.slug import _RESERVED_SLUGS, slugify

    assert "_workspace" in _RESERVED_SLUGS
    with pytest.raises(ValueError, match="reserved"):
        slugify("_workspace")
    with pytest.raises(ValueError):
        _safe_segment("_workspace", "profile")
    assert _safe_segment("workspace", "profile") == "workspace"  # control: only the exact name


def test_no_workspace_ledger_on_the_single_tenant_layout(c2):
    record_optouts("acme", c2, [Suppression(reason="dnc-optout", **PERSON)])
    assert not (c2 / "_workspace").exists()
    assert suppression.workspace_ledger_of(c2) is None
    # Each profile's gate reads only its own ledger.
    assert suppression.load_suppression_index("acme", c2).match(PERSON) is not None
    assert suppression.load_suppression_index("beta", c2).match(PERSON) is None


def test_a_laptop_repo_under_a_folder_named_workspaces_is_still_single_tenant(
    tmp_path, monkeypatch
):
    """C3 on a laptop at ``~/workspaces/<repo>/content``: the folder name alone never makes it hosted."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "data" / "workspaces"))
    root = tmp_path / "workspaces" / "gtm-engine" / "content"
    (root / "acme").mkdir(parents=True)
    record_optouts("acme", root, [Suppression(reason="dnc-optout", **PERSON)])
    assert suppression.workspace_ledger_of(root) is None
    assert not (root / "_workspace").exists()
    assert suppression.load_suppression_index("beta", root).match(PERSON) is None


# ── a hosted root is hosted whatever GTM_WORKSPACES_ROOT this process resolves ──────────────────

HOSTED_WS = "8d3f2c1a-4b5e-4f60-9a71-0c2d3e4f5a6b"


def _elsewhere(tmp_path, monkeypatch) -> None:
    """This process resolves another workspaces root than the server that laid the tree out."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "somewhere-else"))


def test_a_hosted_root_with_a_workspace_ledger_is_read_under_a_mismatched_workspaces_root(
    c1, tmp_path, monkeypatch
):
    record_optouts("acme", c1, [Suppression(reason="dnc-optout", **PERSON)])
    _elsewhere(tmp_path, monkeypatch)
    assert suppression.workspace_ledger_of(c1) == workspace_suppression_ledger(c1)
    assert suppression.load_suppression_index("beta", c1).match(PERSON) is not None, (
        "beta's gate lost acme's opt-out because this process resolves another workspaces root"
    )


def test_an_unreadable_workspace_ledger_refuses_under_a_mismatched_workspaces_root(
    c1, tmp_path, monkeypatch
):
    ws = workspace_suppression_ledger(c1)
    ws.parent.mkdir(parents=True)
    ws.write_text("addr;why\nfoo;bar\n", encoding="utf-8")
    _elsewhere(tmp_path, monkeypatch)
    with pytest.raises(suppression.WorkspaceLedgerUnreadable):
        suppression.load_suppression_index("beta", c1)


def test_a_symlinked_workspace_folder_refuses_under_a_mismatched_workspaces_root(
    c1, tmp_path, monkeypatch
):
    target = tmp_path / "planted"
    target.mkdir()
    (c1 / "_workspace").symlink_to(target, target_is_directory=True)
    _elsewhere(tmp_path, monkeypatch)
    with pytest.raises(suppression.WorkspaceLedgerUnsafe):
        suppression.load_suppression_index("beta", c1)


def test_a_fresh_hosted_root_is_known_by_its_shape_so_the_first_opt_out_goes_workspace_wide(
    tmp_path, monkeypatch
):
    """No ``_workspace/`` yet, and this process resolves another workspaces root: the
    ``…/workspaces/<uuid>/content`` shape still says hosted, so intake writes the workspace ledger."""
    root = tmp_path / "data" / "workspaces" / HOSTED_WS / "content"
    for slug in ("acme", "beta"):
        (root / slug).mkdir(parents=True)
    _elsewhere(tmp_path, monkeypatch)
    record_optouts("acme", root, [Suppression(reason="dnc-optout", **PERSON)], from_company="A")
    assert [r["email"] for r in rows(workspace_suppression_ledger(root))] == [PERSON["email"]]
    assert suppression.load_suppression_index("beta", root).match(PERSON) is not None


# ── 0b.2 / T50: intake reaches the workspace ledger ──────────────────────────────────────────────


def test_an_opt_out_lands_in_both_ledgers_in_one_call(c1):
    record_optouts("acme", c1, [Suppression(reason="dnc-optout", note="private note", **PERSON)])

    company = rows(suppression_ledger("acme", c1))
    assert [r["reason"] for r in company] == ["dnc-optout"]
    ws = workspace_suppression_ledger(c1)
    assert header(ws) == list(suppression.WORKSPACE_COLUMNS)
    assert header(ws) == ["email", "name", "company_domain", "reason", "date", "from_company"]
    (row,) = rows(ws)
    assert row["email"] == "person@example.test" and row["reason"] == "dnc-optout"
    assert row["from_company"] == "Acme Fixture Co"
    assert row["date"], "a workspace row is always dated"
    assert "note" not in row, "the workspace row carries the match keys only"


def test_a_company_scoped_row_stays_with_its_company(c1):
    record_optouts(
        "acme",
        c1,
        [Suppression(email="", company_domain="rival.example.test", reason="competitor")],
    )
    assert [r["reason"] for r in rows(suppression_ledger("acme", c1))] == ["competitor"]
    assert not workspace_suppression_ledger(c1).exists()


def test_an_unknown_reason_goes_workspace_wide(c1):
    second = dict(PERSON, email="second.person@example.test", name="Sam Second")
    record_optouts("acme", c1, [Suppression(reason="unsubscribe-request", **second)])
    assert [r["reason"] for r in rows(workspace_suppression_ledger(c1))] == ["unsubscribe-request"]


def test_the_company_scoped_set_is_closed_and_names_the_prd_reasons():
    assert {
        "competitor",
        "customer",
        "partner",
        "eval-disqualified",
        "eval-wrong-person",
        "role-mismatch",
    } <= suppression.COMPANY_SCOPED_REASONS
    from gtm_core.outreach_model import BOOKKEEPING_REASONS

    assert BOOKKEEPING_REASONS <= suppression.COMPANY_SCOPED_REASONS
    assert "dnc-optout" not in suppression.COMPANY_SCOPED_REASONS
    assert suppression.is_workspace_wide("dnc-optout")
    assert suppression.is_workspace_wide("anything-nobody-named")
    assert not suppression.is_workspace_wide("competitor")


def test_record_with_an_explicit_workspace_ledger_needs_no_environment(tmp_path, monkeypatch):
    """The workspace root is passed, never inferred: ``record`` writes where it is told, on any layout."""
    monkeypatch.delenv("GTM_WORKSPACES_ROOT", raising=False)
    company, ws = tmp_path / "c" / "suppression.csv", tmp_path / "w" / "suppression.csv"
    record(company, [Suppression(reason="dnc-optout", **PERSON)], workspace=ws, from_company="Acme")
    assert rows(ws)[0]["from_company"] == "Acme"


# ── T50b: partial failure, concurrency, a company that is not live ──────────────────────────────


def test_a_failed_workspace_write_raises_and_a_retry_repairs_it(c1, monkeypatch, caplog):
    real = suppression._record_into

    def fail_on_workspace(path, entries, columns, lock_timeout):
        if "_workspace" in path.parts:
            raise OSError("disk full")
        return real(path, entries, columns, lock_timeout)

    monkeypatch.setattr("gtm_core.suppression.writer._record_into", fail_on_workspace)
    with caplog.at_level(logging.WARNING, logger="gtm_core.suppression"):
        with pytest.raises(OSError, match="disk full"):
            record_optouts("acme", c1, [Suppression(reason="dnc-optout", **PERSON)])
    assert any("suppression_write_failed" in r.getMessage() for r in caplog.records)
    assert not workspace_suppression_ledger(c1).exists()

    monkeypatch.setattr("gtm_core.suppression.writer._record_into", real)
    record_optouts("acme", c1, [Suppression(reason="dnc-optout", **PERSON)])
    assert len(rows(suppression_ledger("acme", c1))) == 1, "the retry does not duplicate"
    assert len(rows(workspace_suppression_ledger(c1))) == 1, "the retry adds the missing row"


def test_concurrent_intake_from_two_companies_lands_under_one_header(c1):
    people = [
        ("acme" if i % 2 else "beta", dict(PERSON, email=f"p{i}@example.test", name=f"P {i}"))
        for i in range(20)
    ]
    threads = [
        threading.Thread(
            target=record_optouts, args=(slug, c1, [Suppression(reason="dnc-optout", **p)])
        )
        for slug, p in people
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    held = rows(workspace_suppression_ledger(c1))
    assert sorted(r["email"] for r in held) == sorted(p["email"] for _, p in people)
    assert workspace_suppression_ledger(c1).read_text().count("from_company") == 1
    assert {r["from_company"] for r in held} == {"Acme Fixture Co", "Beta Fixture Co"}


def test_a_company_that_is_not_live_records_to_the_workspace_ledger_only(c1):
    from types import SimpleNamespace

    from agent.ledgers import Ledgers

    system = Ledgers(SimpleNamespace(content_root=c1), "_system")
    record_optouts(
        "acme",
        c1,
        [Suppression(reason="dnc-optout", **PERSON)],
        company_live=False,
        history=system.append_history,
    )
    assert not suppression_ledger("acme", c1).exists()
    assert [r["email"] for r in rows(workspace_suppression_ledger(c1))] == [PERSON["email"]]
    with pytest.raises(ValueError, match="history writer"):
        record_optouts("acme", c1, [Suppression(reason="dnc-optout", **PERSON)], company_live=False)
    events = list(system.iter_history())
    (event,) = [e for e in events if e.get("event") == "optout_recorded_workspace_only"]
    assert event["profile"] == "acme" and event["rows"] == 1
    assert PERSON["email"] not in json.dumps(event), "the history event carries no personal data"


def test_not_live_without_a_workspace_ledger_refuses(c2):
    with pytest.raises(ValueError, match="workspace"):
        record_optouts(
            "acme",
            c2,
            [Suppression(reason="dnc-optout", **PERSON)],
            company_live=False,
            history=lambda _e: None,
        )


# ── D5: the ledger lock waits a bounded time, then raises ────────────────────────────────────────


@pytest.fixture
def stuck_holder(tmp_path):
    """Another writer holding the ledger lock and never letting go (released at teardown)."""
    import fcntl

    ledger = tmp_path / "suppression.csv"
    fh = (tmp_path / suppression.LOCK_NAME).open("a")
    fcntl.flock(fh, fcntl.LOCK_EX)
    yield ledger
    fcntl.flock(fh, fcntl.LOCK_UN)
    fh.close()


def test_a_stuck_holder_makes_record_raise_within_the_bound(stuck_holder):
    started = time.monotonic()
    with pytest.raises(suppression.LedgerLockTimeout, match="nothing was written"):
        record(stuck_holder, [Suppression(reason="dnc-optout", **PERSON)], lock_timeout=0.3)
    assert time.monotonic() - started < 2.0
    assert not stuck_holder.exists()
    assert issubclass(suppression.LedgerLockTimeout, TimeoutError)


def test_the_default_wait_is_bounded():
    assert 0 < suppression.LOCK_WAIT_SECONDS <= 60


def test_a_stuck_holder_does_not_starve_the_thread_executor(stuck_holder):
    """Many intake calls in ``asyncio.to_thread`` against a stuck lock all give their thread back."""

    async def go():
        stuck = [
            asyncio.to_thread(
                record, stuck_holder, [Suppression(reason="dnc-optout", **PERSON)], lock_timeout=0.3
            )
            for _ in range(64)
        ]
        results = await asyncio.wait_for(asyncio.gather(*stuck, return_exceptions=True), timeout=30)
        after = await asyncio.wait_for(asyncio.to_thread(lambda: "free"), timeout=5)
        return results, after

    results, after = asyncio.run(go())
    assert all(isinstance(r, suppression.LedgerLockTimeout) for r in results)
    assert after == "free"


# ── 0b.4 / T28 (workspace half): fold --workspace, the re-runnable reconcile ──────────────────────


def _seed(path: Path, entries: list[Suppression]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=suppression.COLUMNS, extrasaction="ignore")
        w.writeheader()
        for e in entries:
            w.writerow(suppression._row_of(e))


def test_fold_workspace_copies_only_workspace_wide_rows_and_is_re_runnable(c1):
    _seed(
        suppression_ledger("acme", c1),
        [
            Suppression(reason="dnc-optout", **PERSON),
            Suppression(email="", company_domain="rival.example.test", reason="competitor"),
            Suppression(email="unknown@example.test", reason="unsubscribe-request"),
        ],
    )
    _seed(
        suppression_ledger("beta", c1), [Suppression(email="b@example.test", reason="dnc-optout")]
    )
    # D12: an opt-out still sitting in an old spelling of acme's ledger is reconciled too.
    (old,) = misplaced_suppression_ledgers("acme", c1)
    _seed(old, [Suppression(email="old@example.test", reason="dnc-optout")])

    first = suppression.fold_workspace(c1)
    held = rows(workspace_suppression_ledger(c1))
    assert sorted(r["email"] for r in held) == [
        "b@example.test",
        "old@example.test",
        "person@example.test",
        "unknown@example.test",
    ]
    assert "rival.example.test" not in workspace_suppression_ledger(c1).read_text()
    assert {r["from_company"] for r in held} == {"Acme Fixture Co", "Beta Fixture Co"}
    assert first.added == 4 and first.companies == 2
    # A1 remediation Task 26: the reconcile folds the old spelling into acme's own ledger first, so the old
    # file is gone and acme's ledger holds its row.
    assert not old.exists()
    assert "old@example.test" in suppression_ledger("acme", c1).read_text()

    second = suppression.fold_workspace(c1)
    assert second.added == 0
    assert len(rows(workspace_suppression_ledger(c1))) == 4


def test_a_row_added_later_without_record_is_copied_next_run_and_reported(c1, caplog):
    suppression.fold_workspace(c1)
    path = suppression_ledger("acme", c1)
    _seed(path, [Suppression(email="late@example.test", reason="dnc-optout")])
    with caplog.at_level(logging.WARNING, logger="gtm_core.suppression"):
        result = suppression.fold_workspace(c1)
    assert result.added == 1
    assert any("workspace_rows_added" in r.getMessage() for r in caplog.records)


def test_fold_workspace_refuses_a_root_that_is_not_a_workspace(c2):
    with pytest.raises(ValueError, match="not a hosted workspace"):
        suppression.fold_workspace(c2)


def test_an_unreadable_company_ledger_is_reported_and_the_others_still_fold(c1):
    bad = suppression_ledger("acme", c1)
    bad.parent.mkdir(parents=True)
    bad.write_text("who;why\nx;y\n", encoding="utf-8")
    _seed(
        suppression_ledger("beta", c1), [Suppression(email="b@example.test", reason="dnc-optout")]
    )
    result = suppression.fold_workspace(c1)
    assert result.added == 1
    assert [f for f in result.failed if "acme" in f], result.failed


def test_the_fold_workspace_cli_prints_a_structured_report(c1, capsys):
    _seed(suppression_ledger("acme", c1), [Suppression(reason="dnc-optout", **PERSON)])
    assert suppression.main(["fold", "--workspace", str(c1)]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    report = json.loads(out[-1])
    assert report["event"] == "suppression_fold_workspace" and report["rows_added"] == 1
    # It replaces neither --profile/--content-root for a company fold, nor needs them.
    assert suppression.main(["fold", "--workspace", str(c1)]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["rows_added"] == 0


def test_fold_workspace_over_every_workspace_reports_per_workspace(c1, tmp_path):
    _seed(suppression_ledger("acme", c1), [Suppression(reason="dnc-optout", **PERSON)])
    reports = suppression.fold_all_workspaces(tmp_path / "workspaces")
    assert [(r["workspace"], r["rows_added"]) for r in reports] == [(WS, 1)]


# ── telemetry: the reconcile says when something unusual happened ──────────────────────────────


def test_a_company_fold_that_removes_files_and_adds_nothing_is_reported(c2, caplog):
    _seed(suppression_ledger("acme", c2), [Suppression(reason="dnc-optout", **PERSON)])
    (old,) = misplaced_suppression_ledgers("acme", c2)
    _seed(old, [Suppression(reason="dnc-optout", **PERSON)])
    with caplog.at_level(logging.WARNING, logger="gtm_core.suppression"):
        result = suppression.fold("acme", c2)
    assert (result.removed, result.added) == (1, 0)
    assert any("fold_removed_without_rows" in r.getMessage() for r in caplog.records)


def test_a_merge_that_upgrades_rows_is_reported(tmp_path, caplog):
    src, dest = tmp_path / "src.csv", tmp_path / "dest.csv"
    _seed(dest, [Suppression(reason="eval-disqualified", **PERSON)])
    _seed(src, [Suppression(reason="dnc-optout", **PERSON)])
    with caplog.at_level(logging.WARNING, logger="gtm_core.suppression"):
        assert suppression.main(["merge", "--from", str(src), "--into", str(dest)]) == 0
    assert any("merge_upgraded_rows" in r.getMessage() for r in caplog.records)


def test_the_backend_startup_runs_the_workspace_reconcile_and_reports(c1, monkeypatch, caplog):
    """A1-R16: the startup reconcile runs ``fold_workspace`` for every workspace, on one worker, and
    logs the rows it had to add. Reporting only."""
    from contextlib import asynccontextmanager

    try:
        from backend import main
    except ImportError:  # the OSS carve ships no backend
        pytest.skip("needs the backend package")

    @asynccontextmanager
    async def one_worker(_pool, _key):
        yield True

    monkeypatch.setattr(main, "advisory_try_singleton", one_worker)
    _seed(suppression_ledger("acme", c1), [Suppression(reason="dnc-optout", **PERSON)])
    with caplog.at_level(logging.WARNING):
        reports = asyncio.run(main._reconcile_workspace_optouts(object()))
    assert [(r["workspace"], r["rows_added"]) for r in reports] == [(WS, 1)]
    assert any("workspace opt-out reconcile" in r.getMessage() for r in caplog.records)
    assert len(rows(workspace_suppression_ledger(c1))) == 1


def test_the_startup_reconcile_skips_when_another_worker_holds_the_lock(c1, monkeypatch):
    """A second worker does not wait behind the first one's reconcile: it skips (try-lock)."""
    from contextlib import asynccontextmanager

    try:
        from backend import main
    except ImportError:  # the OSS carve ships no backend
        pytest.skip("needs the backend package")

    @asynccontextmanager
    async def held_elsewhere(_pool, _key):
        yield False

    monkeypatch.setattr(main, "advisory_try_singleton", held_elsewhere)
    _seed(suppression_ledger("acme", c1), [Suppression(reason="dnc-optout", **PERSON)])
    assert asyncio.run(main._reconcile_workspace_optouts(object())) == []
    assert not workspace_suppression_ledger(c1).exists()


# --- PRD-075 A1 remediation, Task 23 (red team F5): a hosted content root reached through a link is still
# hosted. Before: the root was decided on its RESOLVED name only, so a `content` link whose target is not
# named `content` read as C2/C3, the workspace ledger was skipped, and another company's opt-out was missed.

_WS_UUID = "11111111-1111-1111-1111-111111111111"
_WIDE_ROW = (
    "email,name,company_domain,reason,date,from_company\nz@example.test,,,dnc-optout,2026-01-01,B\n"
)


@pytest.fixture
def other_process(tmp_path, monkeypatch):
    """This process's GTM_WORKSPACES_ROOT points somewhere else, as a CLI on the host might."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "not-the-server-root"))


def test_a_hosted_root_reached_through_a_symlink_still_reads_the_workspace_ledger(
    tmp_path, other_process
):
    ws = tmp_path / "data" / "workspaces" / _WS_UUID
    real = tmp_path / "elsewhere"
    (real / "_workspace").mkdir(parents=True)
    (real / "_workspace" / "suppression.csv").write_text(_WIDE_ROW)
    ws.mkdir(parents=True)
    (ws / "content").symlink_to(real)
    (real / "acme" / "prospects" / "sequences" / ".pool").mkdir(parents=True)
    idx = suppression.load_suppression_index("acme", ws / "content")
    assert idx.match({"email": "z@example.test"}) is not None


def test_a_fresh_hosted_root_reached_through_a_symlink_is_hosted_by_its_shape(
    tmp_path, other_process
):
    """No ``_workspace`` yet (no opt-out recorded): the unresolved ``workspaces/<uuid>/content`` shape decides."""
    ws = tmp_path / "data" / "workspaces" / _WS_UUID
    real = tmp_path / "elsewhere"
    (real / "acme").mkdir(parents=True)
    ws.mkdir(parents=True)
    (ws / "content").symlink_to(real)
    assert suppression.workspace_ledger_of(ws / "content") is not None


def test_a_hosted_root_spelled_with_a_trailing_dotdot_is_hosted(tmp_path, other_process):
    root = tmp_path / "data" / "workspaces" / _WS_UUID / "content"
    (root / "_workspace").mkdir(parents=True)
    (root / "_workspace" / "suppression.csv").write_text(_WIDE_ROW)
    (root / "acme" / "prospects" / "sequences" / ".pool").mkdir(parents=True)
    idx = suppression.load_suppression_index("acme", Path(str(root) + "/acme/.."))
    assert idx.match({"email": "z@example.test"}) is not None


def test_a_laptop_root_reached_through_a_symlink_stays_single_tenant(tmp_path, other_process):
    """Control: a C2/C3 root (no marker, no UUID workspace shape) behind a link is still not hosted."""
    real = tmp_path / "elsewhere"
    (real / "acme").mkdir(parents=True)
    link = tmp_path / "workspaces" / "my-repo" / "content"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    assert suppression.workspace_ledger_of(link) is None


# --- PRD-075 A1 remediation, Task 24 (audit 7a, D-A): free-text opt-out PHRASES go workspace-wide.
# Whole-word, hyphen-joined phrase matching only: a bare prefix stem (`opt`, `remov`, `stop`) would also
# catch a fit judgment such as "not an optimal fit" and spread it to every company.


@pytest.mark.parametrize(
    "reason",
    [
        "opted out",
        "opted-out of emails",
        "asked to be removed",
        "please remove me",
        "remove me from the list",
        "do not email",
        "stop emailing me",
        "GDPR erasure request",
        "requested no further contact",
        "no more emails",
    ],
)
def test_a_free_text_opt_out_phrase_goes_workspace_wide(reason):
    assert suppression.is_workspace_wide(reason)


@pytest.mark.parametrize(
    "reason",
    [
        "not an optimal fit",
        "option b preferred",
        "removed: wrong vertical",
        "stopped responding",
        "eval disqualified by founder",
        "competitor of ours",
    ],
)
def test_a_free_text_judgment_stays_with_its_company(reason):
    assert not suppression.is_workspace_wide(reason)


# --- PRD-075 A1 remediation, Task 26 (audit 7d): the workspace reconcile folds each company's old spellings
# first. Before: it read company files only, so a `competitor` row in an old-spelling file never reached the
# company's own ledger and the old file stayed behind.

_OLD_LEDGER = (
    "email,reason,date,note\n"
    "rival@rival.example.test,competitor,2026-01-01,api\n"
    "stop@example.test,dnc-optout,2026-01-01,api\n"
)


def _plant_old_ledger(root: Path, profile: str) -> Path:
    (old,) = misplaced_suppression_ledgers(profile, root)
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text(_OLD_LEDGER, encoding="utf-8")
    return old


def test_the_workspace_reconcile_folds_a_companys_old_spellings_first(c1):
    old = _plant_old_ledger(c1, "acme")
    seen = lambda p, e: suppression.load_suppression_index(p, c1).match({"email": e}) is not None  # noqa: E731
    assert not seen(
        "acme", "rival@rival.example.test"
    )  # before: the old file is not read by a gate

    events: list[dict] = []
    result = suppression.fold_workspace(c1, history=events.append)

    assert not result.failed
    assert not old.exists(), "the old-spelling file was left behind"
    assert seen("acme", "rival@rival.example.test"), "the company exclusion did not reach acme"
    assert seen("acme", "stop@example.test")
    assert seen("beta", "stop@example.test"), "the opt-out did not reach the sibling company"
    assert not seen("beta", "rival@rival.example.test"), "a company exclusion leaked workspace-wide"
    assert {r["email"] for r in rows(workspace_suppression_ledger(c1))} == {"stop@example.test"}
    assert {r["email"]: r["reason"] for r in rows(suppression_ledger("acme", c1))} == {
        "rival@rival.example.test": "competitor",
        "stop@example.test": "dnc-optout",
    }


def test_the_workspace_reconcile_writes_one_slugs_and_counts_only_event(c1):
    _plant_old_ledger(c1, "acme")
    events: list[dict] = []
    suppression.fold_workspace(c1, history=events.append)
    (event,) = events
    assert event["event"] == "suppression.folded"
    assert event["folded"] == {"acme": 1}
    assert "example.test" not in json.dumps(event), "the event carries an address"
    assert "rival" not in json.dumps(event)

    events.clear()
    suppression.fold_workspace(c1, history=events.append)
    assert events == [], "nothing was folded the second time, so nothing is reported"


def test_the_fold_snapshot_is_owner_only(c1):
    _plant_old_ledger(c1, "acme")
    suppression.fold_workspace(c1)
    snaps = list(
        (suppression_ledger("acme", c1).parent / ".snapshots").glob("suppression-folded-*")
    )
    assert snaps, "the fold kept no snapshot"
    assert {s.stat().st_mode & 0o777 for s in snaps} == {0o600}


def test_the_migrate_snapshot_is_owner_only(tmp_path):
    ledger = tmp_path / "suppression.csv"
    record(ledger, [Suppression(reason="dnc-optout", **PERSON)])
    source = tmp_path / "pool.csv"
    source.write_text(
        "email,first,last,company_domain\nperson@example.test,Pat,Example,example.test\n"
    )
    suppression.migrate(ledger, source)
    snaps = list((tmp_path / ".snapshots").glob("suppression-*"))
    assert snaps and {s.stat().st_mode & 0o777 for s in snaps} == {0o600}


def test_the_boot_reconcile_writes_the_event_to_the_workspace_system_history(c1):
    """`fold_all_workspaces` takes a history factory; the real one writes the workspace's `_system` history."""
    from agent.dnc_ledger_repair import system_history_for

    _plant_old_ledger(c1, "acme")
    reports = suppression.fold_all_workspaces(c1.parent.parent, history_for=system_history_for)
    assert reports and not reports[0]["failed"]
    lines = (c1 / "_system" / "history.jsonl").read_text().splitlines()
    (event,) = [json.loads(x) for x in lines if '"suppression.folded"' in x]
    assert event["folded"] == {"acme": 1}
    assert not (c1 / "_system" / "prospects").exists()
