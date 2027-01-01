"""JSON Schema and Markdown renderer for :mod:`gtm_core.gtm_capacity` (PRD-111 PD-R7, §R14)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .gtm_capacity import CapacityReport

SPEC_SCHEMA: dict = {
    "type": "object",
    "required": ["target_arr", "acv", "sales_cycle_months"],
    "additionalProperties": False,
    "properties": {
        "label": {"type": "string", "minLength": 1},
        "plan_year": {"type": "integer", "minimum": 2020, "maximum": 2100},
        "target_arr": {"type": "number", "exclusiveMinimum": 0},
        "acv": {"type": "number", "exclusiveMinimum": 0},
        "sales_cycle_months": {"type": "number", "minimum": 0, "maximum": 24},
        "win_rate": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
        "yields": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "meeting_to_sql": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                "touches_per_first_meeting": {"type": "number", "exclusiveMinimum": 0},
                "source": {"type": "string", "minLength": 1},
            },
        },
        "cascade": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "tam_accounts": {"type": "integer", "minimum": 0},
                "explicit_fit_sam_accounts": {"type": "integer", "minimum": 0},
                "priority_wedge_sam_accounts": {"type": "integer", "minimum": 0},
                "wedge_label": {"type": "string", "minLength": 1},
            },
        },
        "pod": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "closers": {"type": "integer", "minimum": 0},
                "deals_per_closer_year": {"type": "number", "exclusiveMinimum": 0},
                "pov_required": {"type": "boolean"},
                "pov_leads": {"type": "integer", "minimum": 0},
                "povs_per_lead_year": {"type": "number", "exclusiveMinimum": 0},
                "pov_to_close_rate": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                "max_weekly_outbound_touches": {"type": "number", "minimum": 0},
                "touches_per_closer_week": {"type": "number", "exclusiveMinimum": 0},
            },
        },
        "pnl": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "payroll_annual": {"type": "number", "minimum": 0},
                "tools_annual": {"type": "number", "minimum": 0},
                "events_annual": {"type": "number", "minimum": 0},
                "net_burn_annual": {"type": "number", "minimum": 0},
            },
        },
        "tier1_cap_per_closer": {"type": "integer", "minimum": 1},
        "macro_weight": {"type": "number", "minimum": 0, "maximum": 1},
        "markets": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "macro_score", "micro_intent_score"],
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "macro_score": {"type": "number", "minimum": 0, "maximum": 100},
                    "micro_intent_score": {"type": "number", "minimum": 0, "maximum": 100},
                    "addressable_accounts": {"type": "integer", "minimum": 0},
                },
            },
        },
    },
}


def _fmt_money(val: object) -> str:
    return f"${float(val):,.2f}" if isinstance(val, (int, float)) else "N/A"


def render_markdown(report: CapacityReport) -> str:
    """Render ``report`` as executive Markdown quoting exact figures from the dataclass (§R14)."""
    wr_pct = report.win_rate * 100
    wr_str = f"{wr_pct:.2f}%" if wr_pct < 1 else f"{wr_pct:.1f}%"
    lines = [
        f"# {report.label} ({report.plan_year})",
        "",
        "## Core Capacity & Constraint Summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Target ARR | ${report.target_arr:,.2f} ({report.target_deals} deals @ ${report.acv:,.2f} ACV) |",
        f"| Capacity-Capped SOM ARR | ${report.som_arr:,.2f} ({report.som_deals:.2f} deals) |",
        f"| Binding Constraint | `{report.binding_constraint}` |",
        f"| Sales Cycle / Win Rate | {report.sales_cycle_months:.1f} months / {wr_str} |",
        f"| In-Year Pipeline Cutoff | Month {report.in_year_build_cutoff_month} (`{report.build_mode}`) |",
        f"| Year-1 New Outbound Closed ARR | ${report.year1_new_outbound_closed_arr:,.2f} |",
        f"| Required Open Pipeline (Year Target) | ${report.required_pipeline_arr:,.2f} |",
        f"| Month-6 Reality Check | ${report.month_6_expected_closed_arr:,.2f} closed / ${report.month_6_required_open_pipeline:,.2f} open pipeline |",
        "",
        "## Capacity Ceilings",
        "",
        "| Ceiling | Annual ARR Cap |",
        "|---|---|",
    ]
    for cname, cval in report.ceilings_arr.items():
        if cval is not None:
            lines.append(f"| `{cname}` | ${cval:,.2f} |")
    if report.cascade:
        wlabel = str(report.cascade.get("wedge_label") or "Priority Wedge Sub-SAM")
        lines += [
            "",
            "## Addressable Market Cascade",
            "",
            "| Layer | Accounts | ARR Potential |",
            "|---|---|---|",
            f"| TAM | {report.cascade.get('tam_accounts') if report.cascade.get('tam_accounts') is not None else 'N/A'} | {_fmt_money(report.cascade.get('tam_arr'))} |",
            f"| Explicit-Fit SAM | {report.cascade.get('explicit_fit_sam_accounts') if report.cascade.get('explicit_fit_sam_accounts') is not None else 'N/A'} | {_fmt_money(report.cascade.get('explicit_fit_sam_arr'))} |",
            f"| {wlabel} | {report.cascade.get('priority_wedge_sam_accounts') if report.cascade.get('priority_wedge_sam_accounts') is not None else 'N/A'} | {_fmt_money(report.cascade.get('priority_wedge_sam_arr'))} |",
        ]
    lines += [
        "",
        "## Weekly Backward Activity Math",
        f"_Yield provenance: {report.yield_source}_",
        "",
        f"- **Weekly Pipeline Added:** ${report.weekly_pipeline_added:,.2f}",
        f"- **Weekly SQLs:** {report.weekly_sqls:.2f}",
        f"- **Weekly First Meetings:** {report.weekly_first_meetings:.2f}",
        f"- **Weekly Outbound Touches:** {report.weekly_outbound_touches:.2f}",
    ]
    if report.pnl:
        payback = (
            f"{report.pnl['cac_payback_months']} months"
            if report.pnl["cac_payback_months"] is not None
            else f"N/A ({report.pnl['reason']})"
        )
        burn = (
            f"{report.pnl['burn_multiple']}x"
            if report.pnl["burn_multiple"] is not None
            else f"N/A ({report.pnl['reason']})"
        )
        lines += [
            "",
            "## Pod P&L & Efficiency",
            "",
            f"- **Fully-Loaded Pod Cost:** {_fmt_money(report.pnl['total_pod_cost_annual'])}",
            f"- **Net Burn (Annual):** {_fmt_money(report.pnl['net_burn_annual'])}",
            f"- **CAC Payback:** {payback}",
            f"- **Burn Multiple:** {burn}",
        ]
    if report.markets:
        lines += [
            "",
            "## 3x3 Territory Prioritization",
            "",
            "| Market | Macro | Micro Intent | Composite | Tier | Tier-1 Cap Alloc |",
            "|---|---|---|---|---|---|",
        ]
        for m in report.markets:
            lines.append(
                f"| {m.name} | {m.macro_score:.1f} | {m.micro_intent_score:.1f} | "
                f"{m.composite_score:.1f} | {m.tier} | {m.tier1_allocated_accounts} |"
            )
    if report.trajectory:
        lines += [
            "",
            "## Month 1-12 Pipeline & Closed ARR Trajectory",
            "",
            "| Month | Opened Pipeline | Cum. Opened | Closed ARR | Cum. Closed | Open Pipeline |",
            "|---|---|---|---|---|---|",
        ]
        for row in report.trajectory:
            lines.append(
                f"| M{row.month} | ${row.pipeline_opened_arr:,.2f} | "
                f"${row.cumulative_pipeline_opened_arr:,.2f} | ${row.closed_arr:,.2f} | "
                f"${row.cumulative_closed_arr:,.2f} | ${row.open_pipeline_arr:,.2f} |"
            )
    return "\n".join(lines) + "\n"
