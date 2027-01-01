"""The brain meter records each query's cost ONCE, from the final ResultMessage (PRD 2026-10-29 M1-M3).

Replays real CLI streams recorded from the worker image (``tests/fixtures/cli_streams/``, re-recorded by
``scripts/record_cli_stream_fixtures.py``), so a change in the CLI's cost semantics shows up there.
"""

from __future__ import annotations

import logging
import math

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage
from claude_agent_sdk.types import ConversationResetMessage

from gtm_core.brain_meter import BrainMeter, estimate_usd

from .cli_streams import load

RATES = (0.003, 0.015)  # registry per-1k fallback (in, out)


def meter(**kw) -> BrainMeter:
    kw.setdefault("profile", "northwind")
    kw.setdefault("model", "claude-sonnet-5-5")
    kw.setdefault("rates", RATES)
    return BrainMeter(**kw)


def drive(m: BrainMeter, msgs: list) -> list:
    """Feed messages the way a call site does: observe each, then close the query."""
    out: list = []
    for msg in msgs:
        out += m.observe(msg)
    out += m.end_query()
    return out


def results(msgs: list) -> list[ResultMessage]:
    return [x for x in msgs if isinstance(x, ResultMessage)]


def assistant(
    mid: str | None, out_tokens: int, *, model="claude-sonnet-5-5", cc_1h=0, cc_5m=0, cr=0, inp=2
):
    usage = {
        "input_tokens": inp,
        "output_tokens": out_tokens,
        "cache_read_input_tokens": cr,
        "cache_creation_input_tokens": cc_1h + cc_5m,
        "cache_creation": {"ephemeral_5m_input_tokens": cc_5m, "ephemeral_1h_input_tokens": cc_1h},
    }
    return AssistantMessage(content=[], model=model, usage=usage, message_id=mid)


def result(total, model_usage, *, subtype="success", is_error=False) -> ResultMessage:
    return ResultMessage(
        subtype=subtype,
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=1,
        session_id="s",
        total_cost_usd=total,
        model_usage=model_usage,
    )


def mu(cost, *, inp=10, out=5, cr=0, cc=0, provider="firstParty") -> dict:
    return {
        "inputTokens": inp,
        "outputTokens": out,
        "cacheReadInputTokens": cr,
        "cacheCreationInputTokens": cc,
        "costUSD": cost,
        "provider": provider,
    }


# --- M1: one record per model per query -------------------------------------------------------------


def test_text_then_tool_is_one_record_not_two():
    msgs = load("text_then_tool")
    assert (
        sum(isinstance(x, AssistantMessage) for x in msgs) == 3
    )  # the CLI repeats the usage per block
    recs = drive(meter(), msgs)
    assert len(recs) == 1
    assert recs[0].source == "brain" and recs[0].basis == "cli"
    assert recs[0].model_or_sku == "claude-sonnet-5-5"


def test_subagent_model_has_its_own_record():
    msgs = load("with_subagent")
    recs = drive(meter(), msgs)
    by_model = {r.model_or_sku: r.cost_usd for r in recs}
    assert set(by_model) == {"claude-sonnet-5-5", "claude-haiku-5-5"}
    usage = results(msgs)[0].model_usage
    for model, cost in by_model.items():
        assert cost == pytest.approx(usage[model]["costUSD"], abs=1e-6)


@pytest.mark.parametrize("name", ["text_then_tool", "with_subagent", "budget_stop"])
def test_totals_equal_model_usage(name):
    msgs = load(name)
    recs = drive(meter(), msgs)
    assert sum(r.cost_usd for r in recs) == pytest.approx(results(msgs)[0].total_cost_usd, abs=1e-6)


def test_recorded_cost_equals_total_cost_usd_to_the_cent():
    for name in ("text_then_tool", "with_subagent", "two_turns", "budget_stop"):
        msgs = load(name)
        recs = drive(meter(), msgs)
        assert round(sum(r.cost_usd for r in recs), 2) == round(results(msgs)[-1].total_cost_usd, 2)


# --- M1: delta on a reused client -------------------------------------------------------------------


def test_second_turn_records_only_its_own_cost():
    msgs = load("two_turns")
    first, second = (r.total_cost_usd for r in results(msgs))
    m = meter()
    per_turn: list[float] = []
    for msg in msgs:
        recs = m.observe(msg)
        if recs:
            per_turn.append(sum(r.cost_usd for r in recs))
    assert per_turn == [pytest.approx(first, abs=1e-6), pytest.approx(second - first, abs=1e-6)]


def test_reset_rebaselines():
    msgs = load("two_turns")
    turn1, turn2 = (
        msgs[: msgs.index(results(msgs)[0]) + 1],
        msgs[msgs.index(results(msgs)[0]) + 1 :],
    )
    m = meter()
    drive(m, turn1)
    m.observe(ConversationResetMessage(new_conversation_id="c2", uuid="u", session_id="s"))
    # After a reset the CLI's totals restart from zero: turn 2's own total is recorded in full.
    recs = drive(m, turn2)
    assert sum(r.cost_usd for r in recs) == pytest.approx(
        results(turn2)[0].total_cost_usd, abs=1e-6
    )


def test_one_shot_client_records_the_total():
    msgs = load("two_turns")
    only_second = msgs[msgs.index(results(msgs)[0]) + 1 :]
    recs = drive(meter(), only_second)  # a fresh client has no previous total
    assert sum(r.cost_usd for r in recs) == pytest.approx(
        results(only_second)[0].total_cost_usd, abs=1e-6
    )


def test_a_total_that_went_down_is_read_as_a_reset_not_a_negative_charge():
    m = meter()
    drive(m, [result(0.5, {"claude-sonnet-5-5": mu(0.5)})])
    recs = drive(m, [result(0.2, {"claude-sonnet-5-5": mu(0.2)})])  # lower: totals restarted
    assert [r.cost_usd for r in recs] == [pytest.approx(0.2)]


# --- M2: pricing and validation ---------------------------------------------------------------------


def test_other_provider_uses_registry_rates(caplog):
    msgs = [
        assistant("m1", 1000),
        result(9.99, {"other-model": mu(9.99, inp=1000, out=1000, provider="bedrock")}),
    ]
    with caplog.at_level(logging.WARNING):
        recs = drive(meter(), msgs)
    assert recs[0].basis == "registry"
    assert recs[0].cost_usd == pytest.approx(
        1000 / 1000 * RATES[0] + 1000 / 1000 * RATES[1], abs=1e-6
    )
    assert "registry" in caplog.text


def test_zero_cost_with_tokens_falls_back_and_warns(caplog):
    msgs = [result(0.0, {"claude-sonnet-5-5": mu(0.0, inp=2000, out=0)})]
    with caplog.at_level(logging.WARNING):
        recs = drive(meter(), msgs)
    assert recs[0].basis == "registry" and recs[0].cost_usd == pytest.approx(2000 / 1000 * RATES[0])
    assert "costUSD" in caplog.text


def test_cache_write_rate_is_the_stated_one():
    one_hour = {
        "cache_creation_input_tokens": 1000,
        "cache_creation": {"ephemeral_1h_input_tokens": 1000},
    }
    five_min = {
        "cache_creation_input_tokens": 1000,
        "cache_creation": {"ephemeral_5m_input_tokens": 1000},
    }
    lump = {"cache_creation_input_tokens": 1000}
    assert estimate_usd(one_hour, RATES) == pytest.approx(1.0 * RATES[0] * 2.0)  # 1h write is 2x
    assert estimate_usd(five_min, RATES) == pytest.approx(1.0 * RATES[0] * 1.25)
    assert estimate_usd(lump, RATES) == pytest.approx(
        1.0 * RATES[0] * 1.25
    )  # no breakdown: the 5m rate
    assert estimate_usd({"cache_read_input_tokens": 1000}, RATES) == pytest.approx(RATES[0] * 0.1)


@pytest.mark.parametrize(
    "bad",
    [
        {"claude-sonnet-5-5": mu(float("nan"))},
        {"claude-sonnet-5-5": mu(float("inf"))},
        {"claude-sonnet-5-5": mu(-1.0)},
        {"claude-sonnet-5-5": {"costUSD": "0.5"}},
        {"claude-sonnet-5-5": {}},
        {"claude-sonnet-5-5": "garbage"},
    ],
)
def test_malformed_model_usage_records_an_estimated_row(bad):
    msgs = [assistant("m1", 400, cr=1000), result(0.5, bad)]
    recs = drive(meter(), msgs)
    assert len(recs) == 1 and recs[0].basis == "estimated"
    assert math.isfinite(recs[0].cost_usd) and recs[0].cost_usd > 0


def test_negative_and_nan_are_refused():
    recs = drive(meter(), [result(float("nan"), {"claude-sonnet-5-5": mu(float("nan"))})])
    assert (
        recs == []
    )  # nothing credible and no per-message usage: no row, never a silent zero or a negative


def test_missing_model_usage_estimates_from_messages():
    recs = drive(meter(), [assistant("m1", 300), result(0.01, None)])
    assert len(recs) == 1 and recs[0].basis == "estimated"


def test_two_x_boundary(caplog):
    msgs = lambda cost: [assistant("m1", 500), result(cost, {"claude-sonnet-5-5": mu(cost)})]  # noqa: E731
    kept = drive(meter(per_run_cap_usd=5.0), msgs(10.0))  # exactly 2x
    assert kept[0].basis == "cli" and kept[0].cost_usd == pytest.approx(10.0)
    with caplog.at_level(logging.WARNING):
        replaced = drive(meter(per_run_cap_usd=5.0), msgs(10.01))  # above 2x
    assert replaced[0].basis == "estimated" and replaced[0].cost_usd < 1.0
    assert "credible" in caplog.text


@pytest.mark.parametrize("cap", [None, 0, 0.0])
def test_missing_cap_disables_the_rule(cap):
    recs = drive(meter(per_run_cap_usd=cap), [result(500.0, {"claude-sonnet-5-5": mu(500.0)})])
    assert recs[0].basis == "cli" and recs[0].cost_usd == pytest.approx(500.0)


def test_budget_stop_fixture_is_not_replaced():
    msgs = load("budget_stop")
    assert results(msgs)[0].subtype == "error_max_budget_usd"
    recs = drive(meter(per_run_cap_usd=0.01), msgs)  # the step's cap: 0.0170 is within 2x
    assert recs[0].basis == "cli"
    assert sum(r.cost_usd for r in recs) == pytest.approx(results(msgs)[0].total_cost_usd, abs=1e-6)


# --- M3: no ResultMessage ---------------------------------------------------------------------------


def test_dedupe_by_message_id_keeps_the_last_usage():
    # The CLI reports a start-of-stream snapshot first (output 5), then the final value (output 400).
    msgs = [assistant("m1", 5), assistant("m1", 400), assistant("m2", 100)]
    recs = drive(meter(), msgs)
    assert len(recs) == 1
    assert recs[0].output_tokens == 500  # 400 (last of m1) + 100, not 5 + 400 + 100
    assert recs[0].input_tokens == 4  # each message id counted once


def test_estimated_row_has_basis_estimated():
    msgs = [m for m in load("text_then_tool") if not isinstance(m, ResultMessage)]
    recs = drive(meter(), msgs)
    assert len(recs) == 1 and recs[0].basis == "estimated" and recs[0].cost_usd > 0


def test_zero_token_cancel_records_nothing():
    assert drive(meter(), []) == []
    assert drive(meter(), [assistant("m1", 0, inp=0)]) == []  # no tokens at all


def test_a_message_without_an_id_still_counts_once_per_message():
    recs = drive(meter(), [assistant(None, 10), assistant(None, 10)])
    assert recs[0].output_tokens == 20


def test_a_query_after_a_result_does_not_inherit_the_previous_queries_messages():
    m = meter()
    drive(m, [assistant("m1", 100), result(0.1, {"claude-sonnet-5-5": mu(0.1)})])
    assert m.end_query() == []  # nothing left to estimate
    recs = drive(m, [assistant("m2", 7)])
    assert recs[0].output_tokens == 7


def test_the_meter_never_raises_into_the_run():
    class Weird:
        usage = object()
        model = None
        message_id = 5

    m = meter()
    assert m.observe(Weird()) == []
    assert m.observe(object()) == []
