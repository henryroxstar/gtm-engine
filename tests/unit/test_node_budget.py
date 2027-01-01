"""PRD-080 BL-R6 / T6 (pure half): one place computes a node's budget.

F-31: every node used to be handed the FULL $10 session cap (``agent/session.py``'s
``max_budget_usd``), so a run admitted for $2 could spend $10 on one step. The brain's budget for a
node is now the smallest of the session cap, the run ceiling minus what the run has already spent
(``cost_records`` AND the workers' file ledger), and what the workspace can pay — never below the
$0.25 floor, because a node given $0 fails on its first token and is told nothing useful.
"""

from __future__ import annotations

import math

import pytest

from gtm_core.spend_protection import NODE_BUDGET_FLOOR_USD, resolve_node_budget_usd


def test_the_floor_is_a_quarter_dollar():
    assert NODE_BUDGET_FLOOR_USD == 0.25


def test_a_fresh_run_gets_the_smaller_of_session_cap_and_ceiling():
    # Nothing spent yet: the $5 ceiling, not the $10 session cap, bounds the first node.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0
    ) == pytest.approx(5.0)
    # A ceiling above the session cap: the session cap still wins.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=25.0, run_spent_usd=0.0
    ) == pytest.approx(10.0)


def test_spend_so_far_shrinks_the_next_node_not_the_session_cap():
    # $3.10 already spent of a $5 ceiling: the next node may spend $1.90, not $10.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=3.10
    ) == pytest.approx(1.90)


def test_worker_spend_counts_the_same_as_brain_spend():
    # The caller passes ONE spend figure that already includes the file ledger (worker rows);
    # $2 of brain + $2.50 of worker spend leaves $0.50 of a $5 ceiling.
    brain, worker = 2.0, 2.50
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=brain + worker
    ) == pytest.approx(0.50)


def test_what_the_workspace_can_pay_is_the_third_bound():
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0, payable_usd=1.25
    ) == pytest.approx(1.25)
    # None means "not known here" and never widens or narrows the other two bounds.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=1.0, payable_usd=None
    ) == pytest.approx(4.0)


def test_at_or_over_the_ceiling_the_floor_holds():
    # Payable unknown here: at/over the ceiling the floor holds. The known-payable cases
    # (including payable=0.0) live in test_payable_below_the_floor_clamps_to_payable —
    # PRD-101 KR1 clamps a known payable of $0.00 to $0.00, the floor never lifts above it.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=5.0
    ) == pytest.approx(NODE_BUDGET_FLOOR_USD)
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=7.5
    ) == pytest.approx(NODE_BUDGET_FLOOR_USD)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -1.0])
def test_a_non_finite_or_negative_cap_is_never_unlimited(bad):
    # A broken session cap or ceiling must not become "no budget"; the other finite bound holds.
    assert resolve_node_budget_usd(
        session_cap_usd=bad, run_ceiling_usd=5.0, run_spent_usd=0.0
    ) == pytest.approx(5.0)
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=bad, run_spent_usd=0.0
    ) == pytest.approx(10.0)
    out = resolve_node_budget_usd(session_cap_usd=bad, run_ceiling_usd=bad, run_spent_usd=0.0)
    assert math.isfinite(out) and out == pytest.approx(NODE_BUDGET_FLOOR_USD)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -2.0])
def test_a_non_finite_or_negative_spend_reads_as_nothing_spent_or_everything(bad):
    out = resolve_node_budget_usd(session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=bad)
    assert math.isfinite(out) and NODE_BUDGET_FLOOR_USD <= out <= 5.0


def test_a_non_finite_payable_never_widens_the_budget():
    # A broken payable reads as $0 payable (conservative), and PRD-101 KR1 clamps the budget
    # to it: $0.00, never the floor lifted above a known payable. Never widens past the ceiling.
    for bad in (math.nan, math.inf, -1.0):
        out = resolve_node_budget_usd(
            session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0, payable_usd=bad
        )
        assert math.isfinite(out) and out == pytest.approx(0.0)


def test_payable_below_the_floor_clamps_to_payable():
    """PRD-101 KR1 / PI-R1.2: ``max_budget_usd <= remaining_payable_usd`` across all stages.

    The $0.25 floor (PRD-080 BL-R6) must never lift a node's budget ABOVE what the workspace
    can pay: when the known payable headroom is below the floor, the payable clamp wins.
    """
    # A $0.10 wallet hands the node $0.10, not the $0.25 floor.
    out = resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0, payable_usd=0.10
    )
    assert out <= 0.10
    assert out == pytest.approx(0.10)
    # Zero payable is zero budget — the guard stops the run; the floor never lifts it above $0.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0, payable_usd=0.0
    ) == pytest.approx(0.0)
    # A two-node frontier splits a small headroom: each node gets its share, not the floor.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0,
        run_ceiling_usd=5.0,
        run_spent_usd=0.40,
        payable_usd=0.30,
        frontier_size=2,
    ) == pytest.approx(0.15)
    # At or above the floor the payable bound clamps exactly as before (behavior unchanged).
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0, payable_usd=0.25
    ) == pytest.approx(0.25)
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=0.0, payable_usd=3.0
    ) == pytest.approx(3.0)
    # Unknown payable: with no finite bound left the floor still holds (PRD-080 BL-R6).
    assert resolve_node_budget_usd(
        session_cap_usd=math.inf, run_ceiling_usd=math.inf, run_spent_usd=0.0, payable_usd=None
    ) == pytest.approx(NODE_BUDGET_FLOOR_USD)


def test_a_broken_payable_and_broken_spend_still_clamp_to_zero_payable():
    # Both figures broken: payable reads as $0 (conservative) and spend as everything spent;
    # KR1's payable clamp still wins over the floor — a broken ledger narrows, never widens.
    out = resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=math.nan, payable_usd=math.nan
    )
    assert math.isfinite(out) and out == pytest.approx(0.0)


def test_payable_is_already_net_of_the_runs_own_spend():
    """PRD-115 BH-R1 (data M2): a $2.50 wallet that spent $1.80 has $0.70 left to pay.

    ``compute_payable_headroom_usd`` returns that $0.70; taking the $1.80 off a second time
    left the next stage $0.00.
    """
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=1.80, payable_usd=0.70
    ) == pytest.approx(0.70)


def test_a_frontier_splits_both_the_ceiling_remainder_and_the_payable_amount():
    # Payable is the tighter bound: two nodes get $0.35 each.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0,
        run_ceiling_usd=5.0,
        run_spent_usd=1.80,
        payable_usd=0.70,
        frontier_size=2,
    ) == pytest.approx(0.35)
    # The ceiling is the tighter bound: $2 left under it is $0.50 for each of four nodes.
    assert resolve_node_budget_usd(
        session_cap_usd=10.0,
        run_ceiling_usd=5.0,
        run_spent_usd=3.0,
        payable_usd=100.0,
        frontier_size=4,
    ) == pytest.approx(0.50)
    # The session cap is per node and is not split.
    assert resolve_node_budget_usd(
        session_cap_usd=1.0, run_ceiling_usd=25.0, run_spent_usd=0.0, frontier_size=2
    ) == pytest.approx(1.0)


@pytest.mark.parametrize("size", [0, -3])
def test_a_frontier_below_one_reads_as_one_node(size):
    assert resolve_node_budget_usd(
        session_cap_usd=10.0, run_ceiling_usd=5.0, run_spent_usd=1.0, frontier_size=size
    ) == pytest.approx(4.0)
