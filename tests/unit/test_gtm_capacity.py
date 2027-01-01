"""Unit tests for gtm_core.gtm_capacity and minischema NaN/Inf hardening (PRD-111 PD-T12..14, PD-T24).

All fixtures use synthetic fictional names (§R4/§R9).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from gtm_core import gtm_capacity as gc
from gtm_core import minischema

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_pdt12_founder_3_input_and_all_five_binding_constraints():
    """PD-T12 + PD-T24: 3-input founder core succeeds (0-SE never collapses SOM to 0); all 5
    binding_constraint states fire cleanly on hand-verified cases."""
    # (a) Minimal 3-input founder spec (no pod, 0 SEs) -> unconstrained_founder_target
    founder = gc.load_spec(FIXTURES / "gtm_capacity_founder_minimal.json")
    f_rep = gc.compute_capacity(founder)
    assert f_rep.binding_constraint == "unconstrained_founder_target"
    assert f_rep.som_arr == 240000.0
    assert f_rep.ceilings_arr["pov_capacity_bound"] is None  # 0-SE non-PoV never collapses SOM to 0

    # (b1) market_sam_bound: explicit_fit_sam=20 * win_rate=0.25 * acv=100k = 500k < target 1M
    sam_rep = gc.compute_capacity(
        {
            "target_arr": 1_000_000,
            "acv": 100_000,
            "sales_cycle_months": 4,
            "win_rate": 0.25,
            "cascade": {
                "tam_accounts": 200,
                "explicit_fit_sam_accounts": 20,
                "priority_wedge_sam_accounts": 12,
                "wedge_label": "Priority Regulated Wedge",
            },
            "pod": {"closers": 3, "deals_per_closer_year": 10},
        }
    )
    assert sam_rep.binding_constraint == "market_sam_bound"
    assert sam_rep.som_arr == 500_000.0
    assert sam_rep.cascade is not None
    assert sam_rep.cascade["priority_wedge_sam_accounts"] == 12

    # (b2) closer_capacity_bound: 1 closer * 6 deals * 100k = 600k < target 1M
    closer_rep = gc.compute_capacity(
        {
            "target_arr": 1_000_000,
            "acv": 100_000,
            "sales_cycle_months": 4,
            "pod": {"closers": 1, "deals_per_closer_year": 6},
        }
    )
    assert closer_rep.binding_constraint == "closer_capacity_bound"
    assert closer_rep.som_arr == 600_000.0

    # (b3) pov_capacity_bound: CRO full fixture (1 SE * 16 PoVs * 0.5 close * 100k = 800k < 1.2M)
    cro = gc.load_spec(FIXTURES / "gtm_capacity_cro_full.json")
    cro_rep = gc.compute_capacity(cro)
    assert cro_rep.binding_constraint == "pov_capacity_bound"
    assert cro_rep.som_arr == 800_000.0

    # Positive control (§R12/PD-T24): same pod with pov_required=False and pov_leads=0 is NOT pov-bound
    cro_no_pov = json.loads(json.dumps(cro))
    cro_no_pov["pod"]["pov_required"] = False
    cro_no_pov["pod"]["pov_leads"] = 0
    no_pov_rep = gc.compute_capacity(cro_no_pov)
    assert no_pov_rep.binding_constraint == "unconstrained_founder_target"
    assert no_pov_rep.som_arr == 1_200_000.0

    # (b4) pipeline_generation_bound: 25 weekly touches -> 52 meetings/yr -> 20.8 SQLs -> 4.16 wins * 100k = 416k
    pipe_rep = gc.compute_capacity(
        {
            "target_arr": 1_000_000,
            "acv": 100_000,
            "sales_cycle_months": 4,
            "win_rate": 0.20,
            "yields": {"meeting_to_sql": 0.40, "touches_per_first_meeting": 25},
            "pod": {"closers": 3, "deals_per_closer_year": 10, "max_weekly_outbound_touches": 25},
        }
    )
    assert pipe_rep.binding_constraint == "pipeline_generation_bound"
    assert pipe_rep.som_arr == pytest.approx(416_000.0)


def test_pdt13_pdt24_build_cutoffs_cycles_0_6_12_18_and_month6_reality_check():
    """PD-T13 + PD-T24: 12 - sales_cycle cutoffs across {0, 6, 12, 18} + closers=0 + Month-6 check."""
    # Cycle = 0 months -> cutoff Month 12, closes immediately every month
    c0 = gc.compute_capacity(
        {
            "target_arr": 600_000,
            "acv": 50_000,
            "sales_cycle_months": 0,
            "pod": {"closers": 2, "deals_per_closer_year": 10},
        }
    )
    assert c0.in_year_build_cutoff_month == 12
    assert c0.build_mode == "in_year"
    assert c0.year1_new_outbound_closed_arr == pytest.approx(600_000.0)

    # Cycle = 6 months -> cutoff Month 6; Month-6 closed ARR is 0 while open pipeline equals full Year-1 pipeline!
    c6 = gc.compute_capacity(
        {"target_arr": 600_000, "acv": 100_000, "sales_cycle_months": 6, "win_rate": 0.25}
    )
    assert c6.in_year_build_cutoff_month == 6
    assert c6.month_6_expected_closed_arr == 0.0
    assert c6.month_6_required_open_pipeline == pytest.approx(2_400_000.0)
    # PD-T24 positive control: Months 7..12 open 0 in-year-closeable pipeline; Months 7..12 realize the closed ARR
    assert all(row.pipeline_opened_arr == 0.0 for row in c6.trajectory[6:])
    assert c6.trajectory[11].cumulative_closed_arr == pytest.approx(600_000.0)

    # Cycle = 12 and 18 months (and closers = 0) -> cutoff 0, year1_closed=0, 52-week Year-2 carry, null payback/burn
    for spec in (
        {
            "target_arr": 1_000_000,
            "acv": 100_000,
            "sales_cycle_months": 12,
            "win_rate": 0.20,
            "pnl": {"payroll_annual": 200_000},
        },
        {
            "target_arr": 1_000_000,
            "acv": 100_000,
            "sales_cycle_months": 18,
            "win_rate": 0.20,
            "pnl": {"payroll_annual": 200_000},
        },
        {
            "target_arr": 1_000_000,
            "acv": 100_000,
            "sales_cycle_months": 4,
            "win_rate": 0.20,
            "pod": {"closers": 0},
            "pnl": {"payroll_annual": 200_000},
        },
    ):
        rep = gc.compute_capacity(spec)
        assert rep.in_year_build_cutoff_month == 0
        assert rep.build_mode == "year2_carry"
        assert rep.year1_new_outbound_closed_arr == 0.0
        assert rep.weekly_pipeline_added == pytest.approx(5_000_000.0 / 52.0, rel=1e-3)
        assert rep.pnl is not None
        assert rep.pnl["cac_payback_months"] is None
        assert rep.pnl["burn_multiple"] is None
        assert rep.pnl["reason"] == "no_in_year_closed_arr"


def test_pdt14_nan_inf_refusal_pnl_markets_schema_and_json_md_agreement(tmp_path, capsys):
    """PD-T14: NaN/±Infinity and invalid bounds exit 2; --schema valid; --out JSON agrees with --markdown."""
    # minischema rejects NaN and ±Infinity directly
    assert minischema.validate(
        {"x": math.nan}, {"type": "object", "properties": {"x": {"type": "number"}}}
    )
    assert minischema.validate(
        {"x": math.inf}, {"type": "object", "properties": {"x": {"type": "number"}}}
    )
    assert minischema.validate(
        {"x": -math.inf}, {"type": "object", "properties": {"x": {"type": "number"}}}
    )

    # CLI refuses NaN / Infinity / invalid bounds / bool-as-number / missing acv with exit 2
    bad_payloads = [
        '{"target_arr": NaN, "acv": 50000, "sales_cycle_months": 3}',
        '{"target_arr": Infinity, "acv": 50000, "sales_cycle_months": 3}',
        '{"target_arr": -Infinity, "acv": 50000, "sales_cycle_months": 3}',
        json.dumps({"target_arr": 100000, "acv": 50000, "sales_cycle_months": 3, "win_rate": 0}),
        json.dumps({"target_arr": 100000, "acv": 50000, "sales_cycle_months": 3, "win_rate": 1.5}),
        json.dumps({"target_arr": 100000, "acv": 50000, "sales_cycle_months": -1}),
        json.dumps(
            {"target_arr": 100000, "acv": 50000, "sales_cycle_months": 3, "pod": {"closers": True}}
        ),
        json.dumps({"target_arr": 100000, "sales_cycle_months": 3}),
    ]
    for idx, raw in enumerate(bad_payloads):
        p = tmp_path / f"bad_{idx}.json"
        p.write_text(raw, encoding="utf-8")
        assert gc.main(["--spec", str(p)]) == 2, raw
        capsys.readouterr()

    # --schema prints valid JSON schema
    assert gc.main(["--schema"]) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["required"] == ["target_arr", "acv", "sales_cycle_months"]

    # CRO full fixture: --out JSON agrees with --markdown verbatim (§R14)
    out_json = tmp_path / "out" / "cro-capacity.json"
    rc = gc.main(
        [
            "--spec",
            str(FIXTURES / "gtm_capacity_cro_full.json"),
            "--out",
            str(out_json),
            "--markdown",
        ]
    )
    assert rc == 0
    md = capsys.readouterr().out
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert f"${data['target_arr']:,.2f}" in md
    assert f"${data['som_arr']:,.2f}" in md
    assert f"`{data['binding_constraint']}`" in md
    assert f"{data['pnl']['cac_payback_months']} months" in md
    assert f"{data['pnl']['burn_multiple']}x" in md
    # 3x3 territory tiering caps Tier-1 accounts across 2 closers * 12 = 24
    assert sum(m["tier1_allocated_accounts"] for m in data["markets"]) == 24
    assert data["markets"][0]["name"] == "Singapore"
    assert data["markets"][0]["tier"] == "Tier 1"


def test_rt06_i3_m3_m5_m6_extremes_markdown_parity_and_edge_controls(tmp_path, capsys):
    """Regressions: extreme finite JSON exits 2 (not InvalidOperation), Markdown includes cascade,
    ceilings_arr, net_burn_annual & trajectory, closers=0 allocates 0 Tier-1, fractional cycle parity."""
    # RT-06: extreme finite floats exit 2 cleanly
    extreme = tmp_path / "extreme.json"
    extreme.write_text(
        json.dumps({"target_arr": 1e30, "acv": 1e-25, "sales_cycle_months": 6}),
        encoding="utf-8",
    )
    assert gc.main(["--spec", str(extreme)]) == 2
    assert "Error:" in capsys.readouterr().err

    # I3: Markdown renders cascade, ceilings, net_burn_annual, and Month 1-12 trajectory
    cro_rep = gc.compute_capacity(gc.load_spec(FIXTURES / "gtm_capacity_cro_full.json"))
    md = gc.render_markdown(cro_rep)
    assert "## Capacity Ceilings" in md
    assert "## Addressable Market Cascade" in md
    assert "**Net Burn (Annual):**" in md
    assert "## Month 1-12 Pipeline & Closed ARR Trajectory" in md
    assert "| M6 |" in md and "| M12 |" in md

    # M3: fractional sales_cycle_months=4.5 weekly build aligns with int(build_window)=7 months
    frac = gc.compute_capacity(
        {
            "target_arr": 700000,
            "acv": 100000,
            "sales_cycle_months": 4.5,
            "win_rate": 0.25,
            "pod": {"closers": 2, "deals_per_closer_year": 10, "touches_per_closer_week": 100},
        }
    )
    assert frac.in_year_build_cutoff_month == 7
    assert frac.weekly_pipeline_added == round(2800000 / (7 * 52 / 12), 2)

    # M4: small win_rate=0.004 preserved (not rounded to 0.0)
    small_wr = gc.compute_capacity(
        {"target_arr": 100000, "acv": 50000, "sales_cycle_months": 3, "win_rate": 0.004}
    )
    assert small_wr.win_rate == 0.004
    assert "0.40%" in gc.render_markdown(small_wr)

    # M5: closers=0 allocates 0 Tier-1 accounts
    zero_closers = gc.compute_capacity(
        {
            "target_arr": 500000,
            "acv": 50000,
            "sales_cycle_months": 6,
            "pod": {"closers": 0},
            "markets": [{"name": "Singapore", "macro_score": 90, "micro_intent_score": 90}],
        }
    )
    assert zero_closers.markets[0].tier1_allocated_accounts == 0
