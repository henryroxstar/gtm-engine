---
name: gtm-planning
description: >-
  Build or refresh a quarterly GTM plan or annual territory, capacity, and quota plan. Not for
  campaigns. Trigger when the user says "plan my quarter", "annual territory plan".
metadata:
  version: "0.5.0"
  phase: "4"
  capability_tier: core
---

# GTM Planning — Quarterly Execution & Annual Territory Capacity

> Resolve the **active profile** (the agent provides it; everything loads from `profiles/<active>/`, never `plugin/`).
> Read the company brand from `PROFILE.md` → `brand_name` and use it throughout — never hardcode a company name.

Produce a clear, written GTM plan grounded in the active company's strategy, `PROFILE.md`, live funnel/outcome data, and deterministic capacity math. This skill supports **two horizons**:

- **Mode A — Quarterly Execution Plan** (`gtm-plan-Q[N]-[YYYY]-[market-slug].md`): rep/founder quarterly focus, 15-account tiering, proof stories, and weekly rhythm.
- **Mode B — Annual Territory, Capacity & Quota Plan** (`gtm-plan-annual-[YYYY]-[slug].md`): CRO / founder annual ARR target, `TAM → Explicit-Fit SAM → Priority-Wedge Sub-SAM → Capacity-Capped SOM`, `12 - sales_cycle` build cutoffs, Month-6 Reality Check, pod bottlenecks, P&L payback, and 3×3 territory tiering, backed by `gtm_core.gtm_capacity`.

## Choose Horizon First

If the operator's prompt does not clearly name a horizon (quarter vs annual/territory/quota/capacity), ask one short question before gathering inputs:
> "Do you want a **Quarterly Execution Plan** (1 quarter, top accounts & weekly cadence) or an **Annual Territory, Capacity & Quota Plan** (12-month ARR math, build cutoffs, pod capacity & territory tiering)?"

## Load Context (in this order)

> **Knowledge resolution (product-aware).** Wherever this skill loads a per-product knowledge file —
> `product.md`, `icp-personas.md`, `case-studies.md`, or `market-scan-config.md` — resolve its path with
> `python -m gtm_core.resolve_knowledge <file> --profile <active> [--product <slug>]` and read whatever
> path it prints, instead of opening `knowledge/<file>` directly.

1. **PROFILE** — `profiles/<active>/PROFILE.md`. Pull: `name`, `title`, `brand_name`, `target_markets`, `icp_weighting`, `primary_persona`, `pipeline_stage`, `quarter_targets`, `budget_monthly`, `cadence`.
2. **`product.md`** (`python -m gtm_core.resolve_knowledge product.md --profile <active> [--product <slug>]`) — current solution themes, product shapes, pricing tier status.
3. **`icp-personas.md`** (`python -m gtm_core.resolve_knowledge icp-personas.md --profile <active> [--product <slug>]`) — ICP segments, persona pain hierarchy, buying stages.
4. **`case-studies.md`** (`python -m gtm_core.resolve_knowledge case-studies.md --profile <active> [--product <slug>]`) — available proof stories by shape and segment.
5. **Prior plans & market signals** — read prior `gtm-plan-*` files in `content/<active>/plans/` for "what changed" framing and scan recent `market-signals/` files for high-rated signals.
6. **Live yields & commercial anchors (Mode B precedence):**
   - **First:** read optional `funnel-yields.toml` (via `gtm_core.funnel`) and `content/<active>/outcomes.jsonl` (via `gtm_core.cells`) for observed stage yields; surface any `unmeasured` late-gate warnings explicitly.
   - **Second:** read `profiles/<active>/knowledge/outbound-program-defaults.md`, optional `commercial/pricing.toml` (if present in the profile knowledge directory), and backlog counts in `content/<active>/prospects/.pool/` as fallback anchors.
   - **Third:** tag any unmeasured benchmark assumption explicitly with `[A]`.
7. **Pipeline snapshot & baseline audit** — if the operator shares a prospect CSV, CRM export, or pipeline notes, apply [`references/current-state-audit.md`](references/current-state-audit.md).

---

## Mode A — Quarterly Execution Plan

### Gather Inputs (Mode A)

Ask in one concise message:
- **Quarter** — which quarter (e.g., Q3 2026) and start/end dates.
- **Revenue or pipeline target** — the number they are working toward, if set.
- **Market focus** — confirm from PROFILE or ask which cities/countries to prioritize this quarter.
- **Current pipeline state** — roughly how many accounts are active and at what stage.
- **Top bets, changes since last quarter & constraints** — travel budget, headcount, restrictions.

If a prior plan exists and they say "just refresh it", update only changed sections and prepend `## Updated [date]`.

### Draft the Plan (Mode A)

Follow the 8-section skeleton in [`references/gtm-plan-template.md`](references/gtm-plan-template.md):
1. **Quarter context** — dates, markets, pipeline target, and one-sentence strategic priority.
2. **Market snapshot** — 2–3 paragraphs from recent market signals, competitive positioning, and risks.
3. **ICP and target segments** — ranked segments consistent with `icp_weighting`, primary persona, and best-fit product shape.
4. **Target accounts and pipeline plan** — Tier 1 (1–3 close), Tier 2 (3–5 advance), Tier 3 (5–10 build pipeline).
5. **Proof stories to lead with** — 2–3 matching case studies from `case-studies.md` with reusable hooks.
6. **Motion plan (weekly cadence)** — week-by-week table consistent with PROFILE `cadence` and monthly tool budget.
7. **Risks and mitigations** — 3–5 named risks with likelihood/impact and concrete mitigation.
8. **Open questions and decisions needed** — 3–5 decisions with owner and needed-by date.

Save to `content/<active>/plans/gtm-plan-Q[N]-[YYYY]-[market-slug].md`.

---

## Mode B — Annual Territory, Capacity & Quota Plan

Follow the full executive rubric, schema walkthrough, and 3×3 territory tiering guide in [`references/annual-territory-capacity.md`](references/annual-territory-capacity.md).

### Gather Inputs (Mode B — Progressive 4-Question Cap)

Keep interactive intake to **at most 4 concise questions** (skip anything already known from `PROFILE.md`, `pricing.toml`, or `annual_planning_brief`):
1. **Core 3 numbers (required):** Annual `target_arr`, average `acv`, and typical `sales_cycle_months` (by geo if they differ).
2. **Selling pod (optional):** Number of active closers, deals/closer/year, whether a technical PoV lead is required (`pov_required`), and any weekly outbound touch cap.
3. **Markets & addressable pool (optional):** Priority geographies/segments and any known TAM / Explicit-Fit SAM / Priority-Wedge Sub-SAM counts.
4. **Pod P&L constraints (optional):** Fully-loaded payroll, tools, events, or net burn ceiling if they want CAC payback and burn multiple.

Confirm any `[A]` benchmark defaults in one line before running the capacity engine.

### Run Deterministic Capacity Engine (§R14)

Never calculate capacity, build cutoffs, weekly activity math, payback, or burn multiple in prose. Write the validated spec JSON strictly under `content/<active>/plans/.work/` (keeping `content/<active>/plans/` artifacts clean) and run `gtm_core.gtm_capacity`:

```bash
uv run python -m gtm_core.gtm_capacity \
  --spec content/<active>/plans/.work/<slug>-spec.json \
  --out content/<active>/plans/.work/<slug>-capacity.json \
  --markdown
```

Every number in the final executive plan **must** come verbatim from `content/<active>/plans/.work/<slug>-capacity.json` (§R14). For `"what if..."` follow-up scenarios (e.g., hiring a second closer, raising ACV, shortening sales cycle), update `content/<active>/plans/.work/<slug>-spec.json` and re-run `gtm_core.gtm_capacity`.

### Draft & Save (Mode B)

Structure the document using [`references/annual-territory-capacity.md`](references/annual-territory-capacity.md):
- Executive summary & `binding_constraint` verdict
- `TAM → Explicit-Fit SAM → Priority-Wedge Sub-SAM → Capacity-Capped SOM` cascade
- `12 - sales_cycle` build-window cutoffs, backward weekly activity math (Touches / First Meetings / SQLs / Pipeline Added), and the Month-6 Reality Check curve
- Pod bottleneck diagnosis (closing vs PoV vs pipeline generation) + P&L payback / burn multiple (when supplied)
- 3×3 weighted macro + micro buyer-intent territory matrix, `Tier 1` per-closer cap, simultaneous 3-seat multi-threading, and weekly Friday 3-Number Check

Save to `content/<active>/plans/gtm-plan-annual-[YYYY]-[slug].md`.

---

## Unattended Rule

When running headlessly (for example via `planning/annual-territory-plan` or without an interactive user):
1. Do **not** ask clarifying questions.
2. In Mode B, read `annual_planning_brief` (supplied in pack context) alongside `PROFILE.md`, `funnel-yields.toml`, `outcomes.jsonl`, `outbound-program-defaults.md`, and `commercial/pricing.toml`.
3. If `target_arr` or `acv` cannot be grounded from `annual_planning_brief` or profile files, stop cleanly and emit a plain refusal grounded in `gtm_core.refusal_copy` naming the missing fields — never invent ARR targets or ACV anchors.
4. For any missing optional CRO block (`cascade`, `pod`, `pnl`, `markets`), omit that block or label `[A]` defaults explicitly and run `gtm_core.gtm_capacity` deterministically.

## Review and Save

Present a concise executive summary first. On interactive surfaces, ask if anything should be adjusted or exported to Word/slides. Only when running under the Telegram cockpit, append a `⟦FILE:/absolute/path/to/plan.md⟧` sentinel at the very end.

## Guardrails

- Never invent pipeline numbers, ARR targets, market data, or customer names not grounded in user inputs or the knowledge pack.
- Quote every derived figure in Mode B directly from `gtm_core.gtm_capacity` output (§R14).
- Free paths only — no metered external API calls during planning.
- Plans are internal working documents; never publish or share externally without explicit approval.

## How to close this run (every surface)

Report, in this order and in the operator register (the `gtm-operator` output style): Lead with the outcome; what matters about it in their terms; the next decision as a choice they can answer; and what it cost, exactly as the ledger reported it, if anything metered ran.
File paths, commands, module names and raw output go in a final
<details><summary>Details</summary> … </details> block; the main reply must make sense
without it.

Markers: emit a ⟦…⟧ marker (⟦GATE:…⟧, ⟦POST⟧, ⟦FILE:…⟧) only when your system prompt carries
a `Surface:` line that says so. Otherwise show the same content as a quoted block headed
"This is exactly what would go out."

Active profile: the one in your system instructions, or, in the desktop app, the answer to
`uv run python -m gtm_core.active_profile show`.
