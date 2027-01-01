"""The prospect skill's 60-day exclude set is built by code, from every place an account hides.

The set used to be skill prose over ``prospects-*.md`` / ``prospects-*-hubspot.csv`` in one
folder. A second product's exports land only in ``prospects/by-product/<slug>/`` and the retention
sweep archives any export after 7 days, so the prose forgot both. These tests pin the union and,
above all, that the 60-day window is the export's RUN date — not the retention TTL and not
whether the file is still in the live folder.

Every fixture is fictional and lives under ``tmp_path``; the clock is injected.
"""

from __future__ import annotations

import gzip
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gtm_core.exclude_set import DEFAULT_DAYS, build_exclude_set, main

PROFILE = "test-tenant"
NOW = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)
HEADER = "First Name,Company Name,Company Domain Name,GTM_Run_Date\n"


def _csv(company: str, domain: str, run_date: str = "") -> str:
    return HEADER + f"Avery,{company},{domain},{run_date}\n"


def _prospects(root: Path) -> Path:
    path = root / PROFILE / "prospects"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _live(root: Path, name: str, text: str, *, product: str | None = None) -> Path:
    folder = _prospects(root) / "by-product" / product if product else _prospects(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _archived(root: Path, name: str, text: str, *, product: str | None = None) -> Path:
    folder = _prospects(root) / ".archive"
    folder = folder / "by-product" / product if product else folder
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(text)
    return path


def _ledger(root: Path, items: list[dict]) -> None:
    (_prospects(root) / "latest.json").write_text(
        json.dumps({"kind": "prospects", "profile": PROFILE, "items": items}), encoding="utf-8"
    )


def _names(root: Path, days: int = DEFAULT_DAYS) -> set[str]:
    found, _ = build_exclude_set(PROFILE, days=days, content_root=root, now=NOW)
    return {e.company for e in found.entries}


def _sources(root: Path, company: str) -> list[dict]:
    found, _ = build_exclude_set(PROFILE, content_root=root, now=NOW)
    return next(e.sources for e in found.entries if e.company == company)


def test_excludes_a_company_in_a_by_product_export(tmp_path: Path) -> None:
    _live(
        tmp_path,
        "prospects-20261015-hubspot.csv",
        _csv("Northwind Robotics", "northwind.example"),
        product="beta-ledger",
    )

    assert _names(tmp_path) == {"Northwind Robotics"}
    [source] = _sources(tmp_path, "Northwind Robotics")
    assert source["kind"] == "export" and "by-product/beta-ledger" in source["ref"]
    assert source["run_date"] == "2026-10-15"


def test_excludes_a_company_in_an_archived_export(tmp_path: Path) -> None:
    """The run was 26 days ago; the sweep archived it 17 days ago. The live folder no longer
    holds it, and the account is still inside the 60-day window."""
    archived = _archived(
        tmp_path,
        "prospects-20261001-hubspot-20261010-120000.csv.gz",
        _csv("Tailspin Health", "tailspinhealth.example"),
        product="beta-ledger",
    )
    top = _archived(
        tmp_path,
        "prospects-20261002-hubspot-20261011-120000.csv.gz",
        _csv("Contoso Freight", "contosofreight.example"),
    )
    for path in (archived, top):  # the archive's own mtime is the archiving day, not the run
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))

    assert _names(tmp_path) == {"Tailspin Health", "Contoso Freight"}
    assert _sources(tmp_path, "Tailspin Health")[0]["kind"] == "archive"
    assert _sources(tmp_path, "Tailspin Health")[0]["run_date"] == "2026-10-01"


def test_excludes_ledger_status_accounts(tmp_path: Path) -> None:
    _ledger(
        tmp_path,
        [
            {
                "company": "Fabrikam Textiles",
                "domain": "fabrikam.example",
                "status": "disqualified",
            },
            {"company": "Litware Labs", "domain": "litware.example", "status": "replied"},
            {
                "company": "Proseware Cloud",
                "domain": "proseware.example",
                "status": "do_not_contact",
            },
            {"company": "Adatum Mining", "domain": "adatum.example", "status": "closed-lost"},
            {"company": "Wingtip Toys", "domain": "wingtip.example", "status": "new"},
            {"company": "Coho Winery", "domain": "coho.example", "status": "customer"},
        ],
    )

    assert _names(tmp_path) == {
        "Fabrikam Textiles",
        "Litware Labs",
        "Proseware Cloud",
        "Adatum Mining",
    }
    assert _sources(tmp_path, "Litware Labs") == [
        {"kind": "ledger", "ref": "latest.json", "status": "replied"}
    ]


def test_a_company_in_no_source_is_not_excluded(tmp_path: Path) -> None:
    _live(tmp_path, "prospects-20261015-hubspot.csv", _csv("Northwind Robotics", "n.example"))
    _ledger(tmp_path, [{"company": "Wingtip Toys", "domain": "wingtip.example", "status": "new"}])

    assert "Tailspin Health" not in _names(tmp_path)
    assert "Wingtip Toys" not in _names(tmp_path)
    assert _names(tmp_path) == {"Northwind Robotics"}


def test_the_window_is_60_days_not_the_retention_ttl(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """30 days old: well past the 7-day archive TTL, well inside the 60-day window — in both the
    live folder and the archive, through the CLI's DEFAULT window."""
    _live(tmp_path, "prospects-20260927-hubspot.csv", _csv("Northwind Robotics", "n.example"))
    _archived(
        tmp_path,
        "prospects-20260927-hubspot-20261004-120000.csv.gz",
        _csv("Tailspin Health", "t.example"),
    )

    assert DEFAULT_DAYS == 60
    assert main(["--profile", PROFILE, "--content-root", str(tmp_path), "--json"], now=NOW) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["days"] == 60 and report["complete"] is True
    assert {c["company"] for c in report["companies"]} == {"Northwind Robotics", "Tailspin Health"}


def test_a_company_older_than_60_days_is_not_excluded(tmp_path: Path) -> None:
    old = _live(tmp_path, "prospects-20260801-hubspot.csv", _csv("Northwind Robotics", "n.example"))
    old_archive = _archived(
        tmp_path,
        "prospects-20260802-hubspot-20260810-120000.csv.gz",
        _csv("Tailspin Health", "t.example"),
    )
    for path in (old, old_archive):  # fresh mtime: the NAME's run date decides, not the file clock
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))

    assert _names(tmp_path) == set()


def test_the_window_boundary_day_59_vs_60(tmp_path: Path) -> None:
    _live(tmp_path, "prospects-20260829-hubspot.csv", _csv("Northwind Robotics", "n.example"))
    _live(tmp_path, "prospects-20260828-hubspot.csv", _csv("Tailspin Health", "t.example"))

    assert _names(tmp_path) == {"Northwind Robotics"}  # 59 days in, 60 days out


def test_run_date_falls_back_to_the_column_then_the_mtime(tmp_path: Path) -> None:
    by_column = _live(
        tmp_path,
        "prospects-wave-one-hubspot.csv",
        _csv("Northwind Robotics", "n.example", "2026-08-01"),
    )
    by_mtime = _live(
        tmp_path, "prospects-wave-two-hubspot.csv", _csv("Tailspin Health", "t.example")
    )
    recent = NOW.timestamp() - 3 * 86400
    old = NOW.timestamp() - 90 * 86400
    os.utime(by_column, (recent, recent))  # the column (old) wins over a recent mtime
    os.utime(by_mtime, (recent, recent))
    assert _names(tmp_path) == {"Tailspin Health"}

    os.utime(by_mtime, (old, old))
    assert _names(tmp_path) == set()


def test_a_markdown_run_file_contributes_its_company_headings(tmp_path: Path) -> None:
    _live(
        tmp_path,
        "prospects-20261020.md",
        "# Run\n\n### 1. Northwind Robotics — Enterprise — Singapore — Score: 80/100 Tier A 🔥\n"
        "text\n### 2. Tailspin Health - Startup - Australia - Score: 60/100 Tier B\n",
    )

    assert _names(tmp_path) == {"Northwind Robotics", "Tailspin Health"}


def test_one_company_in_several_sources_is_one_entry(tmp_path: Path) -> None:
    _live(tmp_path, "prospects-20261015-hubspot.csv", _csv("Northwind Robotics Inc", "n.example"))
    _live(
        tmp_path,
        "prospects-20261016-hubspot.csv",
        _csv("Northwind Robotics", "n.example"),
        product="beta-ledger",
    )
    _ledger(
        tmp_path, [{"company": "Northwind Robotics", "domain": "n.example", "status": "replied"}]
    )

    found, _ = build_exclude_set(PROFILE, content_root=tmp_path, now=NOW)

    assert len(found.entries) == 1
    assert {s["kind"] for s in found.entries[0].sources} == {"export", "ledger"}


def test_an_unreadable_source_makes_the_set_incomplete_not_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _live(tmp_path, "prospects-20261015-hubspot.csv", _csv("Northwind Robotics", "n.example"))
    broken = _prospects(tmp_path) / ".archive" / "prospects-20261001-hubspot-20261010-120000.csv.gz"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"not gzip at all")

    assert main(["--profile", PROFILE, "--content-root", str(tmp_path), "--json"], now=NOW) == 1

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["complete"] is False and len(report["errors"]) == 1
    assert [c["company"] for c in report["companies"]] == ["Northwind Robotics"]
    assert "INCOMPLETE" in captured.err


def test_a_symlinked_or_unsafe_product_folder_is_reported_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "prospects-20261015-hubspot.csv").write_text(
        _csv("Fabrikam Textiles", "f.example"), encoding="utf-8"
    )
    base = _prospects(tmp_path) / "by-product"
    base.mkdir()
    (base / "beta-ledger").symlink_to(outside, target_is_directory=True)
    _live(
        tmp_path,
        "prospects-20261015-hubspot.csv",
        _csv("Tailspin Health", "t.example"),
        product="$HOME",
    )

    found, _ = build_exclude_set(PROFILE, content_root=tmp_path, now=NOW)

    assert found.entries == []
    assert {s["ref"] for s in found.skipped} == {
        "prospects/by-product/beta-ledger",
        "prospects/by-product/$HOME",
    }


def test_an_unsafe_profile_is_refused(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["--profile", "../other", "--content-root", str(tmp_path)], now=NOW) == 2
    assert "unsafe profile" in capsys.readouterr().err


def test_an_archives_own_stamp_is_not_taken_for_the_run_date(tmp_path: Path) -> None:
    """The run id is not a date, so the only date in the name is when the sweep archived it —
    which must not be read as the run (it was archived long after, here before the window)."""
    _archived(
        tmp_path,
        "prospects-wave-one-hubspot-20260810-120000.csv.gz",
        _csv("Northwind Robotics", "n.example", "2026-10-20"),
    )

    assert _names(tmp_path) == {"Northwind Robotics"}


def test_a_skipped_source_makes_the_set_incomplete_and_the_command_exit_nonzero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A symlinked export folder may hold accounts that were contacted; ignoring it silently would let
    the skill read the set as complete."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    base = _prospects(tmp_path) / "by-product"
    base.mkdir()
    (base / "beta-ledger").symlink_to(outside, target_is_directory=True)

    code = main(["--profile", PROFILE, "--content-root", str(tmp_path), "--json"], now=NOW)

    assert code == 1
    assert json.loads(capsys.readouterr().out)["complete"] is False
