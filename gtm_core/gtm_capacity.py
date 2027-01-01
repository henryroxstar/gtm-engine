"""Deterministic GTM capacity, quota, build-window, and territory engine (PRD-111 PD-R7, §R14).

Pure stdlib + ``gtm_core.minischema`` only; zero network, zero writes outside explicit ``--out``.

Progressive intake: requires only 3 core numbers (``target_arr``, ``acv``, ``sales_cycle_months``)
for solo founders, while optionally modeling full CRO cascades (``TAM -> Explicit-Fit SAM ->
Priority-Wedge Sub-SAM -> Capacity-Capped SOM``), pod bottlenecks (closer vs PoV vs pipeline
generation), Month-6 Reality Check trajectories, P&L payback/burn multiple, and 3x3 territory tiers.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from . import minischema
from .errors import ValidationError
from .gtm_capacity_render import SPEC_SCHEMA, render_markdown

BINDING_CONSTRAINTS: tuple[str, ...] = (
    "unconstrained_founder_target",
    "market_sam_bound",
    "closer_capacity_bound",
    "pov_capacity_bound",
    "pipeline_generation_bound",
)


def _d(value: object) -> Decimal:
    return Decimal(str(value))


def _q2(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _q1(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _reject_constant(token: str) -> None:
    raise ValidationError(f"non-finite JSON constant not allowed: {token!r}")


@dataclass(frozen=True)
class MonthRow:
    month: int
    pipeline_opened_arr: float
    cumulative_pipeline_opened_arr: float
    closed_arr: float
    cumulative_closed_arr: float
    open_pipeline_arr: float


@dataclass(frozen=True)
class MarketTierRow:
    name: str
    macro_score: float
    micro_intent_score: float
    composite_score: float
    tier: str
    addressable_accounts: int | None
    tier1_allocated_accounts: int


@dataclass(frozen=True)
class CapacityReport:
    label: str
    plan_year: int
    target_arr: float
    acv: float
    target_deals: int
    sales_cycle_months: float
    win_rate: float
    yield_source: str
    som_arr: float
    som_deals: float
    binding_constraint: str
    ceilings_arr: dict[str, float | None]
    cascade: dict[str, object] | None
    in_year_build_cutoff_month: int
    build_mode: str
    year1_new_outbound_closed_arr: float
    required_pipeline_arr: float
    weekly_pipeline_added: float
    weekly_sqls: float
    weekly_first_meetings: float
    weekly_outbound_touches: float
    month_6_expected_closed_arr: float
    month_6_required_open_pipeline: float
    trajectory: tuple[MonthRow, ...]
    pnl: dict[str, object] | None = None
    markets: tuple[MarketTierRow, ...] = field(default_factory=tuple)


def load_spec(path: Path) -> dict:
    """Load and validate a JSON capacity spec file, rejecting NaN/Infinity and schema defects."""
    raw_text = path.read_text(encoding="utf-8")
    data = json.loads(raw_text, parse_constant=_reject_constant)
    errors = minischema.validate(data, SPEC_SCHEMA)
    if errors:
        raise ValidationError("invalid capacity spec: " + "; ".join(errors))
    return data


def _compute_trajectory(
    *,
    target_arr: Decimal,
    som_arr: Decimal,
    win_rate: Decimal,
    sales_cycle_months: Decimal,
    in_year_cutoff: int,
    closers: int,
    build_mode: str,
) -> tuple[tuple[MonthRow, ...], Decimal, Decimal, Decimal]:
    required_pipeline = target_arr / win_rate
    cycle_int = int(sales_cycle_months.to_integral_value(rounding=ROUND_CEILING))
    scale = (som_arr / target_arr) if target_arr > 0 else Decimal("0")
    monthly_opened_in_year = (
        required_pipeline / Decimal(in_year_cutoff) if in_year_cutoff > 0 else Decimal("0")
    )
    monthly_carry_opened = (
        required_pipeline / Decimal("12") if build_mode == "year2_carry" else Decimal("0")
    )

    opened_by_month: dict[int, Decimal] = {}
    cum_opened = Decimal("0")
    cum_closed = Decimal("0")
    rows: list[MonthRow] = []
    m6_closed = Decimal("0")
    m6_open = Decimal("0")

    for m in range(1, 13):
        if build_mode == "in_year":
            opened = monthly_opened_in_year if m <= in_year_cutoff else Decimal("0")
        else:
            opened = monthly_carry_opened
        opened_by_month[m] = opened
        cum_opened += opened

        closed = Decimal("0")
        if build_mode == "in_year" and closers > 0:
            src_month = m - cycle_int
            if 1 <= src_month <= in_year_cutoff:
                closed = opened_by_month[src_month] * win_rate * scale
        cum_closed += closed
        open_pipe = max(Decimal("0"), cum_opened - (cum_closed / win_rate))
        if m == 6:
            m6_closed = cum_closed
            m6_open = open_pipe
        rows.append(
            MonthRow(
                month=m,
                pipeline_opened_arr=_q2(opened),
                cumulative_pipeline_opened_arr=_q2(cum_opened),
                closed_arr=_q2(closed),
                cumulative_closed_arr=_q2(cum_closed),
                open_pipeline_arr=_q2(open_pipe),
            )
        )
    return tuple(rows), cum_closed, m6_closed, m6_open


def _compute_markets(
    raw_markets: list[dict], *, closers: int, tier1_cap_per_closer: int, macro_weight: Decimal
) -> tuple[MarketTierRow, ...]:
    if not raw_markets:
        return ()
    micro_weight = Decimal("1") - macro_weight
    scored = []
    for m in raw_markets:
        macro = _d(m["macro_score"])
        micro = _d(m["micro_intent_score"])
        comp = macro * macro_weight + micro * micro_weight
        scored.append((comp, m))
    scored.sort(key=lambda item: (-item[0], str(item[1]["name"]).lower()))

    total_tier1_cap = max(0, closers) * tier1_cap_per_closer
    remaining_t1 = total_tier1_cap
    out: list[MarketTierRow] = []
    for idx, (comp, m) in enumerate(scored):
        tier = (
            "Tier 1"
            if idx < 2 and comp >= Decimal("65")
            else ("Tier 2" if comp >= Decimal("45") else "Tier 3")
        )
        addr = m.get("addressable_accounts")
        alloc = 0
        if tier == "Tier 1" and remaining_t1 > 0:
            cap_here = min(remaining_t1, int(addr)) if isinstance(addr, int) else remaining_t1
            alloc = max(0, cap_here)
            remaining_t1 -= alloc
        out.append(
            MarketTierRow(
                name=str(m["name"]),
                macro_score=_q1(_d(m["macro_score"])),
                micro_intent_score=_q1(_d(m["micro_intent_score"])),
                composite_score=_q1(comp),
                tier=tier,
                addressable_accounts=int(addr) if isinstance(addr, int) else None,
                tier1_allocated_accounts=alloc,
            )
        )
    return tuple(out)


def _compute_cascade(
    cascade_in: object, win_rate: Decimal, acv: Decimal
) -> tuple[Decimal | None, dict[str, object] | None]:
    """Derive TAM -> SAM -> Priority Wedge cascade and market-capacity ARR ceiling."""
    if not isinstance(cascade_in, dict) or not cascade_in:
        return None, None
    tam = cascade_in.get("tam_accounts")
    sam = cascade_in.get("explicit_fit_sam_accounts")
    wedge = cascade_in.get("priority_wedge_sam_accounts")
    sam_basis = sam if sam is not None else (wedge if wedge is not None else tam)
    market_cap_arr = Decimal(int(sam_basis)) * win_rate * acv if sam_basis is not None else None
    return market_cap_arr, {
        "tam_accounts": tam,
        "tam_arr": _q2(Decimal(int(tam)) * acv) if tam is not None else None,
        "explicit_fit_sam_accounts": sam,
        "explicit_fit_sam_arr": _q2(Decimal(int(sam)) * acv) if sam is not None else None,
        "priority_wedge_sam_accounts": wedge,
        "priority_wedge_sam_arr": _q2(Decimal(int(wedge)) * acv) if wedge is not None else None,
        "wedge_label": str(cascade_in.get("wedge_label") or "Priority Wedge Sub-SAM"),
    }


def _compute_pnl(pnl_in: object, y1_closed: Decimal) -> dict[str, object] | None:
    """Derive fully-loaded pod payback months and burn multiple (null when no Year-1 ARR closes)."""
    if not isinstance(pnl_in, dict) or not pnl_in:
        return None
    total_cost = (
        _d(pnl_in.get("payroll_annual", 0))
        + _d(pnl_in.get("tools_annual", 0))
        + _d(pnl_in.get("events_annual", 0))
    )
    net_burn = _d(pnl_in["net_burn_annual"]) if "net_burn_annual" in pnl_in else total_cost
    if y1_closed > 0:
        payback: float | None = _q1(total_cost / (y1_closed / Decimal("12")))
        burn_mult: float | None = _q2(net_burn / y1_closed)
        reason: str | None = None
    else:
        payback, burn_mult, reason = None, None, "no_in_year_closed_arr"
    return {
        "total_pod_cost_annual": _q2(total_cost),
        "net_burn_annual": _q2(net_burn),
        "cac_payback_months": payback,
        "burn_multiple": burn_mult,
        "reason": reason,
    }


def compute_capacity(spec: dict) -> CapacityReport:
    """Compute a deterministic GTM capacity & territory model from a validated spec dict."""
    errors = minischema.validate(spec, SPEC_SCHEMA)
    if errors:
        raise ValidationError("invalid capacity spec: " + "; ".join(errors))

    target_arr = _d(spec["target_arr"])
    acv = _d(spec["acv"])
    sales_cycle = _d(spec["sales_cycle_months"])
    win_rate = _d(spec.get("win_rate", 0.20))

    yields = spec.get("yields") or {}
    meeting_to_sql = _d(yields.get("meeting_to_sql", 0.40))
    touches_per_meeting = _d(yields.get("touches_per_first_meeting", 25))
    yield_source = str(yields.get("source") or "[A] default benchmarks")

    pod = spec.get("pod") or {}
    closers = int(pod.get("closers", 1))
    deals_per_closer = _d(pod.get("deals_per_closer_year", 8))
    pov_required = bool(pod.get("pov_required", False))
    pov_leads = int(pod.get("pov_leads", 0))
    povs_per_lead = _d(pod.get("povs_per_lead_year", 12))
    pov_to_close = _d(pod.get("pov_to_close_rate", 0.50))

    market_cap_arr, cascade_out = _compute_cascade(spec.get("cascade"), win_rate, acv)

    closer_cap_arr = Decimal(closers) * deals_per_closer * acv
    pov_cap_arr: Decimal | None = (
        Decimal(pov_leads) * povs_per_lead * pov_to_close * acv
        if (pov_required or pov_leads > 0)
        else None
    )
    pipe_gen_cap_arr: Decimal | None = None
    if "max_weekly_outbound_touches" in pod or "touches_per_closer_week" in pod:
        weekly_cap = (
            _d(pod["max_weekly_outbound_touches"])
            if "max_weekly_outbound_touches" in pod
            else Decimal(closers) * _d(pod["touches_per_closer_week"])
        )
        annual_meetings = (weekly_cap * Decimal("52")) / touches_per_meeting
        pipe_gen_cap_arr = annual_meetings * meeting_to_sql * win_rate * acv

    caps: list[tuple[str, Decimal]] = [("closer_capacity_bound", closer_cap_arr)]
    if market_cap_arr is not None:
        caps.append(("market_sam_bound", market_cap_arr))
    if pov_cap_arr is not None:
        caps.append(("pov_capacity_bound", pov_cap_arr))
    if pipe_gen_cap_arr is not None:
        caps.append(("pipeline_generation_bound", pipe_gen_cap_arr))

    min_name, min_cap = min(caps, key=lambda kv: kv[1])
    if min_cap < target_arr:
        som_arr = min_cap
        binding_constraint = min_name
    else:
        som_arr = target_arr
        binding_constraint = "unconstrained_founder_target"

    build_window_months = max(Decimal("0"), Decimal("12") - sales_cycle)
    in_year_cutoff = int(build_window_months) if closers > 0 else 0
    build_mode = "in_year" if (in_year_cutoff > 0 and closers > 0) else "year2_carry"

    required_pipeline = target_arr / win_rate
    build_weeks = (
        Decimal(in_year_cutoff) * Decimal("52") / Decimal("12")
        if build_mode == "in_year"
        else Decimal("52")
    )
    weekly_pipe = required_pipeline / build_weeks
    weekly_sqls = (required_pipeline / acv) / build_weeks
    weekly_meetings = weekly_sqls / meeting_to_sql
    weekly_touches = weekly_meetings * touches_per_meeting

    trajectory, y1_closed, m6_closed, m6_open = _compute_trajectory(
        target_arr=target_arr,
        som_arr=som_arr,
        win_rate=win_rate,
        sales_cycle_months=sales_cycle,
        in_year_cutoff=in_year_cutoff,
        closers=closers,
        build_mode=build_mode,
    )

    pnl_out = _compute_pnl(spec.get("pnl"), y1_closed)

    markets_out = _compute_markets(
        list(spec.get("markets") or ()),
        closers=closers,
        tier1_cap_per_closer=int(spec.get("tier1_cap_per_closer", 12)),
        macro_weight=_d(spec.get("macro_weight", 0.5)),
    )

    target_deals = int((target_arr / acv).to_integral_value(rounding=ROUND_CEILING))
    return CapacityReport(
        label=str(spec.get("label") or "Annual GTM Capacity Plan"),
        plan_year=int(spec.get("plan_year", 2026)),
        target_arr=_q2(target_arr),
        acv=_q2(acv),
        target_deals=target_deals,
        sales_cycle_months=_q1(sales_cycle),
        win_rate=round(float(win_rate), 4),
        yield_source=yield_source,
        som_arr=_q2(som_arr),
        som_deals=_q2(som_arr / acv),
        binding_constraint=binding_constraint,
        ceilings_arr={
            "market_sam_bound": _q2(market_cap_arr) if market_cap_arr is not None else None,
            "closer_capacity_bound": _q2(closer_cap_arr),
            "pov_capacity_bound": _q2(pov_cap_arr) if pov_cap_arr is not None else None,
            "pipeline_generation_bound": _q2(pipe_gen_cap_arr)
            if pipe_gen_cap_arr is not None
            else None,
        },
        cascade=cascade_out,
        in_year_build_cutoff_month=in_year_cutoff,
        build_mode=build_mode,
        year1_new_outbound_closed_arr=_q2(y1_closed),
        required_pipeline_arr=_q2(required_pipeline),
        weekly_pipeline_added=_q2(weekly_pipe),
        weekly_sqls=_q2(weekly_sqls),
        weekly_first_meetings=_q2(weekly_meetings),
        weekly_outbound_touches=_q2(weekly_touches),
        month_6_expected_closed_arr=_q2(m6_closed),
        month_6_required_open_pipeline=_q2(m6_open),
        trajectory=trajectory,
        pnl=pnl_out,
        markets=markets_out,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.gtm_capacity",
        description="Deterministic annual GTM capacity, quota, and territory engine (§R14).",
        allow_abbrev=False,
    )
    parser.add_argument("--spec", default=None, help="Path to capacity spec JSON file")
    parser.add_argument("--out", default=None, help="Optional output path for computed JSON")
    parser.add_argument("--markdown", action="store_true", help="Print executive Markdown summary")
    parser.add_argument("--schema", action="store_true", help="Print the JSON schema and exit")
    args = parser.parse_args(argv)

    if args.schema:
        print(json.dumps(SPEC_SCHEMA, indent=2))
        return 0
    if not args.spec:
        parser.error("--spec is required unless --schema is passed")
    try:
        spec = load_spec(Path(args.spec))
        report = compute_capacity(spec)
        payload = json.dumps(asdict(report), indent=2) + "\n"
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload, encoding="utf-8")
    except (FileNotFoundError, OSError, ValueError, InvalidOperation, OverflowError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.markdown:
        sys.stdout.write(render_markdown(report))
    elif not args.out:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
