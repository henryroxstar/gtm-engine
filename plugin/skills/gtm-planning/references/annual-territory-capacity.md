# Annual Territory, Capacity & Quota Plan — Mode B Reference

Use this reference whenever `gtm-planning` runs in **Mode B (Annual Territory, Capacity & Quota Plan)** interactively or via the headless `planning/annual-territory-plan` pack variant.

## 1. Progressive Intake & Yield Precedence

Only **3 core inputs** are required to run `gtm_core.gtm_capacity`:
- `target_arr` (annual new ARR goal, `> 0`)
- `acv` (average annual contract value, `> 0`)
- `sales_cycle_months` (typical discovery-to-close cycle in months, `0..24`)

Optional blocks unlock CRO-grade modeling without burdening solo founders:
- `cascade`: `tam_accounts`, `explicit_fit_sam_accounts`, `priority_wedge_sam_accounts`, `wedge_label`
- `pod`: `closers`, `deals_per_closer_year`, `pov_required`, `pov_leads`, `povs_per_lead_year`, `pov_to_close_rate`, `max_weekly_outbound_touches`, `touches_per_closer_week`
- `pnl`: `payroll_annual`, `tools_annual`, `events_annual`, `net_burn_annual`
- `markets`: array of `{name, macro_score, micro_intent_score, addressable_accounts}` plus `tier1_cap_per_closer` (default `12`) and `macro_weight` (default `0.5`)

**Yield Precedence (always state provenance in the plan):**
1. Live optional `funnel-yields.toml` (`gtm_core.funnel`) — surface any `unmeasured` late-stage warning directly in the plan.
2. Live `content/<active>/outcomes.jsonl` (`gtm_core.cells`) observed meeting/reply rates.
3. `profiles/<active>/knowledge/outbound-program-defaults.md`, `commercial/pricing.toml`, and `content/<active>/prospects/.pool/` counts.
4. Clearly tagged `[A]` industry defaults (`win_rate = 0.20`, `meeting_to_sql = 0.40`, `touches_per_first_meeting = 25`) when observed data is absent.

## 2. Deterministic Engine Invocation (§R14)

Write the JSON spec strictly under `content/<active>/plans/.work/` so intermediate JSON never pollutes downloadable `plans/` artifacts:

```bash
uv run python -m gtm_core.gtm_capacity \
  --spec content/<active>/plans/.work/<slug>-spec.json \
  --out content/<active>/plans/.work/<slug>-capacity.json \
  --markdown
```

To inspect the exact JSON schema before writing the spec:

```bash
uv run python -m gtm_core.gtm_capacity --schema
```

## 3. Required Executive Plan Sections

1. **Executive Verdict & Binding Constraint**
   - State `target_arr`, `som_arr`, `binding_constraint` (`unconstrained_founder_target` | `market_sam_bound` | `closer_capacity_bound` | `pov_capacity_bound` | `pipeline_generation_bound`), and the single highest-leverage unlock.
2. **Addressable-to-SOM Cascade**
   - `TAM → Explicit-Fit SAM → Priority-Wedge Sub-SAM → Capacity-Capped SOM`, flagging where excluded non-ICP accounts (`icp-scoring.toml [exclude]`) protect SAM integrity.
3. **In-Year Build Window (`12 - sales_cycle`) & Backward Weekly Math**
   - Quote `in_year_build_cutoff_month` and `build_mode` (`in_year` vs `year2_carry` when `sales_cycle_months >= 12` or `closers == 0`).
   - Quote weekly targets verbatim: `weekly_outbound_touches`, `weekly_first_meetings`, `weekly_sqls`, `weekly_pipeline_added`.
4. **Month-1..12 Trajectory & Month-6 Reality Check**
   - Quote `month_6_expected_closed_arr` vs `month_6_required_open_pipeline` so leadership does not panic over cycle-lagged H1 bookings while catching real pipeline shortfalls by Month 6.
5. **Pod Bottleneck Diagnosis & P&L Efficiency**
   - Compare closer bandwidth, PoV bandwidth (only when `pov_required = true`), and outbound generation bandwidth.
   - When `pnl` is provided, quote `total_pod_cost_annual`, `cac_payback_months`, and `burn_multiple` (explicitly noting `no_in_year_closed_arr` when `year1_new_outbound_closed_arr == 0`).
6. **3×3 Territory Tiering & Operating Cadence**
   - Present the weighted macro + micro buyer-intent table (`Tier 1`, `Tier 2`, `Tier 3`) with `Tier 1` capped at `tier1_cap_per_closer` accounts per closer.
   - Specify **simultaneous 3-seat multi-threading** across Tier 1 accounts, a protected **daily 90-minute outbound block**, and a **Friday 3-Number Check** (Touches Sent, First Meetings Booked, Pipeline Added vs weekly target).
