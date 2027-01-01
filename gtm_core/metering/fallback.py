"""The disjoint PG-failure ledger (costs_pg_fallback.jsonl)."""

from __future__ import annotations

import json
from pathlib import Path

from .record import CostRecord

__all__ = [
    "_pg_fallback_path",
    "_append_pg_fallback",
    "workspace_pg_fallback_month_usd",
    "workspace_pg_fallback_run_total",
    "workspace_pg_fallback_month_rows",
    "workspace_pg_fallback_run_rows",
]


def _pg_fallback_path(workspace_id: str | None) -> Path | None:
    """One workspace's disjoint PG-failure ledger."""
    if not workspace_id:
        return None
    from gtm_core.paths import workspace_content_root

    return workspace_content_root(workspace_id) / "costs_pg_fallback.jsonl"


def _append_pg_fallback(rec: CostRecord) -> None:
    """Append one failed-PG-write cost row in the exact shape the costs.jsonl readers consume."""
    path = _pg_fallback_path(rec.workspace_id)
    if path is None:
        return
    from gtm_core.append_only import append

    append(path, json.dumps(rec.to_jsonl_dict()) + "\n", torn="terminate", fsync=True)


def workspace_pg_fallback_month_usd(workspace_id: str, *, strict: bool = False) -> float:
    """This month's spend in the workspace's ``costs_pg_fallback.jsonl`` (0.0 when absent)."""
    from gtm_core.ledgers import sum_month_costs

    path = _pg_fallback_path(workspace_id)
    if path is None or not path.is_file():
        return 0.0
    return sum_month_costs(path, strict=strict)


def workspace_pg_fallback_run_total(
    workspace_id: str, run_id: str, *, strict: bool = True
) -> float:
    """One run's spend in the workspace's ``costs_pg_fallback.jsonl`` (0.0 when absent)."""
    from gtm_core.ledgers import sum_run_costs

    path = _pg_fallback_path(workspace_id)
    if path is None or not path.is_file():
        return 0.0
    return sum_run_costs(path, run_id, strict=strict)


def workspace_pg_fallback_month_rows(workspace_id: str, *, strict: bool = False) -> list[dict]:
    """This month's fallback rows, one dict each (empty when absent)."""
    from gtm_core.ledger_reads import month_cost_rows

    path = _pg_fallback_path(workspace_id)
    if path is None or not path.is_file():
        return []
    return month_cost_rows(path, strict=strict)


def workspace_pg_fallback_run_rows(
    workspace_id: str, run_id: str, *, strict: bool = True
) -> list[dict]:
    """One run's fallback rows, one dict each (empty when absent)."""
    from gtm_core.ledger_reads import run_cost_rows

    path = _pg_fallback_path(workspace_id)
    if path is None or not path.is_file():
        return []
    return run_cost_rows(path, run_id, strict=strict)
