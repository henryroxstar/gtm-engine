"""CostRecord (the canonical schema), the cache-aware brain cost, and rate resolution."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from .money import (
    _CACHE_READ_DEC,
    _CACHE_WRITE_DEC,
    _THOUSAND_DEC,
    USD_QUANT,
    quantize_usd,
    to_decimal,
)

if TYPE_CHECKING:
    from gtm_core.models import ModelSpec

__all__ = [
    "_DEFAULT_INPUT_USD_PER_1K",
    "_DEFAULT_OUTPUT_USD_PER_1K",
    "_utc_now_iso",
    "CostRecord",
    "brain_cost_decimal",
    "brain_cost_usd",
    "resolve_rates",
]


_DEFAULT_INPUT_USD_PER_1K = 0.003


_DEFAULT_OUTPUT_USD_PER_1K = 0.015


def _utc_now_iso() -> str:
    """Current UTC time as an ISO-8601 string with a trailing ``Z`` (matches Ledgers)."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class CostRecord:
    """One metered call — the canonical shape every runtime/source produces."""

    runtime: str  # "vps" | "backend" | "mcp"
    source: str  # "brain" | "deepseek" | "vision" | "higgsfield" | "elevenlabs" | ...
    cost_usd: float
    cost_credits: float | None = None
    model_or_sku: str | None = None
    op: str | None = None
    profile: str | None = None
    workspace_id: str | None = None
    user_id: str | None = None
    api_key_id: str | None = None  # MCP only (mcp_calls.api_key_id)
    run_id: str | None = None
    stage: str | None = None
    agent_id: str | None = None  # backend only (A4 attribution; never in JSONL)
    attempt: int = 1  # which claim attempt wrote this row (PRD-101 PI-R2.1; cost_records only)
    lease_epoch: int | None = None  # worker fencing token (PRD-113 F-R5; cost_records only)
    node_id: str | None = None  # the pack node that spent it (PRD-117 CH-R4; cost_records only)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    units: float | None = (
        None  # e.g. units=1 unit_kind="video_5s" / units=18000 unit_kind="tts_char"
    )
    unit_kind: str | None = None
    basis: str | None = (
        None  # brain rows: how the cost was derived, "cli" | "registry" | "estimated"
    )
    ts: str | None = None  # filled by the sink at write time if None
    extra: dict[str, Any] = field(
        default_factory=dict
    )  # source-specific notes (e.g. credit-estimate)
    record_id: str | None = None
    duration_ms: int | None = None
    ttft_ms: int | None = None
    mcp_startup_ms: int | None = None
    turn_count: int = 0
    tool_call_count: int = 0

    def to_jsonl_dict(self) -> dict[str, Any]:
        """Project to the exact JSONL shape the existing costs.jsonl readers consume."""
        out: dict[str, Any] = {
            "tool": self.source,
            "cost_usd": float(quantize_usd(self.cost_usd)),
        }
        for attr, out_key in (
            ("ts", "ts"),
            ("profile", "profile"),
            ("op", "op"),
            ("model_or_sku", "model"),
            ("run_id", "run_id"),
            ("stage", "stage"),
            ("input_tokens", "input_tokens"),
            ("output_tokens", "output_tokens"),
            ("cache_creation_input_tokens", "cache_creation_input_tokens"),
            ("cache_read_input_tokens", "cache_read_input_tokens"),
            ("turn_count", "turn_count"),
            ("tool_call_count", "tool_call_count"),
            ("unit_kind", "unit_kind"),
            ("basis", "basis"),
            ("record_id", "record_id"),
        ):
            val = getattr(self, attr)
            if val:
                out[out_key] = val
        for attr in ("units", "duration_ms", "ttft_ms", "mcp_startup_ms"):
            val = getattr(self, attr)
            if val is not None:
                out[attr] = val
        for k, v in self.extra.items():
            out.setdefault(k, v)
        return out


def brain_cost_decimal(
    usage: dict | None,
    *,
    input_usd_per_1k: float | Decimal | str,
    output_usd_per_1k: float | Decimal | str,
) -> Decimal:
    """Exact ``Decimal`` token→USD helper quantized to ``NUMERIC(10,6)`` (``0.000001``)."""
    u = usage or {}
    input_tokens = Decimal(int(u.get("input_tokens", 0) or 0))
    output_tokens = Decimal(int(u.get("output_tokens", 0) or 0))
    cache_creation = Decimal(int(u.get("cache_creation_input_tokens", 0) or 0))
    cache_read = Decimal(int(u.get("cache_read_input_tokens", 0) or 0))
    r_in = to_decimal(input_usd_per_1k)
    r_out = to_decimal(output_usd_per_1k)
    raw = (
        input_tokens + cache_creation * _CACHE_WRITE_DEC + cache_read * _CACHE_READ_DEC
    ) / _THOUSAND_DEC * r_in + output_tokens / _THOUSAND_DEC * r_out
    return raw.quantize(USD_QUANT, rounding=ROUND_HALF_UP)


def brain_cost_usd(
    usage: dict | None,
    *,
    input_usd_per_1k: float,
    output_usd_per_1k: float,
) -> float:
    """Cache-aware token→USD for an Anthropic brain call."""
    return float(
        brain_cost_decimal(
            usage,
            input_usd_per_1k=input_usd_per_1k,
            output_usd_per_1k=output_usd_per_1k,
        )
    )


def resolve_rates(
    spec: ModelSpec | None,
    *,
    env_input: str,
    env_output: str,
) -> tuple[float, float]:
    """Resolve (input, output) per-1k rates."""

    spec_in = getattr(spec, "input_usd_per_1k", None)
    spec_out = getattr(spec, "output_usd_per_1k", None)
    r_in = float(
        os.getenv(env_input) or (spec_in if spec_in is not None else _DEFAULT_INPUT_USD_PER_1K)
    )
    r_out = float(
        os.getenv(env_output) or (spec_out if spec_out is not None else _DEFAULT_OUTPUT_USD_PER_1K)
    )
    return r_in, r_out
