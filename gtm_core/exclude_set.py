"""The prospect skill's 60-day exclude set, built by code instead of by prompt.

    python -m gtm_core.exclude_set --profile P [--content-root C] [--days 60] [--json]

Contact fatigue is per person and profile-wide: an account written up in ANY product's run in the
last ``--days`` days (default 60) is not offered again, and an account the ledger has retired or
that has replied is never offered again. The set is the union of

* **live exports** — ``prospects/prospects-*-hubspot.csv`` and ``prospects/prospects-*.md``, and the
  same under ``prospects/by-product/<slug>/`` (a second product's exports land ONLY there);
* **archived exports** — the gzip copies :mod:`gtm_core.retention_sweep` leaves under
  ``prospects/.archive/`` (and ``.archive/by-product/<slug>/``). The sweep archives an export after
  7 days, so an exclude set that read only the live folder would forget an account 53 days early;
* **the ledger** — ``latest.json`` accounts whose ``status`` is one of :data:`EXCLUDING_STATUSES`.
  The ledger has no window: a retired account stays excluded.

The window is the export's RUN date — parsed from its file name (``prospects-20260801-hubspot…``;
an archive's trailing ``-YYYYMMDD-HHMMSS`` stamp is removed first, because that dates the
archiving), else the ``GTM_Run_Date`` column, else the file's mtime. It never depends on the file
still being in the live folder. An archive with neither name nor column date falls back to its own
mtime — the archiving day, which is later than the run, so the account is excluded for longer, not
shorter.

Read-only. Exit 0 = the set is complete, 1 = at least one source could not be read or was skipped
(the set is printed anyway, with the errors, and is INCOMPLETE — report it, do not treat the
absentees as clear), 2 = a refused argument. Symlinks and folders whose name is not a safe segment
are reported under ``skipped`` and never followed. Everything read is untrusted data (§R5): only names and
domains are lifted out of it.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from gtm_core.account_exclusion_keys import legal_form_key
from gtm_core.paths import _safe_segment, resolve_content_root
from gtm_core.prospect_paths import archive_dir, prospects_dir
from gtm_core.prospects_state import RETIRED_STATUSES, load_latest

DEFAULT_DAYS = 60

#: Ledger statuses that exclude an account from a new run. The retired set
#: (:data:`gtm_core.prospects_state.RETIRED_STATUSES`) plus ``replied``: a positive reply protects
#: the account from the next wave (PS6).
EXCLUDING_STATUSES: frozenset[str] = RETIRED_STATUSES | {"replied"}

_ARCHIVE_STAMP = re.compile(r"-\d{8}-\d{6}$")
_DATE = re.compile(r"(?<!\d)(20\d{2})-?(\d{2})-?(\d{2})(?!\d)")
_MD_HEADING = re.compile(r"^#{2,4}\s*\d+\.\s*(.+)$")
_MD_SEPARATOR = re.compile(r"\s+[—–]\s+|\s+-\s+")

_COMPANY_COLUMNS = ("company name", "company")
_DOMAIN_COLUMNS = ("company domain name", "company_domain", "domain")


@dataclass
class _Entry:
    company: str = ""
    domain: str = ""
    sources: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ExcludeSet:
    """The union, keyed so one company seen in several sources is ONE entry with every source."""

    entries: list[_Entry] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    files_read: int = 0
    files_outside_window: int = 0
    _index: dict[str, _Entry] = field(default_factory=dict, repr=False)

    def add(self, company: str, domain: str, source: dict[str, Any]) -> None:
        name_key = legal_form_key(company)
        keys = [
            k for k in (f"n:{name_key}" if name_key else "", f"d:{domain}" if domain else "") if k
        ]
        if not keys:
            return
        entry = next((self._index[k] for k in keys if k in self._index), None)
        if entry is None:
            entry = _Entry()
            self.entries.append(entry)
        entry.company = entry.company or company
        entry.domain = entry.domain or domain
        if source not in entry.sources:
            entry.sources.append(source)
        for k in keys:
            self._index[k] = entry

    def as_dict(self, profile: str, days: int, today: date) -> dict[str, Any]:
        return {
            "profile": profile,
            "days": days,
            "as_of": today.isoformat(),
            "complete": not self.errors and not self.skipped,
            "companies": [
                {"company": e.company, "domain": e.domain, "sources": e.sources}
                for e in sorted(self.entries, key=lambda e: (e.company or e.domain).casefold())
            ],
            "counts": {
                "companies": len(self.entries),
                "files_read": self.files_read,
                "files_outside_window": self.files_outside_window,
            },
            "skipped": self.skipped,
            "errors": self.errors,
        }


def _domain(value: object) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^[a-z]+://", "", text).removeprefix("www.")
    return text.split("/")[0]


def _parse_date(text: str) -> date | None:
    for match in _DATE.finditer(text):
        try:
            return date(*(int(g) for g in match.groups()))
        except ValueError:
            continue
    return None


def _name_date(path: Path) -> date | None:
    """The run date a file name carries; an archive's own stamp is not it."""
    stem = path.name.removesuffix(".gz")
    stem = stem.rsplit(".", 1)[0]
    if path.name.endswith(".gz"):
        stem = _ARCHIVE_STAMP.sub("", stem)
    return _parse_date(stem.removeprefix("prospects-"))


def _open_text(path: Path):
    if path.name.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open(encoding="utf-8-sig", newline="")


def _pick(row: dict[str, str], names: tuple[str, ...]) -> str:
    for key, value in row.items():
        if (key or "").strip().lower() in names and (value or "").strip():
            return value.strip()
    return ""


def _read_csv(path: Path) -> tuple[list[tuple[str, str]], date | None]:
    """``([(company, domain), …], first GTM_Run_Date)`` — only those columns are lifted out."""
    accounts: list[tuple[str, str]] = []
    column_date: date | None = None
    with _open_text(path) as fh:
        for row in csv.DictReader(fh):
            company, domain = _pick(row, _COMPANY_COLUMNS), _domain(_pick(row, _DOMAIN_COLUMNS))
            if company or domain:
                accounts.append((company, domain))
            if column_date is None:
                column_date = _parse_date(_pick(row, ("gtm_run_date",)))
    return accounts, column_date


def _read_md(path: Path) -> list[tuple[str, str]]:
    """Company names from a run file's ``### N. Company — … — Score: …`` headings."""
    out: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = _MD_HEADING.match(line.strip())
        if match:
            name = _MD_SEPARATOR.split(match.group(1), maxsplit=1)[0].strip(" *_[]`")
            if name:
                out.append((name, ""))
    return out


def _is_export(name: str, archived: bool) -> bool:
    if "-outreach" in name:
        return False
    if archived:
        return name.startswith("prospects-") and "-hubspot" in name and name.endswith(".csv.gz")
    return name.startswith("prospects-") and (name.endswith("-hubspot.csv") or name.endswith(".md"))


def _folders(base: Path, tree: Path, found: ExcludeSet) -> list[Path]:
    """``base`` plus each of ``base/by-product/<slug>/`` — one level, never a link."""
    out = [base]
    nested = base / "by-product"
    if nested.is_symlink():
        found.skipped.append({"ref": _ref(nested, tree), "why": "symlink — never followed"})
        return out
    if not nested.is_dir():
        return out
    for child in sorted(nested.iterdir()):
        if child.is_symlink():
            found.skipped.append({"ref": _ref(child, tree), "why": "symlink — never followed"})
        elif child.is_dir():
            try:
                _safe_segment(child.name, "product")
            except ValueError:
                found.skipped.append({"ref": _ref(child, tree), "why": "unsafe folder name"})
                continue
            out.append(child)
    return out


def _ref(path: Path, tree: Path) -> str:
    try:
        return str(path.relative_to(tree))
    except ValueError:
        return path.name


def _read_exports(
    base: Path, tree: Path, *, archived: bool, days: int, today: date, found: ExcludeSet
) -> None:
    kind = "archive" if archived else "export"
    for folder in _folders(base, tree, found):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not _is_export(path.name, archived):
                continue
            if path.is_symlink() or not path.is_file():
                why = "symlink — never followed" if path.is_symlink() else "not a regular file"
                found.skipped.append({"ref": _ref(path, tree), "why": why})
                continue
            try:
                if path.name.endswith(".md"):
                    accounts, column_date = _read_md(path), None
                else:
                    accounts, column_date = _read_csv(path)
                mtime = datetime.fromtimestamp(path.stat().st_mtime, UTC).date()
            except (OSError, ValueError, EOFError, csv.Error) as err:
                # gzip.BadGzipFile and UnicodeDecodeError are ValueError/OSError subclasses.
                found.errors.append({"ref": _ref(path, tree), "error": str(err)})
                continue
            run_date = _name_date(path) or column_date or mtime
            found.files_read += 1
            if (today - run_date).days >= days:
                found.files_outside_window += 1
                continue
            source = {"kind": kind, "ref": _ref(path, tree), "run_date": run_date.isoformat()}
            for company, domain in accounts:
                found.add(company, domain, source)


def _read_ledger(profile: str, root: Path, found: ExcludeSet) -> None:
    try:
        items = load_latest(profile, root).get("items", [])
    except (OSError, ValueError) as err:
        found.errors.append({"ref": "latest.json", "error": str(err)})
        return
    for item in items:
        record = item if isinstance(item, dict) else {}
        status = str(record.get("status") or "").strip().lower().replace("_", "-")
        if status in EXCLUDING_STATUSES:
            source = {"kind": "ledger", "ref": "latest.json", "status": status}
            found.add(str(record.get("company") or ""), _domain(record.get("domain")), source)


def build_exclude_set(
    profile: str,
    *,
    days: int = DEFAULT_DAYS,
    content_root: Path | None = None,
    now: datetime | None = None,
) -> tuple[ExcludeSet, date]:
    """The union described in the module docstring, and the day it was measured on."""
    root = content_root if content_root is not None else resolve_content_root()
    today = (now or datetime.now(UTC)).date()
    tree = prospects_dir(profile, root).parent
    found = ExcludeSet()
    live = prospects_dir(profile, root)
    for base, archived in ((live, False), (archive_dir(profile, root), True)):
        _read_exports(base, tree, archived=archived, days=days, today=today, found=found)
    _read_ledger(profile, root, found)
    return found, today


def main(argv: list[str] | None = None, *, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gtm_core.exclude_set",
        description="Print the accounts a new prospect run must not offer: those written up in "
        "the last N days (live or archived exports, every product) and the ledger's retired or "
        "replied accounts.",
    )
    add = parser.add_argument
    add("--profile", required=True, help="Tenant profile name")
    add("--content-root", type=Path, default=None, help="Content root (default: resolved)")
    add("--days", type=int, default=DEFAULT_DAYS, help=f"Window in days ({DEFAULT_DAYS})")
    add("--json", action="store_true", help="Machine-readable output")
    args = parser.parse_args(argv)
    if args.days < 1:
        print("--days must be at least 1", file=sys.stderr)
        return 2
    try:
        found, today = build_exclude_set(
            args.profile, days=args.days, content_root=args.content_root, now=now
        )
    except ValueError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    report = found.as_dict(args.profile, args.days, today)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"Exclude set for '{args.profile}' as of {today} ({args.days}-day window):")
        for row in report["companies"]:
            why = ", ".join(s.get("status") or s["kind"] for s in row["sources"])
            print(f"  - {row['company'] or '(no name)'} [{row['domain'] or 'no domain'}]: {why}")
        print(f"  {report['counts']['companies']} account(s) from {found.files_read} file(s).")
        for skip in found.skipped:
            print(
                f"  SKIPPED {skip['ref']}: {skip['why']} — the set may be INCOMPLETE",
                file=sys.stderr,
            )
    for err in found.errors:
        print(f"  ERROR {err['ref']}: {err['error']} — the set is INCOMPLETE", file=sys.stderr)
    return 1 if found.errors or found.skipped else 0


if __name__ == "__main__":
    sys.exit(main())
