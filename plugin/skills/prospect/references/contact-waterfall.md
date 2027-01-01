# Prospect — Contact Enrichment Waterfall (RocketReach -> Vibe -> Apollo -> Web)

`--require-verdict send --write-kept <kept.csv>`: refused rows are listed, the rows that passed are
written to `<kept.csv>` (only on PASS, never over the input, and only in the SAME folder as the
list it filters), and the last line reads `PASS (kept K
of N) — the input file still contains the N-K refused row(s); load <kept path>`. **Load the kept
file, never the input.** A calibrated judge's `drop` never removes a generic row either: the judge
read the *personalised* body, and its rejection of that argument is why the row is in this lane.

**Why the generic lane is the safer failure, not the lax one.** On 2026-08-21 the operator rejected
11 of 12 annotated emails, and six rejections were one defect in different words: the body claimed
plurality the evidence did not attest. That is **ungrounded specificity**. A generic body asserts
nothing about the recipient, so it *structurally cannot* commit that defect. It trades reply rate
for truthfulness. Sending a thin-research personalised body makes the opposite trade, silently.

**Stamp `lane` and `lane_reason` on every row** (Step 10's item shape). Do not invent a new tier for
this: `tier` means "rubric score band" and overloading it breaks cross-segment conversion analysis.
Lane is the axis; tier stays what it is.

**Then ask the operator once for the whole group via `ask_question` — never once per account.** This batch routing decision is a **global, binary pipeline state** (Yes/No to routing all no-signal accounts to the generic lane vs holding them for more research). Use the `ask_question` modal tool to present this batch choice to the operator:

Use `ask_question`:
- **question**: "N accounts are a good fit but we found no story specific to them. Send the standard email, or hold them for more research?"
- **options**:
  - "(Recommended) Send the standard email (route to generic lane)"
  - "Hold them for more research (route to hold)"

The `ask_question` modal tool is explicitly intended for this batch approval. Do not ask per account; row-by-row triage in chat modals remains strictly forbidden. All row-level triage must be routed to the Review Sheet (`lanes-hold-sheet.csv` / `latest.json`).

**Unattended (a pack or scheduled run, nobody to answer): do not ask.** Pass `--unattended` to `lanes route` in Step 10 — every row that would need this decision is held, fail-closed — state in the run header that N contacts are waiting on a decision, and stop there. Never take the "(Recommended)" option on the operator's behalf.

**Respect the share cap before you ask.** `generic_lane_share_cap` in
`content/<active>/settings.json` (default 0.5) bounds generic as a fraction of the run's enrollable
rows. `gtm_core.prospect_guards` reads it — `python -m gtm_core.prospect_guards --check
generic-lane-cap --profile <active> --generic-count <G> --total-count <T>` exits 2 over the cap —
but nothing in the router calls that guard, so running it is this step's job: count the run's
enrollable rows, and if routing every no-signal candidate to generic would
exceed the cap, propose only up to it and say which accounts you held back and why. The cap exists
because a lane that accepts blank verdicts is exactly the lane every under-researched row drifts
into, and a pipeline that is 100% generic has stopped doing research without anyone deciding to.
Reply rate **by lane** is already reported (`gtm_core.cells`, with a Wilson interval), so this is
measurable — but only if generic never silently becomes the default.

**Step 9 — Persona enrichment.** Run `python -m gtm_core.run_state --profile <active> [--product <slug>] start-stage --stage enrichment` before this step and `... complete-stage --stage enrichment` after it. For each finalist, identify the segment personas (`icp-personas.md`, resolved as above). **How many seats to resolve is a property of the SEGMENT** — Enterprise up to 3 (champion, economic buyer, technical evaluator), Startup/Builder 1 (the founder is all three at once). **Resolve the champion FIRST, not the most senior person**: for Enterprise that is the Head of AI Platform / VP AI Eng / Dir Applied AI, with the CISO as co-signer, never the reverse — see `discovery-and-budget.md` § "Persona enrichment" for the depth table and the market evidence. **Contact resolution → RocketReach first** (when connected): resolve each seat's **verified email + direct phone** via `rocketreach_lookup` (the in-repo VPS worker) or `person_lookup` (the hosted connector). **Bulk exists only on the in-repo worker** (`rocketreach_bulk_lookup`, ≤25 finalists per call); the hosted connector has no bulk tool, so there call `person_lookup` once per finalist. Pass `linkedin_url` whenever you have it — RocketReach documents it as the most reliable identifier — else `name` + `current_employer` (+ `title` to disambiguate). **A hosted `person_lookup` can return `status: pending` with `retry_after_seconds`: wait that long and poll `check_person_status` before counting it as a miss** — pending is not a miss, and treating it as one pays a second source for a contact RocketReach was still resolving (the in-repo worker polls for you). See `discovery-and-budget.md`'s "Surface note" for the full tool-name mapping and the rate limits. RocketReach **searches are credit-free; person lookups (a.k.a. exports) are the metered quota** — spend a lookup only to pull a finalist's contact, never a candidate's, and pace against the plan's remaining monthly allowance (`PROFILE.md` §"Connector plans & entitlements"). **Vibe is the mandatory next step, not an optional one, whenever RocketReach misses for a finalist** — a RocketReach `404`, a resolved contact with no valid/graded email, or no plausible named contact at all: before marking that finalist unverified/unresolved, run a Vibe `fetch-entities` (`entity_type: prospects`, filtered by the finalist's company + persona job title) and, on a match, call `enrich-prospects` with `enrichments: ["enrich-prospects-contacts"]` on the resulting table, then use the **new** `table_name` it returns for any export (the original fetch table carries no contact columns). **Batch the misses:** collect every RocketReach miss in the sweep, resolve their companies with `match-business`, and run **one** `fetch-entities` (`business_id` = all of them, persona `job_title`s, `max_per_company` = the segment's seat count) and **one** `enrich-prospects` — Vibe enriches a whole table per call, so that is one cost estimate and one approval instead of one pair per finalist. Vibe supplies firmographics + top-2 persona profiles + company intent this way. **If Vibe also misses (or Vibe isn't connected), Apollo is the next mandatory step before falling to web** — call Apollo's person-enrich tool for that finalist — `apollo_person_enrich` (in-repo worker) or `apollo_people_match` (hosted connector) — passing name/linkedin_url + organization_name or domain, or the bulk variant (`apollo_bulk_person_enrich` / `apollo_people_bulk_match`, ≤10 per call) when several finalists need it at once. **Tool names differ per surface; call whichever the session offers** (`discovery-and-budget.md` §"Apollo surface note"). If the call returns `error_code: API_INACCESSIBLE`, Apollo's plan has no API access — treat Apollo as absent for the rest of the run and go straight to the web path; that is a paywall, not a miss. Apollo charges 1 credit only on a match with an email (a miss is free) and **never reveals a phone number** — Apollo's phone reveal resolves asynchronously via a webhook this deployment has no inbound path for, so this integration doesn't request it; a finalist's phone, if ever needed, stays RocketReach-only. Skipping straight from a RocketReach or Vibe miss to "unresolved" without attempting the next source in line is a process gap, not a valid outcome — do this for every finalist, every run. `enrich-business` remains an escape hatch (≤3/run) for company-level gaps only. Only after **RocketReach, Vibe, and Apollo have all missed** (or are disconnected) does a contact fall to the **web path** (no paid source): pull names/titles from public LinkedIn / company pages and mark emails **unverified**. An account is complete when its segment's seats are resolved: **Enterprise — the champion plus at least one of {economic buyer, technical evaluator}** (3 is the target, 2 the floor); **Startup/Builder — ≥1 champion/primary-buyer contact.** Resolving one exec per enterprise account and stopping is single-threading a committee deal, not completing it. Run the **new-in-role check** on finalist personas (`job_change_signal` ≤3 months, or Vibe `current_role_months` 1–6, credit-free): mark hits 🆕 — they jump the Tier-A queue and take the hook matrix's new-in-role column.

