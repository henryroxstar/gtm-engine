"""PRD-101 PI-R1.2 (EA-1/ST-1, red-team F1): the db_spent shortcut reconciles the PG-failure
ledger PER RECORD.

``acheck_budget`` passes ``raw_spent`` (brain ``cost_records`` + MCP ``unified_metering_log``)
as ``db_spent``. During a PG-WRITE-failure window the brain spend whose write failed lives in
``costs_pg_fallback.jsonl`` — the PG READ still works, so ``raw_spent`` misses it. The stores
are DISJOINT per record (a failed write is fallback-only, a landed write PG-only), so the
reconcile SUMS them and dedups a lost-response write present in BOTH by ``record_id`` — an
aggregate max() discarded the PG-only portion and admitted over-cap spend; a blind sum would
double-count the overlap. The MCP remainder of db_spent and the disjoint worker file ledger
stay additive.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from gtm_core.ledgers import LedgerUnreadableError
from gtm_core.metering import acheck_budget, workspace_spent_this_month_usd
from tests._fakes.db import FakeConn, FakePool

WS = "00000000-0000-0000-0000-0000000000aa"


def _conn(
    *, rec_rows: list[tuple[str | None, float]], mcp_usd: float = 0.0, cap_usd: float = 20.0
) -> FakeConn:
    """PG reads work: brain rows ``rec_rows`` (record_id, cost_usd), MCP sum, subscription cap.

    ``cap_and_spent``'s raw ``spent`` is brain+mcp only — it cannot see the fallback ledger.
    """
    rec_sum = sum(usd for _, usd in rec_rows)

    def fetchval(query: str, *args):
        if "debit_failed_at" in query:
            return None
        if "FROM billable_cost_records" in query or "FROM cost_records" in query:
            return rec_sum
        if "FROM unified_metering_log" in query:
            return mcp_usd
        return 0.0

    def fetch(query: str, *args):
        if "FROM billable_cost_records" in query or "FROM cost_records" in query:
            return [{"record_id": rid, "cost_usd": usd} for rid, usd in rec_rows]
        return []

    def fetchrow(query: str, *args):
        if "AS cap" in query:
            return {
                "cap": cap_usd,
                "spent": rec_sum + mcp_usd,
                "status": "active",
                "entitlement": "pro",
                "plan_cap": cap_usd,
                "current_period_end": datetime(2030, 1, 1, tzinfo=UTC),
            }
        return None  # no wallet row

    return FakeConn(fetchval_fn=fetchval, fetchrow_fn=fetchrow, fetch_fn=fetch)


@pytest.fixture
def fallback_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A workspace root whose fallback ledger can hold this month's failed-write spend."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path))

    def write_fallback(usd: float, *, record_id: str | None = None) -> None:
        month = datetime.now(UTC).strftime("%Y-%m")
        row: dict = {"ts": f"{month}-05T00:00:00Z", "cost_usd": usd, "tool": "brain"}
        if record_id is not None:
            row["record_id"] = record_id
        path = tmp_path / WS / "content" / "costs_pg_fallback.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def write_worker(usd: float) -> None:
        month = datetime.now(UTC).strftime("%Y-%m")
        path = tmp_path / WS / "content" / "acme" / "costs.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"ts": f"{month}-05T00:00:00Z", "cost_usd": usd, "tool": "rocketreach"})
            + "\n",
            encoding="utf-8",
        )

    return write_fallback, write_worker


def test_db_spent_shortcut_sums_disjoint_fallback(fallback_root):
    """Brain PG=10, a DIFFERENT record's failed write=30 in fallback: month reflects 10+30=40."""
    write_fallback, _ = fallback_root
    write_fallback(30.0, record_id=str(uuid.uuid4()))
    conn = _conn(rec_rows=[(str(uuid.uuid4()), 10.0)])
    total = asyncio.run(workspace_spent_this_month_usd(WS, conn=conn, strict=True, db_spent=10.0))
    assert total == Decimal("40.000000")


def test_db_spent_shortcut_reconciles_via_pool(fallback_root):
    """Same reconcile when only a pool is held (the read opens its own workspace_scope)."""
    write_fallback, _ = fallback_root
    write_fallback(30.0, record_id=str(uuid.uuid4()))
    pool = FakePool(_conn(rec_rows=[(str(uuid.uuid4()), 10.0)]))
    total = asyncio.run(workspace_spent_this_month_usd(WS, pool=pool, strict=True, db_spent=10.0))
    assert total == Decimal("40.000000")


def test_paid_gate_denies_over_cap_in_failed_write_window(fallback_root):
    """True spend 40 >= cap 20: acheck_budget denies the call the max() shortcut used to admit."""
    write_fallback, _ = fallback_root
    write_fallback(30.0, record_id=str(uuid.uuid4()))
    conn = _conn(rec_rows=[(str(uuid.uuid4()), 10.0)], cap_usd=20.0)
    assert (
        asyncio.run(
            acheck_budget(FakePool(conn), WS, table="cost_records", conn=conn, fail_closed=True)
        )
        is False
    )
    # Pool-only route (MCP): the same denial.
    conn2 = _conn(rec_rows=[(str(uuid.uuid4()), 10.0)], cap_usd=20.0)
    assert (
        asyncio.run(acheck_budget(FakePool(conn2), WS, table="cost_records", fail_closed=True))
        is False
    )
    # Control: under the reconciled cap the gate still admits — the fix denies over-cap only.
    conn3 = _conn(rec_rows=[(str(uuid.uuid4()), 10.0)], cap_usd=50.0)
    assert (
        asyncio.run(
            acheck_budget(FakePool(conn3), WS, table="cost_records", conn=conn3, fail_closed=True)
        )
        is True
    )


def test_lost_response_write_in_both_stores_counts_once(fallback_root):
    """The SAME record_id in PG and fallback (a write that landed despite a lost response):
    dedup, never sum — 30, not 60."""
    write_fallback, _ = fallback_root
    rid = str(uuid.uuid4())
    write_fallback(30.0, record_id=rid)
    conn = _conn(rec_rows=[(rid, 30.0)])
    total = asyncio.run(workspace_spent_this_month_usd(WS, conn=conn, strict=True, db_spent=30.0))
    assert total == Decimal("30.000000")


def test_legacy_fallback_rows_without_id_always_add(fallback_root):
    """A pre-record_id fallback row cannot be matched: it always adds (never undercount)."""
    write_fallback, _ = fallback_root
    write_fallback(5.0)  # legacy row, no record_id
    conn = _conn(rec_rows=[(str(uuid.uuid4()), 10.0)])
    total = asyncio.run(workspace_spent_this_month_usd(WS, conn=conn, strict=True, db_spent=10.0))
    assert total == Decimal("15.000000")


def test_mcp_portion_and_worker_file_stay_additive(fallback_root):
    """The brain reconcile sums disjoint records; the MCP remainder of db_spent and the
    disjoint worker file add: 10 + 30 + 5 + 0.25 = 45.25."""
    write_fallback, write_worker = fallback_root
    write_fallback(30.0, record_id=str(uuid.uuid4()))
    write_worker(0.25)
    conn = _conn(rec_rows=[(str(uuid.uuid4()), 10.0)], mcp_usd=5.0)
    total = asyncio.run(workspace_spent_this_month_usd(WS, conn=conn, strict=True, db_spent=15.0))
    assert total == Decimal("45.250000")


def test_full_conn_path_sums_disjoint_stores(fallback_root):
    """The full (non-prefetched) path reconciles the same way: PG 6 + fallback 5 = 11."""
    write_fallback, _ = fallback_root
    write_fallback(5.0, record_id=str(uuid.uuid4()))
    conn = _conn(rec_rows=[(str(uuid.uuid4()), 6.0)])
    total = asyncio.run(workspace_spent_this_month_usd(WS, conn=conn, strict=True))
    assert total == Decimal("11.000000")


def test_no_fallback_leaves_the_shortcut_unchanged(fallback_root):
    """No failed writes: db_spent + worker file exactly as before (no extra PG read)."""
    _, write_worker = fallback_root
    write_worker(1.25)
    conn = _conn(rec_rows=[(str(uuid.uuid4()), 2.0)], mcp_usd=1.5)
    total = asyncio.run(workspace_spent_this_month_usd(WS, conn=conn, strict=True, db_spent=3.5))
    assert total == Decimal("4.750000")
    assert not any("cost_records" in q for q, _ in conn.executed), (
        "the fallback-free shortcut must not re-query PG"
    )


def test_unreconcilable_fallback_fails_closed(fallback_root):
    """Fallback spend with no conn/pool to reconcile against: raise, never guess low."""
    write_fallback, _ = fallback_root
    write_fallback(30.0, record_id=str(uuid.uuid4()))
    with pytest.raises(LedgerUnreadableError):
        asyncio.run(workspace_spent_this_month_usd(WS, strict=True, db_spent=10.0))
