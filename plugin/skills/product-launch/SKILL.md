---
name: product-launch
description: >-
  Plan a tiered B2B product launch (rollout, handoffs, QA). Trigger when the user says "plan a
  product launch", "launch checklist for [feature]", or "release rollout plan".
metadata:
  version: "0.1.0"
  phase: "3D"
  capability_tier: core
---
# Product Launch Orchestration

Plan and coordinate a tiered B2B product release — rollout calendar, cross-channel asset handoffs, messaging alignment, and site-launch QA.

---

## Reference Routing

Load only the local references needed for the current task:

| Question or sub-task | Local reference |
|---|---|
| Tier 1 (flagship), Tier 2 (capability), Tier 3 (changelog) sizing & rollout cadence | [Launch tiers](references/launch-tiers.md) |
| Pre-launch site/docs/tracking/CRM QA checklist | [Launch QA](references/launch-qa.md) |

---

## 1. Safety & Scope Invariants

- **Zero Direct Sends or Publishes (`GM-R18`):** This skill produces a launch plan and asset handoff brief only. Never execute outbound sends, social publishes, or email enrollments directly — route social posts to `content-publish` and outreach sequences to `draft-outreach` / `email-sequence`.
- **Maturity & Proof Integrity (`docs/playbooks/product-accuracy.md`):** Keep `SHIPPED`, `CONDITIONAL`, and `ROADMAP` tags inside the internal `<details>` provenance table; never claim unshipped capabilities as live today.
- **Knowledge & Output Paths:**
  - Load active profile knowledge via:
    ```bash
    uv run python -m gtm_core.resolve_knowledge product.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge company.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge icp-personas.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge competitive-positioning.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge voice.md --profile <active>
    ```
    (Pass `--product <slug>` whenever the active profile is multi-product.)
  - Compute `<release-slug>` via:
    ```bash
    uv run python -m gtm_core.slugify "<release-name>"
    ```
  - Save launch plan to `content/<active>/launches/launch-<release-slug>-<YYYY-MM-DD>.md`. If you are running under the Telegram cockpit, emit `⟦FILE:<absolute-path>⟧`.

---

## 2. Unattended Rule

If running unattended with no release name, feature, or launch brief supplied in the prompt or run settings, fail immediately naming the missing release target — never invent a release.

---

## 3. Execution Procedure

### Step 1: Classify Launch Tier
Read [Launch tiers](references/launch-tiers.md) and classify the release with plain-English rationale:
- **Tier 1 (Flagship Launch):** New product line or major category expansion; full pre-briefing, web copy, demo, customer proof, and multi-channel rollout.
- **Tier 2 (Capability Launch):** Meaningful workflow upgrade for an existing ICP; targeted landing/docs update, customer announcement, and sales enablement.
- **Tier 3 (Changelog / Maintenance):** Incremental improvement or integration; release note, docs update, and in-app/community note.

### Step 2: Build Rollout Calendar & Asset Handoffs
Map T-14d through T+14d milestones with owners and spoken-phrase handoffs for next steps:
- Web & landing copy (*"Write landing page copy for [release]"* / `web-copywriting`)
- Comparison or positioning updates (*"Build a comparison page for [competitor]"* / `comparison-pages`)
- Social & builder stories (*"Plan this week's content"* / `content-plan`, `builder-studio`)
- Customer & prospect outreach (*"Draft outreach to [segment]"* / `draft-outreach`, `email-sequence`)

### Step 3: Run Pre-Launch QA Checklist
Include the tailored checklist from [Launch QA](references/launch-qa.md) covering landing page copy, canonical/sitemap/robots checks, analytics conversion firing, and sales/CS enablement.

### Step 4: Save Deliverable
Write to `content/<active>/launches/launch-<release-slug>-<YYYY-MM-DD>.md` and emit `⟦FILE:<absolute-path>⟧` only when running under the Telegram cockpit.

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
