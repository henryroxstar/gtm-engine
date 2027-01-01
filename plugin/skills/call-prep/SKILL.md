---
name: call-prep
description: >-
  Prepare a sales call brief with attendee map, case study, objections, and discovery
  questions. Not for full account plans. Trigger when the user says "prep me for my call with
  [company]".
metadata:
  version: "0.3.1"
  phase: "3"
  capability_tier: core
---

# GTM — Call Prep

Build a crisp pre-meeting brief the colleague can read in five minutes. Map the account to the ICP, map each attendee to a persona, select the closest proof story, arm the colleague with objection responses and discovery questions, and close with one clear ask. **Read-only research only; never send anything.**

> Resolve the **active profile** (the agent provides it; everything loads from `profiles/<active>/`, never `plugin/`).

## Load context (in this order)

> **Knowledge resolution (product-aware).** Wherever this skill loads a per-product knowledge file —
> `icp-personas.md`, `case-studies.md` or `product.md` — resolve its path with
> `python -m gtm_core.resolve_knowledge <file> --profile <active> [--product <slug>]` and read whatever
> path it prints, instead of opening `knowledge/<file>` directly. The helper returns the product-level
> file (`products/<slug>/<file>`) when present and falls back to the profile-level `knowledge/<file>`
> otherwise. Pass `--product` when the run is bound to one product (the lead `default_product` from
> PROFILE.md, or a product the operator named); omit it for profile-wide work — a profile that keeps one
> shared knowledge pack always falls back to the profile level, so nothing changes for it.

1. **PROFILE** — `profiles/<active>/PROFILE.md`. Pull: `name`, `brand_name`, `target_markets`, `icp_weighting`, `language`. Respect language throughout.
2. **`icp-personas.md`** (`python -m gtm_core.resolve_knowledge icp-personas.md --profile <active> [--product <slug>]`) — qualification criteria, scoring rubric, persona cards (Pain · Claim · Gain), buying committee roles, and "why now" triggers.
3. **`case-studies.md`** (`python -m gtm_core.resolve_knowledge case-studies.md --profile <active> [--product <slug>]`) — four shapes + case-study selection map. Pick the closest case by shape first, then industry.
4. **`product.md`** (`python -m gtm_core.resolve_knowledge product.md --profile <active> [--product <slug>]`) — the product suite (resolve real product names from here; declared in `PROFILE.md` → `products[]`), solution themes, features, discovery questions.
5. **`profiles/<active>/knowledge/company.md`** — company narrative, team, investors, competitive positioning.
6. **Prior prospect file** (if it exists in the account folder `content/<active>/accounts/<account-slug>/`) — a `prospects-*-[company].md` or `outreach-*-[company].md` from a prior run. Pull the score, why-now signal, and persona details already captured. Skip the web research if the file is fresh (≤30 days).
7. **`deck-research-*[company]*.md` / `account-dossier-*[company]*` in the account folder** — the reusable Layer 1. Read it before the research sweep; the field map and the three reuse rules are in the next section.
8. **Cohort dossier (only if the account's workflow maps to one; skip otherwise).** If the profile ships `knowledge/use-cases/` and the account's workflow matches one of the cross-org cohorts in `knowledge/use-cases/README.md`'s table, read only that one dossier for **§7 (dual buyer map)** — sharper persona register than the generic `icp-personas.md` cards — and **§8 (objections & rebuttals)** — cohort-specific pushback. **Check freshness first:** read the dossier's own "Sources & verification log" and "On refresh (Nd)" line at the bottom; if today is past compile-date + the refresh window, treat its time-sensitive claims as unconfirmed and re-verify the specific fact in the web sweep below rather than citing it as settled. Never upgrade a `Flagged`/`(~unverified~)` tag to verified — carry it forward as-is.

## Gather inputs

Ask the colleague:
- **Company name** (required).
- **Attendees** — names and titles if known; segment them into Enterprise / Startup.
- **Meeting type** — discovery, demo, follow-up, pilot review, QBR, partner call. Default: discovery.
- **Stage** — first touch, mid-cycle, late-stage. Default: first touch.
- **Any context they want to use** — recent news, a specific pain they mentioned, a prior email thread.

Keep the ask brief — one short message, not a form. If they've already given context in their request, use it and don't ask again.

## Reuse before you research — `deck-research` Layer 1 and the account dossier

**Read Layer 1 before you research anything.** `deck-research` writes eleven persona-agnostic,
sourced fields (`L1-1`…`L1-11`) to `deck-research-[company]-[YYYY-MM-DD].md` in the same account
folder, and `account-dossier` writes the walked-through version of the same account. Both are built
to be reused — Layer 1's whole reason for existing is that it is *persona-agnostic*, so re-running
the sweep here does not produce better facts, it produces a **second set** of facts that can
disagree with the ones already in front of the customer.

| You need | Layer 1 field |
|---|---|
| company overview, size, segment, ICP score | `L1-1` firmographics_icp |
| agent maturity — do they run agents in production | `L1-2` agentic_maturity |
| stack, frameworks, cloud, IAM | `L1-3` tech_stack |
| regulatory exposure and certifications | `L1-4` regulatory_posture |
| the live threats specific to their deployment | `L1-5` threat_hypotheses |
| concrete agent scenarios from their own portfolio | `L1-6` use_case_scenarios |
| incumbent / build-vs-buy / lock-in | `L1-7` incumbent_competitive |
| the matched proof story | `L1-8` proof_story |
| the dated why-now trigger | `L1-9` why_now |
| named buying committee → persona → primary pain | `L1-10` buying_committee |
| the numbered sources behind every external claim | `L1-11` sources |

Three rules when you reuse it:

- **Freshness is per-file, not per-account.** Fresh (≤30 days) → use it and sweep only for what it
  marks `null`, plus anything dated after it was written. Stale → still read it, still carry its
  `L1-11` numbering, and re-verify only the **time-sensitive** claims rather than starting over.
- **Carry the sourcing, do not launder it.** An `L1-11` footnote travels with the fact. A claim
  that arrives here without one is not promoted to sourced by being restated in a different
  document — that is how an unverified signal becomes a number in a QBR.
- **Never upgrade a flagged claim.** A field tagged unverified stays unverified here. If `L1-2` is
  empty the account was flagged as possibly not deck-ready, and that is a finding for this
  document, not a gap to quietly fill with a fresh guess.

---

## Research the account (only for what Layer 1 does not already answer)

Run a focused web sweep. Do NOT use metered tools (Firecrawl, Vibe Prospecting) for call prep — free paths only (web search + browser).

Gather:
1. **Company signals** — recent job posts mentioning AI agents or LLM/agent frameworks (LangGraph, CrewAI, AutoGen, MCP, A2A), press releases, engineering blog posts, LinkedIn activity.
2. **Agent maturity signals** — are they building, piloting, or running agents in production? Evidence from open sources.
3. **Regulatory exposure** — HQ jurisdiction + industry → infer relevant regulators from `icp-personas.md` (resolved above; MAS, HKMA, SEC/FINRA, HIPAA/HSA, EU AI Act, PDPA, etc.).
4. **Attendee LinkedIn** — title, tenure, background, recent posts. Map to the six personas in `icp-personas.md` (resolved above). Infer primary pain from their role.
5. **Recent news** — funding rounds (past 18 months), product launches, security incidents, compliance announcements.

Stop after the top signals are clear. This is a 5-minute sweep, not a full prospect run.

## Build the brief

Fill the section skeleton in [`references/brief-template.md`](references/brief-template.md) — headings,
front-matter fields, and table columns come from there so every brief scans the same way. The
sections below say what goes in each. Keep each section tight.

### 1. Account snapshot (4–6 lines)
Company · segment (Enterprise / Startup) · industry · HQ + markets where they operate · employee count + recent funding · ICP score (apply the rubric from `icp-personas.md` (resolved above), show the number and the top 3 factors driving it).

### 2. Meeting context
Type · stage · attendees with role and persona mapping.

### 3. Attendee persona cards (one per attendee)
For each: **Title → Persona** → primary pain (from persona card) → what they care about proving in this meeting → how to open with them.

If multiple attendees, identify the economic buyer vs. champion vs. influencer. If a cohort dossier was loaded, sharpen the economic-buyer and CISO/security-seat framing with its §7 dual buyer map instead of the generic persona card alone.

### 4. The "why now" signal
The one real, specific, dated signal that makes this meeting timely. Use the prior prospect file if available; otherwise use the best signal from the web sweep. If no strong signal was found, say so — do not invent one.

### 5. Matched proof story
Apply the case-study selection map: shape first, then industry. Name the case study, one-sentence what they did, one-sentence outcome metric. Note the shape (internal multi-agent workforce / cross-org B2B exchange / machine-as-consumer commerce / multi-party verifiable workflow) and why it maps.

If the prospect has a regulatory angle, lead with the compliance-as-wedge framing from `case-studies.md` (resolved above).

### 6. Three likely objections + rebuttals

| Objection | Opening move | Rebuttal |
|---|---|---|
| (most likely for this persona) | (label the concern + one calibrated "how/what" question — see below) | (draw from `product.md` (resolved above) competitive differentiation + `case-studies.md` (resolved above) proof; if a cohort dossier was loaded, prefer its §8 cohort-specific objection over the generic one) |
| … | … | … |
| … | … | … |

Pick objections relevant to the attendees' personas. Common ones: "We're already on [hyperscaler IAM]" / "We don't have agents in production yet" / "We can build this ourselves" / "We're too early-stage for this kind of overhead".

Coach the opening move per `docs/playbooks/sales-questions-by-deal-phase.md` (Phase 5): pause before responding, **label** the concern ("It sounds like the worry is…"), then a **calibrated question** ("How am I supposed to make this work within [their constraint]?") before the rebuttal — don't leap straight to counter-arguing. If price is likely to come up, don't coach the colleague to defer it — flag it as fair game for call one.

### 7. Discovery questions (5–7)
Pull from the discovery questions in `product.md` (resolved above); adapt to the meeting type and stage. Sequence per `docs/playbooks/sales-questions-by-deal-phase.md` (Phase 2/4) — situation/problem questions first, then at least one **implication** question (cost/risk of the status quo) for first-touch discovery; add need-payoff framing for later-stage. This 5–7 is a sharp seed set for the brief — coach the colleague to expand it with genuine follow-ups on the call itself (the full call typically runs ~11–14 questions).

### 8. The ask
One specific, low-commitment action to close this meeting with, framed as a **concrete next step with a named owner and date** — not an open "let me know what you think" (`docs/playbooks/sales-questions-by-deal-phase.md`, Phase 6). Match to stage:
- **Discovery** → schedule a scoped technical deep-dive or PoC scoping call.
- **Demo/follow-up** → agree on a PoC success criterion or intro to the technical evaluator.
- **Pilot review** → next milestone agreement or commercial proposal.
- **Partner/BD call** → a named next step with a named person and date.

Never end a meeting without one.

## Output

Save the brief as **`call-prep-[company]-[YYYY-MM-DD].md`** in the account folder
`content/<active>/accounts/<account-slug>/` (see CLAUDE.md "Per-account outputs").

Tell the colleague: "Your brief for [company] is saved as `call-prep-[company]-[date].md`. Here's the quick version:" — then paste the brief inline so they don't have to open the file first.

## Guardrails

- Never use metered tools (Firecrawl, Vibe Prospecting) for call prep — free paths only.
- Apply the **product-accuracy discipline** to any capability claim in the brief — SHIPPED/CONDITIONAL/ROADMAP,
  no roadmap-as-live, verify cited facts: `docs/playbooks/product-accuracy.md`.
- Sequence discovery questions, coach objection-handling, and frame the ask per the evidence-based method in
  `docs/playbooks/sales-questions-by-deal-phase.md` — question *content* still comes from `product.md` (resolved above).
- Never invent a "why now" signal. If the sweep finds nothing strong, say so and suggest the colleague bring their own signal into the meeting opener.
- Never fabricate attendee detail. If title is unknown, map by company stage and infer the most likely person (CEO for Startup first touch; Head of AI Platform for Enterprise first touch).
- Match proof stories by shape, not by vertical keyword alone.
- Keep the brief to one readable page — under 600 words of prose, tables OK.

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
