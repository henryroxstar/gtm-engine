---
name: implementation-runbook
description: >-
  Generate an account-tailored implementation runbook with step checks and optional demo
  export. Trigger when the user says "write the implementation runbook for [company]", "setup
  steps for [use case]", or "deployment runbook for [company]".
metadata:
  version: "0.6.0"
  phase: "5"
  capability_tier: core
  local_visibility: pack_stage
---

# Implementation Runbook

Turn a solution design into setup steps a customer's engineer can actually follow. The runbook is
**parameterized** — it names their real targets, auth model, protocols, and sample requests in their
language — so it reads like an SA wrote it for them, not a generic doc. Every step is grounded in the
active product's verified reference pack; nothing is invented.

**Read-only authoring.** This skill writes the runbook. It does **not** log into a portal, provision
anything, or change any configuration — the customer (or a later, explicitly-approved step) does that.

**Where it sits in the SA chain:** `solution-design` → **`implementation-runbook`**. The design's component
inventory is this skill's input.

**This skill is product-agnostic; the product's reference pack is not.** The skill owns the *shape* of a
runbook and its honesty rules. The active profile's product owns every concept, screen, command, route, and
trap. Text in `『corner brackets』` below is an **instruction to pull that element from the product's
`references/runbook-spine.md`** (or the reference it names) — never paste it literally, and never fill it
from memory of some other vendor's product: a remembered UI path, command, or API route from a different
product is wrong by definition here.

**Lead with the product's control spine, if it has one.** Products that sit in front of or beside agent
runtimes share a shape: each agent gets an identity or credential; a gate verifies it before policy runs;
policy — not a shared secret — decides what each verified caller may do; and every decision lands in an audit
trail. 『the product's own version of that spine, and the order to set it up in』 is the **default, not an
optional pattern**. Wiring and connectivity follow from the spine — they do not replace it.

**Claim only what's enforced.** Tag every capability the runbook configures **Enforced / Simulated /
Design-target**, aligned to the product reference's ground truth, and close the runbook with a
**capability-coverage matrix**. Anything the reference marks as roadmap, preview, or known-broken is
presented as such — never as live. Never describe a log as signed, chained, or tamper-evident unless the
product reference says it is. Every gate ships with a **stranger → deny** assertion (an unauthenticated /
forged-credential call is rejected *and* an out-of-scope agent is denied) — **never treat a lone success
response as proof**: a policy that silently fails open looks identical to a working one from the happy path.
Fail-open is the #1 category-wide trap.

---

## Step 1 — Load context

> Resolve the **active profile** (the agent provides it; everything loads from `profiles/<active>/`, never `plugin/`).
> Resolve the product the design chose from `PROFILE.md` → `products[]` (its `slug`, `name`,
> `reference_dir`) and the design dossier; load its specifics from `profiles/<active>/products/<product>/`.
> Use the product's real name throughout — never a hardcoded one. If the profile has no product, stop and
> say so.
>
> **Knowledge resolution (product-aware).** Wherever this skill loads a per-product knowledge file —
> `product.md` or `role-vocabulary.toml` — resolve its path with
> `python -m gtm_core.resolve_knowledge <file> --profile <active> [--product <slug>]` and read whatever
> path it prints, instead of opening `knowledge/<file>` directly. The helper returns the product-level
> file (`products/<slug>/<file>`) when present and falls back to the profile-level `knowledge/<file>`
> otherwise. Pass `--product` when the run is bound to one product (the lead `default_product` from
> PROFILE.md, or a product the operator named); omit it for profile-wide work — a profile that keeps one
> shared knowledge pack always falls back to the profile level, so nothing changes for it.

1. **PROFILE** — `profiles/<active>/PROFILE.md`. Pull: `name`, `language`, `output_folder`. Respect language.
2. **`profiles/<active>/products/<product>/references/runbook-spine.md` — read first, every run, when it
   exists.** It is the product's own runbook rules: the control spine and what it enforces, the sources to
   load and their order of authority, the mandatory traps, the setup order, the exact syntax and the
   product-specific guardrails. **Load every source it names.** Where it says a pinned vendor pack or live
   check outranks another file, that is the order of authority; say which product version the runbook
   targets and tell the customer to confirm the live version first. If the file is absent, say so in the
   runbook, load the reference files `PRODUCT.md` lists for setup, syntax and validation, and keep to what they
   state.
3. **The setup, syntax and validation references** the spine names (typically a verified reference with the
   setup sequence and pattern recipes, a validation-and-go-live file, and — headless path only — a
   config-payload file). **Never describe a screen, field, command, or syntax not grounded in one of these.**
4. **Field-tested traps.** Whatever the spine (or a `product-how-to.md`) lists MUST be encoded as mandatory
   validation/troubleshooting steps, not optional reading. Category-wide trap shapes to look for: a policy
   that silently **fails open**; config that **saves without compiling or activating**; an auth mode that is
   **documented but broken in the shipped version**; enforcement that must live **outside** the product
   (per-tool or per-argument rules pushed to the backend); a **direct path** that bypasses the gate until
   closed; lifecycle operations unsafe or unavailable in the shipped version. If no trap file exists, say so
   and lean on the reference pack.
5. **Knowledge** — `product.md` (`python -m gtm_core.resolve_knowledge product.md --profile <active> [--product <slug>]`; deployment options and the product's adoption
   flow, for framing).
6. **Consume the design dossier (strongly preferred).** Look for a fresh `solution-design-[company]-*.md`.
   If present, pull the **chosen pattern(s)** and the **component inventory** (『the product's configurable
   object types, whatever the reference names them』) — that's exactly what the runbook implements. If
   absent, you can still run from a described use case, but flag that the runbook rests on assumptions and
   recommend running `solution-design` first.

---

## Step 2 — Confirm the runbook inputs

Confirm (don't re-ask what the design dossier answers) in one short message. Where an input is genuinely
unresolved, pull the matching question from
`profiles/<active>/products/<product>/references/discovery-question-bank.md` rather than improvising:

- **Use case / pattern(s)** — which of 『the reference's pattern recipes』 apply (compose if needed).
- **Setup method** — 『the setup methods the reference documents (CLI, dashboard, config-paste or API) and
  which is the default』. A headless method adds the payloads/templates as an appendix; the default omits it.
- **Product version** — ask the customer to run 『the product's version check』; if it differs from the
  version the reference targets, the runbook says which steps to re-check against the live help.
- **Deployment model** — 『the deployment options from `product.md` (resolved in Step 1)』; default to the pack's
  stated fast path.
- **Target(s) & protocol** — the service(s) agents will reach, classified per 『the product's target
  taxonomy』.
- **The direct path** — can the upstream be made to refuse calls that bypass the product? If not, the
  runbook says plainly that the policy protects nothing until it can.
- **Agent identity & caller-auth (confirm first)** — how each agent is identified, and which caller-auth
  mode gates the entry point — only modes the reference documents, preferring 『the mode the pack marks as the
  working / recommended path』.
- **Least privilege / forbidden actions** — the **≥2 agents** in scope and which action a verified agent
  must be **denied** (the sensitive tool or scope its credential does not cover) — the live deny is the
  proof.
- **Outbound credentials** — does an agent need a downstream token or credential? where do secrets live?
- **Cross-org / federation** and **payment / metering** — only if the reference documents them.
- **Sample-code language** — for the validation requests (curl by default; their language if known).

## Step 3 — Select and compose the recipe

From the product's reference, pick the base pattern(s) and merge them into one ordered sequence following
『the reference's setup sequence』. **The control spine is non-negotiable** — agent identity/credential
issuance, the caller-auth gate, the least-privilege deny, and the audit trail are always in; drop only the
*optional* patterns (cross-org, payment, and the like) the use case doesn't need. Never reorder
dependencies (secrets before the things that reference them; identities and credentials before the gates
that verify them; 『any ordered handshake the reference defines』 in its stated order).

## Step 4 — Write the runbook

Produce, in order:

1. **Overview** — use case, chosen pattern(s), deployment model, and the end-state in one paragraph.
2. **Prerequisites** — account/tenant provisioning per 『the onboarding path named in the reference』, and
   **what the customer must supply** (API specs, IdP details, downstream client credentials, target URLs).
   Call these out explicitly — they're the usual blockers.
3. **Setup steps** — each step has: **(a)** the exact navigation or command (from the reference),
   **(b)** the **field values for *their* case** (real route, target URL, auth type, issuer, policy
   intent), and **(c)** 『any exact syntax the reference defines — secret references, endpoint/route
   patterns, connection strings』. Use parameterized placeholders only where the customer must fill a value,
   and mark those clearly. **Include the control-spine steps explicitly:** provision or register each agent's
   identity/credential, bind the entry point's caller-auth to its verification config, and apply any
   compile/activate step the traps warn is required before a policy actually enforces. Run ≥2 agents so the
   least-privilege **deny** is demonstrable. Give every change its **undo**, and mark which steps need the
   customer's explicit go-ahead.
4. **Validation tests** — after the relevant steps, a concrete check that it works (from the product's
   validation file): a sample request in their language, the expected response, and where to confirm in
   『the product's monitoring / logs view』. **Every gate MUST ship a `stranger → deny` assertion, not just a
   `valid → success` one:** an unauthenticated / forged-credential call is rejected at the gate, **and** a
   fully-verified agent is denied the sensitive action its credential doesn't cover, on a real call. Give
   each test a short stable name (for example `stranger-deny`, `sub-agent-deny`) so Step 5 can cite it. A
   lone success response (or a lone tool listing) is **not** proof.
5. **Troubleshooting** — lead with 『the mandatory traps』 (see Step 1 item 4). Then the common failures
   (auth rejections, a secret not resolving, a route 404, a handshake stalling) and the first thing to check
   for each, quoting exact strings from the product's triage page rather than inventing them.
6. **Go-live checklist** — the final gate before production traffic, including 『the product's
   "before go-live" items』.
7. **Capability-coverage matrix (always — the honesty artifact).** A table with the columns
   `| Capability | Tag | Evidence |`, one row per capability the runbook configures, tagged **Enforced /
   Simulated / Design-target**, aligned to 『the reference's ground truth on what is live vs roadmap』 — so
   the customer doc claims only what the setup actually proves. Where a `solution-design` dossier or a demo
   coverage/smoke output exists, reconcile against it so the runbook never out-claims what was demonstrated.
8. **Headless / config-paste appendix (only if the setup method is headless).** Ready-to-paste config for
   *their* case from the product's payload reference (start from the matching minimal template, substitute
   their placeholders), plus 『the management-API flow as the reference documents it』. Reproduce per-object
   config shapes verbatim and emit the **full** config (never empty stubs).

Frame steps as a guide the customer's engineer executes — not as actions this skill performs.

## Step 5 — Demo-scenario export (optional)

**Only when asked** ("also make the demo scenario", "demo scenario", "for demoforge") **and** the product has
`profiles/<active>/products/<product>/references/demo-export.toml`. If it has none, say the product has no
export contract and stop; do not guess a schema. The contract is the authority on the schema: its closed
primitive list, the coverage-row → primitive map, the banned wording and the required beats. Write a
**folder** `demo-scenario-[company]-[YYYY-MM-DD]/` next to the runbook. The folder is a **scenario pack**:
`pack.toml`, `scenario.toml`, one `lens-<seat>.toml` per seat, and `fixtures/<name>.json` for each tool. The
demo tool imports a folder with exactly those names, needs at least one lens, and reads nothing else from
this repo. It is an internal hand-off, not a customer document: a colleague copies the folder across by
hand, and nothing here calls the demo tool.

Map the runbook like this, and take everything from the runbook you just wrote:

- **Pack manifest** → `pack.toml` with one `[pack]` table: `schema` (one of the contract's `[pack] schemas`),
  `produced_by = "gtm-engine implementation-runbook"`, `produced_at` (today's date) and `source` (the
  runbook's file name). Nothing else.
- **Agents and scopes** → `[[agent]]` (`id`, `name`, `role`, `scopes`), from the identity and credential steps.
  Scope names are lowercase `area:action`. Needs ≥2 agents. Where the design names no scope, write a
  working name and mark the line open. When the design says which person an agent acts for, add
  `acts_for` (a stable working id such as `staff:dispatcher-03`, never a real person's name or email) and
  `acts_for_role` (the person's job title).
- **People** → `[[person]]` (`id`, `role`, `may`), one per `acts_for` value, only when the design names the
  human roles behind the agents. `may` is the scopes that person is entitled to use themselves, each one a
  scope some tool `requires`. Once you write any `[[person]]`, every `acts_for` must name one. A person no
  agent acts for, whose `may` is narrower than an agent's scopes, is what lets the demo show that an agent
  never does more than the person signed in behind it; add one only when the design has such a role.
- **Delegated grant** → `[authority]` (`grantor`, `holder`, `delegator`, `context`, `tools`, `agents`,
  `days`), only when the runbook configures one organisation granting another the tools its agents may use.
  `tools` and `agents` name declared ones. Otherwise leave it out.
- **Tools and `requires`** → `[[tool]]` (`name`, `description`, `requires`), from the proxy or tool steps.
  `requires` is a scope some agent holds, and at least one tool must be out of reach for some agent. Each
  tool also gets `fixture = "fixtures/<name>.json"`, and that file holds what the tool returns in the demo:
  a JSON object shaped like the runbook's sample response, with fictional values and `"_staged": true`.
  Never a real record, a real customer's data, or another account's.
- **One claim per coverage-matrix row** → `[[claim]]` (`id`, `primitive`, `say`), using the contract's map from
  capability to primitive. Match a runbook row to a map entry by meaning (the contract's wording is longer
  than a runbook row's). Keep the row's tag as a `# <tag>` comment above its claim, and put one
  `# matrix: <capability> | <tag> | claim=<id>` comment per row together just above the first claim, using
  the **runbook's** wording for `<capability>`. A row gets `claim=none` and **no claim** when the map gives
  it no primitive, **or** when its primitive is external and the runbook gives nothing to stand in for it
  (a `Design-target` row, "not configured"): never stretch a neighbouring primitive over it, and never
  invent a `stand_in`. `stand_in` is only for external primitives the runbook actually simulates.
- **Beats from the validation tests** → `[[beat]]` (`id`, `kind`, `claim`, `say`; plus `agent` and `tool`
  on `result` and `deny` beats). **Every beat names the claim it is evidence for**, so the claim must exist.
  A `result` beat for the happy path (the agent holds the scope), a `deny` beat for the sub-agent test (the
  agent lacks the scope), and a `trace` beat tied to the identity claim for the stranger test. At least one
  of each. A `trace` beat for each other claim worth showing. Use the test names from the runbook as beat ids.
- **Meta** → `[scenario]`: `slug` and `title` from the company, `use_case`, `industry`, `products` (the
  product slug, as a list), `brain = "scripted"`. Agent `id` and `name` may both be the runbook's agent name.
- **Lenses** → `lens-<seat>.toml` with `[lens]` keys `seat`, `outcome`, `problem` (one line, at most 200
  characters), `beats` (beat ids, in the order that seat sees them) and `lead_claims`. Seats come from
  `role-vocabulary.toml` (`python -m gtm_core.resolve_knowledge role-vocabulary.toml --profile <active> [--product <slug>]`; `[[seat]] name`): write one for each seat the design
  names as a buyer, and if it names none, one for the seat the operator picks (ask once). When you cannot ask
  (an unattended run), write one lens per seat the design's own audience headings imply, and name each seat
  and why in the hand-off message: the seat is in the filename, so it cannot carry a marker. Use that seat's own
  register and never its `forbidden_pains`. Take `outcome` and `problem` from the design's business case;
  where it has none, mark them as open (the text of an open lens line is just the marker).

**Anything the design does not say is marked open, never invented**: put a `# DRAFT:` comment above the line
and start the line's text with `DRAFT:`. The demo tool's importer refuses any line containing the word, so use
the word **only** in those markers, never in a header or explanation. The checker reports how many lines still carry the marker; each open
decision is two of them (the comment and the line), so tell the colleague the number of decisions, and the
lines. `[YYYY-MM-DD]` is today's date, and `[company]` is the account folder's name in lowercase. `beats` and
  `lead_claims` order is the author's judgment: say so in the hand-off message. **Honesty:** every `say` describes the
customer's deployment as the runbook configures it, in the same words as the matrix. Do not use any phrase in
the contract's `[banned]` list. If a primitive's own wording over-claims for the customer's deployment, do not
claim it: leave the row `claim=none`, and record a follow-up for the demo tooling in the hand-off message,
never in the file. No em-dashes anywhere.

Then run the check and fix until it exits 0; leave the folder in place only once it does. It checks the pack
as a whole: the manifest, the seats against the role vocabulary, and every fixture staged:

```
python -m gtm_core.demo_scenario check <folder> --contract profiles/<active>/products/<product>/references/demo-export.toml --vocabulary "$(python -m gtm_core.resolve_knowledge role-vocabulary.toml --profile <active> [--product <slug>])"
```

Tell the colleague how many lines still carry the marker (the check prints it): the demo tool will not import
the folder until each is resolved. Then give them the hand-off, which they run in the demo tool's checkout
after copying the folder there; it lints the pack against that tool's own rules:

```
./new-scenario --from <path-to-copied-folder> --demo demos/<name>
```

## Step 6 — Output

Save as **`implementation-runbook-[company]-[YYYY-MM-DD].md`** in the account folder
`content/<active>/accounts/<account-slug>/` (see CLAUDE.md "Per-account outputs"). Tell the colleague it's
saved and **paste the prerequisites + the step outline inline** (so they can sanity-check what the
customer must supply before sending). Offer a docx export for a customer-ready document, and note that
any actual sending to the customer is a separate, explicitly-approved step.

Only when running under the Telegram cockpit, append a `⟦FILE:…⟧` sentinel at the very end of your response so the cockpit delivers the runbook automatically:

```
⟦FILE:/absolute/path/to/content/<active>/accounts/<account-slug>/implementation-runbook-[company]-[YYYY-MM-DD].md⟧
```

If the docx export is also produced, add a second sentinel for it. Use the real resolved absolute paths.

## Guardrails

- **Product-accuracy discipline** — tag capabilities SHIPPED/CONDITIONAL/ROADMAP against the *live build*, never present a design-target as live: `docs/playbooks/product-accuracy.md`.
- **Source of truth is the product's `runbook-spine.md` and the references it names**, in the order of
  authority it states. Never describe a screen, field, section, config key, command, or API route that isn't
  in one of those. If the design needs something none of them covers, flag it as "confirm with the product
  team / reference" rather than inventing it.
- **Never substitute another vendor's product.** If a fact is missing from the pack, the answer is a flag,
  not a memory.
- **Control-spine first + claim only what's enforced.** Centre the runbook on the spine as the reference
  defines it, and close with the capability-coverage matrix tagged **Enforced / Simulated / Design-target**.
  Never present a roadmap or preview capability as live, and never write "default-deny" for something with no
  policy attached.
- **Fail-open is the #1 category trap — every gate ships a `stranger → deny` assertion.** Never treat a
  lone success response as proof; require a forged/unauthenticated call → rejected and an out-of-scope
  agent → denied. Apply any compile/activate trap the spine documents before calling a gate enforcing.
- **Respect release reality** — 『the product's availability constraints from the reference — beta limits,
  per-tenant quotas, "coming soon" features』. Don't promise capabilities the pack doesn't claim as live.
- **Exact syntax matters.** Reproduce the reference's secret-reference, route, and link syntax verbatim.
- **Name what the customer must supply.** API specs, IdP details, downstream secrets, target URLs —
  surface these in prerequisites so the runbook doesn't stall mid-setup.
- **Authoring only.** This skill never provisions, logs in, or sends. Sending the runbook to the
  customer is a separate approved action.
- **Honesty rules** (same as `solution-design`): the product produces audit-ready *evidence* — it is not
  itself the customer's certification, and the customer still owns log retention and their compliance
  program. Claim certifications and compliance posture only as `product.md` (resolved above)
  and `profiles/<active>/knowledge/company.md` state them. Where the runbook claims a control is
  satisfied, say what evidence the validation produces, not that compliance is achieved.
- **Don't fabricate validation output.** Show the *expected* response shape; mark anything environment-
  specific as "varies by your deployment."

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
