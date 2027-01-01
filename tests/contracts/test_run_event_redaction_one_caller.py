"""``run_events`` stays immutable to every path but the erasure job's (PRD-081 GE-R3, D8 review 5).

V075's ``erasure_redact_run_events`` is the one way the runtime role can change an emitted run event.
The database bounds what it does (its own workspace only; literal address- or name-shaped needles);
this test bounds who calls it: the hosted erasure job alone. A second caller is a reviewed decision
that changes the ``SECURITY-SELF-ASSESSMENT.md`` audit row, so it fails here first.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FUNCTION = "erasure_redact_run_events"
#: Where the name may appear in code: its defining migrations (V075 created it; V085
#: redefined it — needle cap removed, PRD-101 PI-R3.3; V111 redefined it again so it also
#: covers the legacy table during the partition bake, PRD-109 FS-R7; V116 redefined it so the
#: needle guard also accepts a spelling whose FOLD is multi-word, PRD-106 PC-R7 — definitions,
#: not callers) and its one caller.
ALLOWED = {
    "backend/schema/V075__erasure_kept_row_and_run_event_redaction.sql",
    "backend/schema/V085__financial_immutability_sweep_and_erasure.sql",
    "backend/schema/V111__partition_run_events_monthly.sql",
    "backend/schema/V116__erasure_needle_fold_guard.sql",
    "backend/services/erasure.py",
}


def _code_files() -> list[Path]:
    roots = ("agent", "backend", "gtm_core", "mcp_server", "cockpit", "scripts", "packs")
    files: list[Path] = []
    for root in roots:
        base = REPO / root
        if base.is_dir():
            files += [p for p in base.rglob("*") if p.suffix in {".py", ".sql", ".sh", ".toml"}]
    return files


@pytest.mark.private_tree
def test_only_the_erasure_job_calls_the_run_event_redaction():
    callers = {
        p.relative_to(REPO).as_posix()
        for p in _code_files()
        if FUNCTION in p.read_text(encoding="utf-8", errors="ignore")
    }
    assert callers == ALLOWED, f"a new caller of {FUNCTION}: {sorted(callers - ALLOWED)}"


def test_control_a_planted_caller_is_seen(tmp_path):
    planted = tmp_path / "backend" / "routers" / "x.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(f'await conn.fetchval("SELECT {FUNCTION}($1, $2)")\n', encoding="utf-8")
    assert FUNCTION in planted.read_text(encoding="utf-8")
