"""PRD-100 HC-T9 (HC-R3.1): exact Decimal money/credit conservation & AST ban on float math in wallet/metering helpers."""

from __future__ import annotations

import ast
import asyncio
import json
from decimal import Decimal
from pathlib import Path

from gtm_core.metering import (
    CENT_QUANT,
    CREDIT_QUANT,
    CREDITS_PER_USD,
    USD_QUANT,
    CostRecord,
    _check_subscription_allowance,
    brain_cost_decimal,
    credits_to_usd,
    quantize_cents,
    quantize_credits,
    quantize_usd,
    to_decimal,
    usd_to_credits,
)

REPO = Path(__file__).resolve().parents[2]


def test_decimal_scales_and_1000_micro_token_conservation() -> None:
    assert USD_QUANT == Decimal("0.000001")
    assert CREDIT_QUANT == Decimal("0.0001")
    assert CENT_QUANT == Decimal("0.01")
    assert CREDITS_PER_USD == Decimal("1000")

    # Classic IEEE-754 binary float drift traps ($0.10 + $0.20 == $0.30, and $0.30 - $0.20 == $0.10 == 100.0000 credits)
    assert quantize_cents("0.1") + quantize_cents("0.2") == Decimal("0.30")

    class _SubConn:
        async def fetchrow(self, *_a):
            return {
                "status": "active",
                "current_period_end": None,
                "entitlement": "pro",
                "monthly_cost_cap_usd": 0.30,
                "plan_cost_cap_usd": 0.30,
            }

        async def fetchval(self, sql: str, *_a):
            if "FROM cost_records" in sql:
                return 0.20
            return 0.0

    # F-S2-01 regression: $0.30 cap - $0.20 spent covers exact 100.0000-credit request (float gave 99.99999999999997 < 100.0)
    assert (
        asyncio.run(
            _check_subscription_allowance(
                _SubConn(),
                "00000000-0000-4000-8000-000000000001",
                Decimal("0.0000"),
                Decimal("100.0000"),
            )
        )
        is True
    )

    # 1,000 micro-calls of $0.000003 ($0.003000 total == 3.0000 credits) and $0.00035 ($0.350000 == 350.0000 credits)
    micro_usd_sum = sum((quantize_usd("0.000003") for _ in range(1000)), Decimal("0"))
    micro_cred_sum = sum((usd_to_credits("0.000003") for _ in range(1000)), Decimal("0"))
    assert micro_usd_sum == Decimal("0.003000")
    assert micro_cred_sum == Decimal("3.0000")
    assert micro_cred_sum == micro_usd_sum * CREDITS_PER_USD
    assert credits_to_usd(micro_cred_sum) == micro_usd_sum

    mid_usd_sum = sum((quantize_usd("0.00035") for _ in range(1000)), Decimal("0"))
    mid_cred_sum = sum((usd_to_credits("0.00035") for _ in range(1000)), Decimal("0"))
    assert mid_usd_sum == Decimal("0.350000")
    assert mid_cred_sum == Decimal("350.0000")
    assert mid_cred_sum == mid_usd_sum * CREDITS_PER_USD

    # Brain cache-aware cost helper stays exact in Decimal and CostRecord.to_jsonl_dict() serializes cleanly
    cost_dec = brain_cost_decimal(
        {
            "input_tokens": 1,
            "output_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
        },
        input_usd_per_1k=Decimal("0.003"),
        output_usd_per_1k=Decimal("0.015"),
    )
    assert cost_dec == Decimal("0.000003")
    rec = CostRecord(runtime="backend", source="brain", cost_usd=cost_dec)  # type: ignore[arg-type]
    dumped = json.dumps(rec.to_jsonl_dict())
    assert json.loads(dumped)["cost_usd"] == 0.000003


def test_ast_forbids_float_calls_in_metering_math_helpers() -> None:
    metering_trees = [
        ast.parse(p.read_text(encoding="utf-8"))
        for p in sorted((REPO / "gtm_core" / "metering").glob("*.py"))
    ]
    protected_helpers = {
        "to_decimal",
        "quantize_usd",
        "quantize_credits",
        "quantize_cents",
        "usd_to_credits",
        "credits_to_usd",
        "brain_cost_decimal",
        "wallet_has_credits",
        "cap_and_spent",
        "workspace_spent_this_month_usd",
        "acheck_budget",
        "areserve_budget",
        "_effective_plan_cap_usd",
        "_check_subscription_allowance",
        "_do_reserve_on_conn",
        "_plan_left_credits",
        "_deduct_wallet_credits",
    }
    found_helpers: set[str] = set()
    offending: list[tuple[str, int]] = []
    for tree in metering_trees:
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in protected_helpers
            ):
                found_helpers.add(node.name)
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.Call)
                        and isinstance(sub.func, ast.Name)
                        and sub.func.id == "float"
                    ):
                        offending.append((node.name, sub.lineno))
    assert found_helpers == protected_helpers
    assert offending == [], (
        f"Decimal math helpers in gtm_core/metering.py call float(): {offending}"
    )
    assert to_decimal("1.2345") == Decimal("1.2345")
    assert quantize_credits("1.23456") == Decimal("1.2346")
