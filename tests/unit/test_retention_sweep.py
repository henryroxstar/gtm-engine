"""The retention sweep's POLICY: manual, report-first, campaign-aware, exclusion-preserving.

The sweep was wired into the routine ``consolidate`` command and ran unconditionally, silently,
with its result discarded. The product owner's decision replaces that: nothing is purged while a
customer campaign is unfinished, and purging is something an operator asks for — never a side
effect. These tests pin that policy; ``tests/test_retention_sweep.py`` pins the CSV mechanics.

Every fixture is fictional and lives under ``tmp_path``. The clock is injected (``now=``) so no
assertion depends on the day the suite runs.
"""

from __future__ import annotations

import gzip
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gtm_core.locks import LockBusy, profile_lock
from gtm_core.retention_sweep import UnfinishedCampaignRefusal, main, sweep_stale_pii

PROFILE = "test-tenant"
NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)


def _age(path: Path, days: float) -> None:
    stamp = NOW.timestamp() - days * 86400
    os.utime(path, (stamp, stamp), follow_symlinks=False)


def _aged_account_file(root: Path, slug: str, days: float = 70, name: str = "dossier.md") -> Path:
    folder = root / PROFILE / "accounts" / slug
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("# Dossier\nSensitive PII notes\n", encoding="utf-8")
    _age(path, days)
    return path


def _aged_export(
    root: Path, name: str = "prospects-20260801-hubspot.csv", days: float = 10
) -> Path:
    folder = root / PROFILE / "prospects"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("first,last,email\nAvery,Quill,avery.quill@northwind.example\n", "utf-8")
    _age(path, days)
    return path


def _ledger(root: Path, items: list[dict]) -> Path:
    path = root / PROFILE / "prospects" / "latest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"kind": "prospects", "profile": PROFILE, "items": items}), encoding="utf-8"
    )
    return path


def _campaign(root: Path, slug: str, status: str, extra: str = "") -> Path:
    folder = root / PROFILE / "plans" / "campaigns"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{slug}.campaign.toml"
    path.write_text(f'slug = "{slug}"\nstatus = "{status}"\n{extra}', encoding="utf-8")
    return path


def _tree(root: Path) -> dict[str, bytes]:
    """Every file under the profile, by relative path — the "nothing was written" oracle."""
    base = root / PROFILE
    return {
        str(p.relative_to(base)): p.read_bytes()
        for p in sorted(base.rglob("*"))
        if p.is_file() and not p.is_symlink()
    }


# --------------------------------------------------------------------------- report first


def test_the_default_is_a_plan_that_writes_nothing(tmp_path: Path) -> None:
    dossier = _aged_account_file(tmp_path, "northwind-robotics")
    export = _aged_export(tmp_path)
    _ledger(
        tmp_path, [{"id": "old", "company": "Old Co", "status": "new", "added_at": "2026-06-01"}]
    )
    before = _tree(tmp_path)

    res = sweep_stale_pii(PROFILE, content_root=tmp_path, include_ledger=True, now=NOW)

    assert res.applied is False
    assert res.archived == [export]
    assert res.archived_dossiers == [dossier]
    assert res.purged_accounts == ["Old Co"]
    assert _tree(tmp_path) == before, "a plan must not create, change or remove any file"


def test_apply_archives_aged_account_files(tmp_path: Path) -> None:
    dossier = _aged_account_file(tmp_path, "northwind-robotics")

    res = sweep_stale_pii(PROFILE, dossier_ttl_days=60, apply=True, content_root=tmp_path, now=NOW)

    assert res.applied is True
    assert len(res.archived_dossiers) == 1
    assert not dossier.exists()
    assert not dossier.parent.exists(), "an emptied account folder is pruned"
    archived = list(
        (tmp_path / PROFILE / "prospects" / ".archive" / "accounts" / "northwind-robotics").glob(
            "*.gz"
        )
    )
    assert len(archived) == 1
    with gzip.open(archived[0], "rt", encoding="utf-8") as fh:
        assert "Sensitive PII notes" in fh.read()


def test_apply_preserves_fresh_account_files(tmp_path: Path) -> None:
    dossier = _aged_account_file(tmp_path, "tailspin-health", days=5)

    res = sweep_stale_pii(PROFILE, dossier_ttl_days=60, apply=True, content_root=tmp_path, now=NOW)

    assert res.archived_dossiers == []
    assert dossier.exists()


# --------------------------------------------------------------------------- campaign-aware
# What counts as FINISHED — draft, paused, blank, unknown, no manifest — is pinned in
# tests/unit/test_retention_campaign_gate.py. These are the sweep's side of that gate.


def test_apply_is_refused_while_a_campaign_is_unfinished(tmp_path: Path) -> None:
    _aged_account_file(tmp_path, "northwind-robotics")
    _aged_export(tmp_path)
    _campaign(tmp_path, "autumn-outbound", "active")
    _campaign(tmp_path, "spring-outbound", "closed")
    before = _tree(tmp_path)

    with pytest.raises(UnfinishedCampaignRefusal) as exc:
        sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert exc.value.slugs == ("autumn-outbound",)
    assert _tree(tmp_path) == before, "a refusal writes nothing — not an archive, not a lock"


def test_an_unfinished_campaign_does_not_block_the_plan(tmp_path: Path) -> None:
    export = _aged_export(tmp_path)
    _campaign(tmp_path, "autumn-outbound", "draft")

    res = sweep_stale_pii(PROFILE, content_root=tmp_path, now=NOW)

    assert res.archived == [export]
    assert [c.label for c in res.campaigns.unfinished] == ["autumn-outbound (status: draft)"]


def test_apply_proceeds_once_every_campaign_is_closed(tmp_path: Path) -> None:
    export = _aged_export(tmp_path)
    _campaign(tmp_path, "spring-outbound", "closed")

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert len(res.archived) == 1
    assert not export.exists()


def test_a_manifest_that_cannot_be_read_counts_as_unfinished(tmp_path: Path) -> None:
    """The manifest loader skips a malformed file, which for a purge gate would fail OPEN: a
    typo in the one running campaign's manifest would make it invisible and permit the purge.
    A finished sibling beside it must not rescue it either."""
    export = _aged_export(tmp_path)
    _campaign(tmp_path, "spring-outbound", "closed")
    folder = tmp_path / PROFILE / "plans" / "campaigns"
    (folder / "autumn-outbound.campaign.toml").write_text('slug = "autumn-outbound\n', "utf-8")

    with pytest.raises(UnfinishedCampaignRefusal) as exc:
        sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert "autumn-outbound.campaign.toml" in str(exc.value)
    assert export.exists()


def test_a_roster_export_named_by_any_campaign_is_never_archived(tmp_path: Path) -> None:
    """Finished as well as running: a closed campaign's roster is what its status page is built
    from, and `--force` is a statement about staging files, not about a campaign's record."""
    roster = _aged_export(tmp_path, "prospects-20260801-hubspot.csv")
    other = _aged_export(tmp_path, "prospects-20260715-hubspot.csv")
    _campaign(
        tmp_path, "spring-outbound", "closed", 'roster_globs = ["prospects-20260801-*.csv"]\n'
    )

    res = sweep_stale_pii(PROFILE, apply=True, force=True, content_root=tmp_path, now=NOW)

    assert roster.exists()
    assert not other.exists()
    assert [(p, "spring-outbound" in why) for p, why in res.guarded] == [(roster, True)]


# --------------------------------------------------------------------------- the ledger


def _old(status: str, company: str) -> dict:
    return {"id": company.lower().replace(" ", "-"), "company": company, "status": status,
            "added_at": "2025-01-01T00:00:00Z"}  # fmt: skip


def test_the_ledger_is_not_examined_unless_asked(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, [_old("new", "Old Co")])
    before = ledger.read_bytes()

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert res.purged_accounts == []
    assert ledger.read_bytes() == before
    assert not (ledger.parent / ".snapshots").exists()


def test_an_exclusion_row_survives_apply_include_ledger(tmp_path: Path) -> None:
    """A retired or replied row is the ONLY home of an account-level exclusion. Deleting it does
    not forget the account — it re-admits it, on the next run, as a brand-new prospect."""
    ledger = _ledger(
        tmp_path,
        [
            _old("do-not-contact", "Contoso Freight"),
            _old("disqualified", "Fabrikam Staffing"),
            _old("closed-lost", "Tailspin Health"),
            _old("replied", "Northwind Robotics"),
            _old("customer", "Wingtip Logistics"),
            _old("new", "Old Co"),
        ],
    )

    res = sweep_stale_pii(PROFILE, apply=True, include_ledger=True, content_root=tmp_path, now=NOW)

    assert res.purged_accounts == ["Old Co"]
    kept = {it["company"]: it["status"] for it in json.loads(ledger.read_text("utf-8"))["items"]}
    assert kept == {
        "Contoso Freight": "do-not-contact",
        "Fabrikam Staffing": "disqualified",
        "Tailspin Health": "closed-lost",
        "Northwind Robotics": "replied",
        "Wingtip Logistics": "customer",
    }
    assert len(list((ledger.parent / ".snapshots").glob("latest-*.json"))) == 1


def test_a_rows_age_comes_only_from_the_date_the_code_maintains(tmp_path: Path) -> None:
    """`signal_observed` dates the NEWS, and the skill admits a 210-day-old signal on the day it
    is found; the file's mtime dates the last write to ANY row. Neither is this row's age."""
    ledger = _ledger(
        tmp_path,
        [
            {"id": "a", "company": "Fresh Row Old Signal", "status": "new",
             "added_at": "2026-09-18T12:00:00Z", "signal_observed": "2026-02-01"},
            {"id": "b", "company": "No Maintained Date", "status": "new",
             "signal_observed": "2026-02-01", "last_touched": "2026-02-01"},
            {"id": "c", "company": "Unparseable Date", "status": "new", "added_at": "last spring"},
        ],
    )  # fmt: skip
    _age(ledger, 400)
    before = ledger.read_bytes()

    res = sweep_stale_pii(PROFILE, apply=True, include_ledger=True, content_root=tmp_path, now=NOW)

    assert res.purged_accounts == []
    assert res.undatable == ["No Maintained Date", "Unparseable Date"]
    assert ledger.read_bytes() == before


# --------------------------------------------------------------------------- account files


def test_an_engaged_accounts_files_are_not_archived(tmp_path: Path) -> None:
    engaged = _aged_account_file(tmp_path, "northwind-robotics")
    idle = _aged_account_file(tmp_path, "old-co")
    _ledger(
        tmp_path,
        [
            {"id": "northwind-robotics", "company": "Northwind Robotics", "status": "meeting"},
            {"id": "old-co", "company": "Old Co", "status": "new"},
        ],
    )

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert engaged.exists()
    assert not idle.exists()
    assert [p for p, why in res.guarded if "meeting" in why] == [engaged.parent]


def test_a_symlinked_account_folder_is_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    victim = outside / "notes.md"
    victim.write_text("not this tenant's file\n", encoding="utf-8")
    _age(victim, 400)
    accounts = tmp_path / PROFILE / "accounts"
    accounts.mkdir(parents=True)
    (accounts / "contoso-freight").symlink_to(outside, target_is_directory=True)

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert victim.exists()
    assert res.archived_dossiers == []
    assert (accounts / "contoso-freight").is_symlink(), "the link itself is left alone too"
    assert any("symlink" in why for _, why in res.skipped)
    assert not (tmp_path / PROFILE / "prospects" / ".archive").exists()


def test_a_symlinked_file_is_not_followed(tmp_path: Path) -> None:
    victim = tmp_path / "elsewhere.csv"
    victim.write_text("email\navery.quill@northwind.example\n", encoding="utf-8")
    _age(victim, 400)
    prospects = tmp_path / PROFILE / "prospects"
    prospects.mkdir(parents=True)
    link = prospects / "prospects-20260801-hubspot.csv"
    link.symlink_to(victim)
    _age(link, 400)  # the LINK must be stale too, or "fresh" skips it and this proves nothing

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert victim.exists() and link.is_symlink()
    assert res.archived == []
    assert not (prospects / ".archive").exists(), "the target's bytes were not copied either"


def test_an_archive_folder_linked_outside_the_tenant_receives_nothing(tmp_path: Path) -> None:
    """The write side of the same rule: the gzip copy is cleartext PII, so where it LANDS is
    confined too — and a file that could not be archived safely is never deleted."""
    export = _aged_export(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (tmp_path / PROFILE / "prospects" / ".archive").symlink_to(outside, target_is_directory=True)

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert export.exists()
    assert list(outside.iterdir()) == []
    assert [p for p, _ in res.errors] == [export]


def test_an_unreadable_ledger_moves_no_account_file(tmp_path: Path) -> None:
    """With no readable ledger, "which accounts are in a live relationship" has no answer — and
    the old answer to a question with no answer was "none of them, archive everything"."""
    dossier = _aged_account_file(tmp_path, "northwind-robotics")
    ledger = tmp_path / PROFILE / "prospects" / "latest.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("{not json", encoding="utf-8")

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert dossier.exists()
    assert [p for p, _ in res.errors] == [ledger]


def test_apply_does_not_run_beside_another_writer(tmp_path: Path) -> None:
    export = _aged_export(tmp_path)

    with profile_lock(tmp_path, PROFILE), pytest.raises(LockBusy):
        sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert export.exists()


# --------------------------------------------------------------------------- the CLI


def test_cli_without_flags_prints_a_plan_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    export = _aged_export(tmp_path)
    dossier = _aged_account_file(tmp_path, "old-co")
    before = _tree(tmp_path)

    assert main(["--profile", PROFILE], now=NOW) == 0

    out = capsys.readouterr().out
    assert "DRY RUN" in out and "--apply" in out
    assert str(export) in out and str(dossier) in out
    assert "2 file(s)" in out
    assert _tree(tmp_path) == before


def test_cli_dry_run_flag_is_an_alias_of_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    _aged_export(tmp_path)
    before = _tree(tmp_path)

    assert main(["--profile", PROFILE, "--dossier-ttl-days", "60", "--dry-run"], now=NOW) == 0
    assert _tree(tmp_path) == before


def test_cli_apply_with_an_unfinished_campaign_exits_2_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    _aged_export(tmp_path)
    _campaign(tmp_path, "autumn-outbound", "paused")
    before = _tree(tmp_path)

    assert main(["--profile", PROFILE, "--apply", "--force", "--include-ledger"], now=NOW) == 2

    err = capsys.readouterr().err
    assert "autumn-outbound (status: paused)" in err
    assert "nothing is purged until" in err.lower()
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("flag", ["--ignore-campaigns", "--override", "--yes", "--force-apply"])
def test_cli_has_no_flag_that_overrides_an_unfinished_campaign(flag: str) -> None:
    """§R13: the ban lives in code. An override flag is the ban with a door in it."""
    with pytest.raises(SystemExit):
        main(["--profile", PROFILE, "--apply", flag])


def test_cli_apply_says_archived_not_erased(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    _aged_export(tmp_path)

    assert main(["--profile", PROFILE, "--apply"], now=NOW) == 0

    out = capsys.readouterr().out
    archive = tmp_path / PROFILE / "prospects" / ".archive"
    assert f"archived to {archive}" in out
    assert "(gzip, still cleartext) — not erased" in out


def test_cli_exits_non_zero_when_a_file_could_not_be_archived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    export = _aged_export(tmp_path)
    # The archive path is occupied by a FILE, so the archive directory cannot be created.
    (tmp_path / PROFILE / "prospects" / ".archive").write_text("in the way\n", encoding="utf-8")

    assert main(["--profile", PROFILE, "--apply"], now=NOW) == 1

    assert export.exists(), "a file that could not be archived is never deleted"
    assert str(export) in capsys.readouterr().err


# --------------------------------------------------------------------------- by-product exports


def _by_product_export(
    root: Path, slug: str, name: str = "prospects-20260801-hubspot.csv", days: float = 10
) -> Path:
    """A second product's export — the ONLY place ``prospects_import`` writes one."""
    folder = root / PROFILE / "prospects" / "by-product" / slug
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("first,last,email\nJules,Marsh,jules.marsh@tailspinhealth.example\n", "utf-8")
    _age(path, days)
    return path


def test_by_product_exports_are_archived_like_top_level_ones(tmp_path: Path) -> None:
    export = _by_product_export(tmp_path, "beta-ledger")

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert not export.exists()
    assert len(res.archived) == 1
    archived = tmp_path / PROFILE / "prospects" / ".archive" / "by-product" / "beta-ledger"
    [copy] = list(archived.glob("*.csv.gz"))
    assert res.archived == [copy]
    with gzip.open(copy, "rt", encoding="utf-8") as fh:
        assert "jules.marsh@tailspinhealth.example" in fh.read()


def test_same_named_exports_of_two_products_do_not_collide(tmp_path: Path) -> None:
    first = _by_product_export(tmp_path, "beta-ledger")
    second = _by_product_export(tmp_path, "gamma-vault")

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert not first.exists() and not second.exists()
    assert res.errors == [], "the second product's copy must not fail on the first's name"
    archive = tmp_path / PROFILE / "prospects" / ".archive" / "by-product"
    assert len(list((archive / "beta-ledger").glob("*.csv.gz"))) == 1
    assert len(list((archive / "gamma-vault").glob("*.csv.gz"))) == 1


def test_a_bad_slug_directory_is_not_walked(tmp_path: Path) -> None:
    bad = _by_product_export(tmp_path, "$HOME")

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert bad.exists() and res.archived == []
    assert [(p, "unsafe" in why) for p, why in res.skipped if p == bad.parent] == [
        (bad.parent, True)
    ]
    assert not (tmp_path / PROFILE / "prospects" / ".archive").exists()


def test_a_symlinked_product_directory_is_never_followed(tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    target = outside / "prospects-20260801-hubspot.csv"
    target.write_text("email\njules.marsh@tailspinhealth.example\n", encoding="utf-8")
    _age(target, 10)
    base = tmp_path / PROFILE / "prospects" / "by-product"
    base.mkdir(parents=True)
    (base / "beta-ledger").symlink_to(outside, target_is_directory=True)

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert target.exists() and res.archived == [] and res.errors == []
    assert [p for p, why in res.skipped if "symlink" in why] == [base / "beta-ledger"]
    assert not (tmp_path / PROFILE / "prospects" / ".archive").exists()


def test_two_levels_deep_is_ignored(tmp_path: Path) -> None:
    deep = _by_product_export(tmp_path, "beta-ledger/old-runs")

    res = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert deep.exists() and res.archived == []
    assert deep.parent in [p for p, _ in res.skipped], "the unwalked folder is reported"


def test_ttl_boundary_day_n_minus_1_vs_n(tmp_path: Path) -> None:
    young = _by_product_export(tmp_path, "beta-ledger", "prospects-20260915-hubspot.csv", days=6)
    due = _by_product_export(tmp_path, "beta-ledger", "prospects-20260914-hubspot.csv", days=7)

    res = sweep_stale_pii(PROFILE, ttl_days=7, apply=True, content_root=tmp_path, now=NOW)

    assert young.exists() and not due.exists()
    assert len(res.archived) == 1
    assert [p for p, why in res.skipped if p == young and why.startswith("fresh")] == [young]


def test_dry_run_and_apply_list_the_same_files(tmp_path: Path) -> None:
    top = _aged_export(tmp_path)
    mine = _by_product_export(tmp_path, "beta-ledger")
    theirs = _by_product_export(tmp_path, "gamma-vault", "prospects-20260802-hubspot.csv")
    fresh = _by_product_export(tmp_path, "gamma-vault", "prospects-20260920-hubspot.csv", days=1)
    before = _tree(tmp_path)

    plan = sweep_stale_pii(PROFILE, content_root=tmp_path, now=NOW)
    assert _tree(tmp_path) == before, "a plan writes nothing"
    applied = sweep_stale_pii(PROFILE, apply=True, content_root=tmp_path, now=NOW)

    assert sorted(plan.archived) == sorted([top, mine, theirs])
    assert len(applied.archived) == len(plan.archived)
    gone = [p for p in (top, mine, theirs, fresh) if not p.exists()]
    assert sorted(gone) == sorted(plan.archived), "apply removed exactly what the plan listed"


# --------------------------------------------------------------------------- the retention limit
# PRD-081 GE-R14, test row T16. The scheduled sweep (backend/services/retention.py) calls
# gtm_core.retention_limit.erase_past_limit for each company folder of each hosted workspace. These
# are its file legs; the database legs and the scheduler registration are in
# tests/backend/test_retention_sweep_live.py and tests/backend/test_retention_sweep_loop.py. Every
# rule fails toward KEEPING data: what the pass cannot place is kept and counted.

from gtm_core import retention_limit  # noqa: E402
from gtm_core.retention_limit import (  # noqa: E402
    MINIMUM_DAYS,
    PLATFORM_DEFAULT_DAYS,
    OverPlan,
    company_folders,
    effective_limit_days,
    erase_past_limit,
)


def _added(days_ago: int) -> str:
    return datetime.fromtimestamp(NOW.timestamp() - days_ago * 86400, UTC).isoformat()


def _row(company: str, status: str, days_ago: int) -> dict:
    return {
        "id": company.lower().replace(" ", "-"),
        "company": company,
        "status": status,
        "added_at": _added(days_ago),
    }


def _snapshot(root: Path, name: str, items: list[dict]) -> Path:
    path = root / PROFILE / "prospects" / ".snapshots" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kind": "prospects", "items": items}), encoding="utf-8")
    return path


def _archived(root: Path, name: str, days: float) -> Path:
    path = root / PROFILE / "prospects" / ".archive" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write("first,last,email\nAvery,Quill,avery.quill@northwind.example\n")
    _age(path, days)
    return path


def _kept_companies(root: Path) -> set[str]:
    return {
        it["company"]
        for it in json.loads((root / PROFILE / "prospects" / "latest.json").read_text("utf-8"))[
            "items"
        ]
    }


def test_t16_the_default_is_twelve_months_the_minimum_ninety_days_never_longer() -> None:
    """081-OD-8 and the owner default of 2026-11-15: 12 months by default; a workspace may set it
    shorter, never below 90 days and never longer."""
    assert (PLATFORM_DEFAULT_DAYS, MINIMUM_DAYS) == (365, 90)
    assert effective_limit_days(None) == 365, "no workspace setting is the platform default"
    assert effective_limit_days(90) == 90, "a shorter workspace limit is honoured"
    assert effective_limit_days(400) == 365, "a stored value longer than the default is clamped"
    for short in (89, 30, 0, -5):
        with pytest.raises(ValueError):
            effective_limit_days(short)
    with pytest.raises(ValueError):
        erase_past_limit(PROFILE, limit_days=30, content_root=Path("unused"), now=NOW)


def test_t16_a_prospect_file_and_row_past_the_limit_are_erased_not_archived(tmp_path: Path) -> None:
    export = _aged_export(tmp_path, days=400)
    dossier = _aged_account_file(tmp_path, "northwind-robotics", days=400)
    _ledger(
        tmp_path,
        [
            _row("Old Co", "new", 400),
            _row("Northwind Robotics", "contact-resolved", 400),
            _row("Fresh Co", "new", 10),
        ],
    )

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert res.applied is True
    assert not export.exists() and not dossier.exists()
    assert res.export_files == [export] and res.account_files == [dossier]
    assert res.ledger_rows == ["Old Co", "Northwind Robotics"]
    assert _kept_companies(tmp_path) == {"Fresh Co"}
    prospects = tmp_path / PROFILE / "prospects"
    assert not (prospects / ".archive").exists(), "an erasure leaves no readable archive copy"
    assert not (prospects / ".snapshots").exists(), (
        "an erasure takes no snapshot of what it removes"
    )


def test_t16_a_row_and_file_inside_the_limit_stay(tmp_path: Path) -> None:
    export = _aged_export(tmp_path, days=100)
    dossier = _aged_account_file(tmp_path, "tailspin-health", days=100)
    ledger = _ledger(tmp_path, [_row("Tailspin Health", "new", 100)])
    before = ledger.read_bytes()

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert res.total == 0
    assert export.exists() and dossier.exists() and ledger.read_bytes() == before

    shorter = erase_past_limit(PROFILE, limit_days=90, content_root=tmp_path, now=NOW, apply=True)

    assert shorter.total == 3, "a workspace's shorter limit reaches the same files and rows"
    assert not export.exists() and not dossier.exists()


def test_t16_an_opt_out_row_older_than_the_limit_stays_whatever_it_is_called(
    tmp_path: Path,
) -> None:
    """Only new, contact-resolved, contact-defective or no status is erasable. Every other status,
    spelled any way, known or not, is kept: an opt-out the code does not recognise is still one."""
    kept = [
        _row("Contoso Freight", "opt-out", 900),
        _row("Fabrikam Staffing", "do-not-contact", 900),
        _row("Wingtip Logistics", "replied", 900),
        _row("Litware Labs", "unsubscribed", 900),
        _row("Proseware Health", "dnc", 900),
        _row("Adatum Cargo", "opted-out", 900),
        _row("Lucerne Print", "do not contact", 900),
        _row("Margie Travel", "disqualified", 900),
    ]
    _ledger(tmp_path, [*kept, _row("Old Co", "new", 900), _row("Blank Co", "", 900)])
    pool = tmp_path / PROFILE / "prospects" / "sequences" / ".pool"
    pool.mkdir(parents=True)
    optouts = pool / "suppression.csv"
    optouts.write_text("email,reason\nriley.stone@contoso.example,dnc-optout\n", "utf-8")
    _age(optouts, 900)
    engaged = _aged_account_file(tmp_path, "wingtip-logistics", days=900)
    snap = _snapshot(tmp_path, "latest-20250101T000000Z.json", kept)

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert _kept_companies(tmp_path) == {r["company"] for r in kept}
    assert res.ledger_rows == ["Old Co", "Blank Co"]
    assert res.kept()["rows_in_a_kept_status"] == len(kept)
    assert optouts.exists(), "the opt-out ledger is never swept"
    assert engaged.exists(), "a live relationship's files are kept"
    assert len(json.loads(snap.read_text("utf-8"))["items"]) == len(kept) and res.snapshot_rows == 0


def test_t16_an_account_folder_is_erased_when_named_new_or_unmatched(tmp_path: Path) -> None:
    """PI-R3.3 (was D18 finding 1): a folder goes when a ledger row names it in new, contact-resolved
    or contact-defective, AND an unmatched folder no row names now loses its aged files too (the gap
    PI-R3.3 closes). A folder a kept-status row names (replied, engaged) stays and is counted."""
    erased = _aged_account_file(tmp_path, "northwind-robotics", days=400)
    unmatched = [
        _aged_account_file(tmp_path, "solution-pack", days=400),
        _aged_account_file(tmp_path, "tailspin-health", days=400, name="brief.docx"),
    ]
    kept = [
        _aged_account_file(tmp_path, "contoso-freight", days=400),
        _aged_account_file(tmp_path, "fabrikam-staffing", days=400),
    ]
    _ledger(
        tmp_path,
        [
            _row("Northwind Robotics", "new", 10),
            _row("Contoso Freight", "replied", 10),
            {**_row("Fabrikam Staffing", "new", 10), "id": "fab-1"},
            {**_row("Fabrikam Staffing", "engaged", 10), "id": "fab-2"},
        ],
    )

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert not erased.exists() and res.account_files == [erased]
    assert all(not path.exists() for path in unmatched)
    assert sorted(res.unmatched_account_files) == sorted(unmatched)
    assert all(path.exists() for path in kept)
    assert sorted(res.kept_account_folders) == ["contoso-freight", "fabrikam-staffing"]


@pytest.mark.parametrize("ledger", ["missing", "unreadable", "wrong shape"])
def test_t16_with_no_readable_ledger_every_account_folder_is_kept(
    tmp_path: Path, ledger: str
) -> None:
    folders = [_aged_account_file(tmp_path, s, days=400) for s in ("northwind-robotics", "old-co")]
    path = tmp_path / PROFILE / "prospects" / "latest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if ledger == "unreadable":
        path.write_text("{not json", "utf-8")
    elif ledger == "wrong shape":
        path.write_text(json.dumps([_row("Northwind Robotics", "new", 400)]), "utf-8")

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert all(p.exists() for p in folders) and res.account_files == []
    assert res.kept()["account_folders"] == 2
    assert bool(res.errors) is (ledger != "missing"), (
        "an unreadable ledger is reported, not guessed at"
    )


def test_t16_the_plan_counts_and_writes_nothing(tmp_path: Path) -> None:
    _aged_export(tmp_path, days=400)
    _aged_account_file(tmp_path, "northwind-robotics", days=400)
    _ledger(tmp_path, [_row("Northwind Robotics", "new", 400)])
    _snapshot(tmp_path, "latest-20251001T000000Z.json", [_row("Old Co", "new", 400)])
    _archived(tmp_path, "prospects-20250101-hubspot-20250108-000000.csv.gz", days=400)
    before = _tree(tmp_path)

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW)

    assert res.applied is False
    assert res.counts() == {
        "export_files": 1,
        "account_files": 1,
        "ledger_rows": 1,
        "snapshot_rows": 1,
        "archive_files": 1,
        "unmatched_account_files": 0,
        "pool_files": 0,
        "eval_files": 0,
        "history_optout_rows": 0,
    }
    assert _tree(tmp_path) == before, "a plan must not create, change or remove any file"


def test_t16_an_unfinished_campaign_does_not_hold_the_limit(tmp_path: Path) -> None:
    """The manual sweep waits for every campaign to close. The limit is the data-processing term: a
    draft or active manifest cannot extend it, and a roster export past it goes like any other."""
    roster = _aged_export(tmp_path, "prospects-20250101-hubspot.csv", days=400)
    _campaign(tmp_path, "autumn-outbound", "active", 'roster_globs = ["prospects-2025*.csv"]\n')

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert not roster.exists() and res.export_files == [roster]


def test_t16_snapshot_copies_lose_the_rows_too(tmp_path: Path) -> None:
    _ledger(tmp_path, [])
    snap = _snapshot(
        tmp_path,
        "latest-20260801T000000Z.json",
        [
            _row("Old Co", "new", 400),
            _row("Contoso Freight", "do-not-contact", 400),
            _row("Litware Labs", "unsubscribed", 400),
            _row("Fresh Co", "new", 30),
        ],
    )

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert res.snapshot_rows == 1
    kept = [it["company"] for it in json.loads(snap.read_text("utf-8"))["items"]]
    assert kept == ["Contoso Freight", "Litware Labs", "Fresh Co"]


def test_t16_an_archive_past_the_limit_is_erased_and_one_inside_stays(tmp_path: Path) -> None:
    old = _archived(tmp_path, "accounts/northwind/dossier-20250101-000000.md.gz", days=400)
    young = _archived(tmp_path, "prospects-20260801-hubspot-20260808-000000.csv.gz", days=40)

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert res.archive_files == [old]
    assert not old.exists() and young.exists()


def test_t16_an_archive_carries_the_age_of_what_it_holds(tmp_path: Path) -> None:
    """The manual sweep's archive is a readable copy. It now keeps its source's age, so the limit
    reaches the copy when it would have reached the original, not a year after it was archived."""
    dossier = _aged_account_file(tmp_path, "northwind-robotics", days=70)
    source_mtime = dossier.lstat().st_mtime

    sweep_stale_pii(PROFILE, dossier_ttl_days=60, apply=True, content_root=tmp_path, now=NOW)

    [archive] = (tmp_path / PROFILE / "prospects" / ".archive").rglob("*.gz")
    assert archive.lstat().st_mtime == pytest.approx(source_mtime, abs=1)


def test_t16_time_is_a_full_utc_instant_and_an_impossible_date_is_kept(tmp_path: Path) -> None:
    """Finding 6. 23:00 at UTC-5 on the day a year back is 04:00 UTC the next day, inside the limit;
    read as a local date in whole days it was a day older and erased. A 1970 date, a date before the
    workspace existed, and a file dated 0 are undatable, and kept."""
    _ledger(
        tmp_path,
        [
            {**_row("Offset Co", "new", 0), "added_at": "2025-11-15T23:00:00-05:00"},
            {**_row("Epoch Co", "new", 0), "added_at": "1970-01-01T00:00:00+00:00"},
            {**_row("Before Co", "new", 0), "added_at": "2025-03-01T00:00:00+00:00"},
            _row("Old Co", "new", 400),
        ],
    )
    zero = _aged_export(tmp_path, "prospects-19700101-hubspot.csv", days=0)
    os.utime(zero, (0, 0))
    created = datetime(2025, 6, 1, tzinfo=UTC)

    res = erase_past_limit(
        PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True, not_before=created
    )

    assert res.ledger_rows == ["Old Co"]
    assert _kept_companies(tmp_path) == {"Offset Co", "Epoch Co", "Before Co"}
    assert zero.exists() and res.kept()["undatable"] == 3


def test_t16_apply_stops_before_erasing_more_than_planned(tmp_path: Path) -> None:
    """Finding 5: with a budget, the pass stops before the erasure that would pass it."""
    first = _aged_export(tmp_path, "prospects-20250101-hubspot.csv", days=400)
    second = _aged_export(tmp_path, "prospects-20250102-hubspot.csv", days=400)

    with pytest.raises(OverPlan):
        erase_past_limit(
            PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True, max_items=1
        )

    assert not first.exists() and second.exists(), "one erased, the one past the budget kept"


def test_t16_a_company_folder_linked_elsewhere_is_never_swept(tmp_path: Path) -> None:
    """A run owns its workspace's content tree. A company folder or a content root it replaces with a
    link to another workspace must not lead the sweep there."""
    content = tmp_path / "ws-a" / "content"
    other = tmp_path / "ws-b" / "content" / "acme"
    victim = other / "prospects" / "prospects-20250101-hubspot.csv"
    victim.parent.mkdir(parents=True)
    victim.write_text("first,last,email\nAvery,Quill,avery.quill@northwind.example\n", "utf-8")
    _age(victim, 400)
    (content / "real-co").mkdir(parents=True)
    (content / "_workspace").mkdir()
    (content / "_system").mkdir()
    (content / "linked-co").symlink_to(other, target_is_directory=True)
    linked_root = tmp_path / "ws-c" / "content"
    linked_root.parent.mkdir()
    linked_root.symlink_to(other.parent, target_is_directory=True)

    assert company_folders(content) == ["real-co"]
    assert company_folders(linked_root) == []
    for root, profile in ((content, "linked-co"), (linked_root, "acme")):
        res = erase_past_limit(profile, limit_days=365, content_root=root, now=NOW, apply=True)
        assert victim.exists(), "the sweep followed a link out of its own workspace"
        assert res.total == 0


def test_t16_a_link_inside_the_company_folder_is_never_followed(tmp_path: Path) -> None:
    other = tmp_path / "elsewhere"
    victim = other / "prospects-20250101-hubspot.csv"
    victim.parent.mkdir(parents=True)
    victim.write_text("x\n", "utf-8")
    _age(victim, 400)
    (tmp_path / PROFILE).mkdir()
    (tmp_path / PROFILE / "prospects").symlink_to(other, target_is_directory=True)
    accounts = tmp_path / PROFILE / "accounts"
    accounts.mkdir()
    (accounts / "northwind-robotics").symlink_to(other, target_is_directory=True)
    (other / "latest.json").write_text(
        json.dumps({"items": [_row("Northwind Robotics", "new", 400)]})
    )

    res = erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert victim.exists() and res.total == 0


def test_t16_a_company_folder_swapped_mid_pass_is_never_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 2: the pass holds the folder's descriptor from the moment it checked it; a run that
    then swaps the folder for a link to another workspace changes nothing the pass removes."""
    content = tmp_path / "ws-a" / "content"
    own = _aged_export(content, "prospects-20250101-hubspot.csv", days=400)
    other = tmp_path / "ws-b" / "content" / PROFILE
    victim = other / "prospects" / "prospects-20250101-hubspot.csv"
    victim.parent.mkdir(parents=True)
    victim.write_text("first,last,email\nAvery,Quill,avery.quill@northwind.example\n", "utf-8")
    _age(victim, 400)
    opened = retention_limit._open_company

    def open_then_swap(root: Path, profile: str):
        fd = opened(root, profile)
        (root / profile).rename(root / "moved-away")
        (root / profile).symlink_to(other, target_is_directory=True)
        return fd

    monkeypatch.setattr(retention_limit, "_open_company", open_then_swap)

    res = erase_past_limit(PROFILE, limit_days=365, content_root=content, now=NOW, apply=True)

    assert victim.exists(), "a removal followed the swapped link into another workspace"
    assert not (content / "moved-away" / "prospects" / own.name).exists()
    assert res.export_files == [own]
    assert not list(other.rglob(".lock")) and not list(other.rglob(".latest.lock"))


def test_t16_apply_does_not_run_beside_another_writer(tmp_path: Path) -> None:
    export = _aged_export(tmp_path, days=400)

    with profile_lock(tmp_path, PROFILE), pytest.raises(LockBusy):
        erase_past_limit(PROFILE, limit_days=365, content_root=tmp_path, now=NOW, apply=True)

    assert export.exists()
