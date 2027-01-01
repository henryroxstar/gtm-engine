"""The Postgres cost tables this contract writes — the internal column allowlist."""

from __future__ import annotations

from typing import Any

__all__ = [
    "_PG_TABLES",
]


_PG_TABLES: dict[str, dict[str, Any]] = {
    "cost_records": {
        "ts_col": "recorded_at",
        "columns": (
            "workspace_id",
            "profile_name",
            "run_id",
            "stage",
            "model",
            "input_tokens",
            "output_tokens",
            "cost_usd_v2",
            "agent_id",
            "basis",
            "attempt",
            "record_id",
            "duration_ms",
            "ttft_ms",
            "mcp_startup_ms",
            "turn_count",
            "tool_call_count",
            "cache_read_tokens",
            "cache_write_tokens",
            "lease_epoch",
            "node_id",  # PRD-117 CH-R4
        ),
    },
    "mcp_calls": {
        "ts_col": "called_at",
        "columns": (
            "workspace_id",
            "api_key_id",
            "tool_name",
            "profile_name",
            "model",
            "prompt_tokens",
            "completion_tokens",
            "cost_usd_v2",
        ),
    },
    "unified_metering_log": {
        "ts_col": "recorded_at",
        "columns": (
            "workspace_id",
            "runtime",
            "tool_name",
            "cost_credits",
            "profile_name",
            "model",
            "prompt_tokens",
            "completion_tokens",
            "cost_usd_v2",
            "run_id",
            "api_key_id",
            "agent_id",
            "duration_ms",
        ),
    },
}
