---
name: offer-design
description: >-
  Design B2B offers, pilot structures, and tier packaging upstream of proposals. Trigger when
  the user says "design an offer", "structure our pilot offer", or "package pricing tiers for
  [segment]".
metadata:
  version: "0.1.0"
  phase: "3D"
  capability_tier: core
---
# B2B Offer Design & Packaging

Design high-ticket B2B offers, enterprise pilot/POC structures, and tier packaging upstream of commercial proposals, POC plans, value cases, and web copy.

---

## Reference Routing

Load only the local references needed for the current task:

| Question or sub-task | Local reference |
|---|---|
| Value-metric selection, pilot/POC offer framing, tier fencing, risk reversal | [B2B offer packaging](references/b2b-offer-packaging.md) |

---

## 1. Safety & Scope Invariants

- **Drafting & Strategy Only (`GM-R18`):** This skill designs the offer structure and packaging brief. It does not quote binding legal terms or send commercial proposals directly — hand off to `commercial-proposal`, `poc-plan`, `value-case`, or `web-copywriting`.
- **Maturity & Proof Integrity (`docs/playbooks/product-accuracy.md`):** Keep `SHIPPED`, `CONDITIONAL`, and `ROADMAP` tags inside the internal `<details>` provenance section; never package unshipped `ROADMAP` items as included deliverables today.
- **Knowledge & Output Paths:**
  - Load active profile knowledge via:
    ```bash
    uv run python -m gtm_core.resolve_knowledge product.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge icp-personas.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge case-studies.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge company.md --profile <active>
    uv run python -m gtm_core.resolve_knowledge competitive-positioning.md --profile <active>
    ```
    (Pass `--product <slug>` whenever the active profile is multi-product.)
  - Compute `<offer-slug>` via:
    ```bash
    uv run python -m gtm_core.slugify "<offer-name>"
    ```
  - Save brief to `content/<active>/offers/offer-<offer-slug>-<YYYY-MM-DD>.md`. If you are running under the Telegram cockpit, emit `⟦FILE:<absolute-path>⟧`.

---

## 2. Unattended Rule

If running unattended with no segment, product, or offer objective supplied in the prompt or run settings, fail immediately naming the missing offer brief inputs — never invent pricing or terms.

---

## 3. Execution Procedure

### Step 1: Load Product, ICP & Proof
Read `product.md`, `icp-personas.md`, `case-studies.md`, `company.md`, and `competitive-positioning.md`. Identify the target buyer's quantifiable status-quo pain, procurement friction, and verified proof stories.

### Step 2: Frame Value Metric & Offer Architecture
Apply [B2B offer packaging](references/b2b-offer-packaging.md):
- **Core Promise & Quantified Outcome:** What operational delta the buyer receives `(case-studies.md, YYYY-MM-DD)` or marked `[verify]` where unmeasured.
- **Value Metric:** Align pricing/scope unit with buyer value (workspaces, deployments, seats, or audited volume).
- **Entry Wedge vs. Annual Expansion:** Design a low-friction entry offer (e.g., 14–30 day paid/scoped pilot with clear exit criteria) paired with annual production tiering.

### Step 3: Risk Reversal & Procurement Guardrails
Define explicit scope boundaries, customer-side prerequisites, mutual exit/conversion criteria, and risk-reversal terms (e.g., milestone acceptance, credit toward annual contract) without inventing unapproved legal warranties.

### Step 4: Downstream Handoffs & Save
Include spoken-phrase handoffs to `commercial-proposal`, `poc-plan`, `value-case`, and `web-copywriting`. Save to `content/<active>/offers/offer-<offer-slug>-<YYYY-MM-DD>.md` and emit `⟦FILE:<absolute-path>⟧` only when running under the Telegram cockpit.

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
