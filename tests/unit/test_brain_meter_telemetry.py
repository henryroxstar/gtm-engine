"""ER-T1: Unit tests for BrainMeter latency/TTFT/cache telemetry and CostRecord JSONL back-compat."""

from __future__ import annotations

from dataclasses import dataclass, field

from gtm_core.brain_meter import BASIS_ESTIMATED, BrainMeter
from gtm_core.metering import CostRecord
from gtm_core.telemetry import derive_cache_hit_ratio


@dataclass
class ToolUseBlock:
    id: str
    name: str = "firecrawl_scrape"


@dataclass
class AssistantMessage:
    message_id: str | None = None
    model: str = "claude-sonnet-4-6"
    usage: dict[str, int] = field(default_factory=dict)
    content: list[object] = field(default_factory=list)


@dataclass
class ResultMessage:
    model_usage: dict[str, dict[str, object]] = field(default_factory=dict)


def test_brain_meter_records_ttft_deduped_turns_tools_and_cache_ratio() -> None:
    times = iter([0.0, 1.25, 8.40])
    meter = BrainMeter(
        profile="acme-example",
        model="claude-sonnet-4-6",
        rates=(0.003, 0.015),
        stage="research",
        clock=lambda: next(times),
    )
    meter.start_query(mcp_startup_ms=420)

    # 3 chunks sharing message_id="msg_1" -> 1 turn
    meter.observe(AssistantMessage(message_id="msg_1", content=[ToolUseBlock(id="t1")]))
    meter.observe(AssistantMessage(message_id="msg_1", content=[ToolUseBlock(id="t1")]))
    meter.observe(AssistantMessage(message_id="msg_1", content=[ToolUseBlock(id="t2")]))

    # 2 chunks sharing message_id="msg_2" -> 1 more turn (total 2), 1 new tool (total 3)
    meter.observe(AssistantMessage(message_id="msg_2", content=[ToolUseBlock(id="t3")]))
    meter.observe(AssistantMessage(message_id="msg_2", content=[ToolUseBlock(id="t3")]))

    records = meter.observe(
        ResultMessage(
            model_usage={
                "claude-sonnet-4-6": {
                    "costUSD": 0.042,
                    "inputTokens": 2000,
                    "outputTokens": 500,
                    "cacheCreationInputTokens": 0,
                    "cacheReadInputTokens": 8000,
                }
            }
        )
    )
    assert len(records) == 1
    rec = records[0]
    assert rec.mcp_startup_ms == 420
    assert rec.ttft_ms == 1250
    assert rec.turn_count == 2
    assert rec.tool_call_count == 3
    assert rec.duration_ms == 8400
    assert rec.cost_usd == 0.042
    assert (
        derive_cache_hit_ratio(
            rec.input_tokens,
            rec.cache_creation_input_tokens,
            rec.cache_read_input_tokens,
        )
        == 0.8
    )


def test_legacy_cost_record_omits_unset_telemetry_in_jsonl() -> None:
    rec = CostRecord(
        runtime="vps",
        source="brain",
        cost_usd=0.05,
        model_or_sku="claude-sonnet-4-6",
        profile="acme-example",
        attempt=2,
        input_tokens=100,
        output_tokens=50,
    )
    d = rec.to_jsonl_dict()
    assert rec.attempt == 2
    assert set(d.keys()) == {
        "tool",
        "cost_usd",
        "profile",
        "model",
        "input_tokens",
        "output_tokens",
    }


def test_cancelled_stream_estimates_and_preserves_elapsed_duration() -> None:
    times = iter([10.0, 10.75, 13.5])
    meter = BrainMeter(
        profile="acme-example",
        model="claude-sonnet-4-6",
        rates=(0.003, 0.015),
        stage="draft",
        clock=lambda: next(times),
    )
    meter.start_query(mcp_startup_ms=150)
    meter.observe(
        AssistantMessage(
            message_id="msg_cancel",
            usage={"input_tokens": 1000, "output_tokens": 200},
            content=[ToolUseBlock(id="t1")],
        )
    )
    records = meter.end_query()
    assert len(records) == 1
    assert records[0].basis == BASIS_ESTIMATED
    assert records[0].duration_ms == 3500
    assert records[0].ttft_ms == 750
    assert records[0].mcp_startup_ms == 150
    assert records[0].turn_count == 1
    assert records[0].tool_call_count == 1


def test_zero_tokens_cache_ratio_is_none_and_broken_clock_never_raises() -> None:
    assert derive_cache_hit_ratio(0, 0, 0) is None

    def _boom() -> float:
        raise RuntimeError("clock failed")

    meter = BrainMeter(
        profile="acme-example",
        model="claude-sonnet-4-6",
        rates=(0.003, 0.015),
        clock=_boom,
    )
    meter.start_query(mcp_startup_ms=100)
    assert meter.observe(AssistantMessage(message_id="m1")) == []
    records = meter.observe(
        ResultMessage(
            model_usage={
                "claude-sonnet-4-6": {
                    "costUSD": 0.01,
                    "inputTokens": 500,
                    "outputTokens": 100,
                    "cacheCreationInputTokens": 0,
                    "cacheReadInputTokens": 0,
                }
            }
        )
    )
    assert len(records) == 1
    assert records[0].duration_ms is None
    assert records[0].ttft_ms is None
    assert records[0].mcp_startup_ms == 100
