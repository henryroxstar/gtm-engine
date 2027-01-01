# Solution Design — Document Assembly, Sections & Prose Spec

## Step 5 — Assemble the design doc

**No metadata header.** The customer overview opens with its title,
`# <Account> × <Vendor> — Solution Overview` (this H1 is what marks the file as the customer
overview), a one-line italic meta line, and — directly under it — the **sibling pointer**, an
invisible comment naming its appendix:

```
<!-- appendix: solution-design-<account>-<YYYY-MM-DD>-appendix.md -->
```

The pointer is what lets `design_lint` count appendix-resident coverage (assumptions, open
questions, component inventory, deployment) as answered. There is **no** visible
"Tier 1" divider heading in the customer file.

### The density budget — a correct design that nobody reads has failed

Two numbers govern the output. Hit both, in every mode:

- **One visual per section** (Step 4 visual rules). No run of prose longer than a screen without a
  diagram, component or table — the multi-screen text desert is where a reader silently gives up.
  `references/html-companion.md` lists the full set; **reach for one before writing a fourth
  paragraph.**
- **Customer overview ≤ ~2,000 words.** The appendix is a *separate file* (Step 6), never a longer
  scroll. A first draft over budget is cut, not reflowed.

**Any section over ~300 words is a component that got written as prose.** The usual offenders and
their conversions:

| Prose that keeps appearing | Write it as |
|---|---|
| The requirements, with where each comes from | `.req-groups`, grouped by driver |
| Today's channel and what it lacks | `.cstate` |
| A "stakeholder → what they do / get" table | `.who` — one card per party |
| The product's sequential per-request steps | `.gate-pipe` — authored **once**, then cross-referenced |
| A request passing between more than two parties | `.lanes` swimlane |
| Which part meets which requirement | `table.cov` with role labels |
| Two paths that differ in assurance (on-platform vs off, us vs status quo) | `.compare` panel |
| The V1 / V2 / not-building cut, open questions, capability tags | appendix: `.board`, `.statuses`, matrix + `.tag` pills |

### Plain language — limits, not a style note

- **No slogans.** Ban the "X, not Y" construction ("one use case, not two"; "a named authoriser, not
  just a verified agent") and slogan headings ("Clear about the boundary"). Say the fact.
- **No working-note phrases** on the customer page: "stated plainly", "the honest answer", "this
  design", "to be clear", "what we heard". They narrate the drafting, not the solution.
- **Everyday words.** "The other bank", not "counterparty"; "logged", not "governed exchange";
  "shows", not "surfaces". Outside §4 and §5, no undefined jargon; define each technical term where
  it is first used (or in the §1 Key terms). Count a repeated abstract noun — one used more than
  five times is doing a plain word's job.

Audit before you extend a doc you did not just write:

```bash
awk '/^#{1,3} /{if(h!=""){printf "%6d  %s\n",w,h} h=$0;w=0;next}{w+=NF}
     END{if(h!="")printf "%6d  %s\n",w,h}' content/<active>/accounts/<account-slug>/solution-design-<company>-<date>.md
```

**Colour-code by owner** — one colour per product suite or party, used identically in every diagram,
the `.who` cards, the swimlane and the coverage table, legended once with `.suite-key`. It is the
cheapest large clarity win available and it is routinely skipped. Resolve the colours from the kit
(`gtm_core.brandkit`, per-suite gradients) or the account's diagram palette, never from a website or
a previous doc.

### Claims — verified against a source, or off the customer page

- **A named regulation or framework is read, not remembered.** Fetch its primary document (the
  web-fetch MCP tools) and cite section and page for every requirement mapped to it (`small.cite`
  in `.req-groups`). Never characterise its legal status — rule, guidance, non-binding — from
  memory: quote how the document describes itself. A framework that says it is not regulatory
  guidance must not be called guidance.
- **Every "no X" claim is checked against how things work today.** "No record of what was sent" is
  false wherever an email trail exists; write what is actually missing (proof of who asked, proof
  of approval).
- **FAQ answers come only from stated requirements or the design.** An answer you inferred (who
  does which IT task, who supplies which fact, whether the record covers every case) goes to the
  internal file as an open question, not onto the customer page.

### Mode A — product-led

**Define the customer's own terms, not just the active company's.** A second reader won't know the
*account's* product names and acronyms either. §1 closes with a collapsible **Key terms** glossary
(`details.gloss`) defining each customer system/agent/acronym, the regulation or framework, and the
product terms the overview uses — one line each.

#### The customer overview — section order

**Executive summary (top of the doc, ≤150 words after the headline).** No diagrams, no jargon:

- **Headline** — the `.outcome` band: one line (`.o-after`) that names the problem the design
  solves, then a subline (`.o-sub`) that says how, and names the governing framework if there is one.
- Optionally the **trust strip** (`.trust-strip`) when the design turns on a request passing a
  short sequence of checks.
- **3–4 bullets, one or two sentences each:** **The problem** (the risk from intake question 2) ·
  **The solution** (who does what, in a line) · **The constraint** (the one limit that shaped the
  design) · **Who it's for**.

Then `---` and nine numbered sections:

1. **Requirements** — what the design must do, as `.req-groups` **grouped by driver**: the
   regulation it must meet, the framework it aligns with, ease of adoption (or whatever the drivers
   are — no more than four). Number R1…Rn **in group order** (renumber after any regroup). Each
   framework-derived requirement carries its citation (section + page) as `small.cite`. Close with
   the Key terms glossary.
2. **The problem** — lead with the risk the reader is trying to avoid (intake question 2), not with
   volume or effort. Diagram 1 / `.cstate` shows today's channel and what it lacks; then 2–4 bullets
   on what the design has to solve. Every "no X" claim checked (Claims, above). Quantify only where
   the numbers are real.
3. **The solution** — who does what, as `.who` cards: the customer, the integrator/partner (when
   jointly presented), and us. **Say explicitly who stays accountable** for the decision the
   regulator cares about — the design moves work, not accountability.
4. **How [the product] works** — the product primer from the product's `primer-glossary.md`, in
   plain language. A **first-class section, not a footnote** (Mode A only). The per-request steps
   are the `.gate-pipe`, each step tagged with the framework component it maps to; the steps walk
   the identity spine's legs in the order a request meets them.
5. **Architecture** — diagram 2 (target state) + walkthrough + `.suite-key`. Answer the one "why not
   the obvious alternative?" a reader will ask in two sentences. A real product screenshot may go
   here as a `<figure class="shot">` (from `profiles/<active>/knowledge/brand/product-screenshots/`,
   see that folder's `INDEX.md`, referenced relatively); it illustrates the *proposed solution*,
   not the customer's systems.
6. **How it works — end to end** — diagram 3: the representative request as numbered steps, a
   `.lanes` swimlane when more than two parties act, with `.ln-notes` for the fallback path and
   slow replies. Then state plainly **what is recorded and what is not** — this is where the
   customer page says where the record stops.
7. **Common questions** — FAQ accordions grouped by reader type (e.g. regulator, compliance,
   business owner, IT & security — from intake question 1). **At most two per reader type, each
   answer ≤ ~40 words**, answered only from stated requirements or the design.
8. **How each requirement is met** — `table.cov`: one row per requirement, one column per part,
   columns grouped under "technology" and "parties" headers, each cell a role label (Step 4 visual
   rules).
9. **Further reading** — a few categorized links: product docs, the primary documents of every
   regulation or framework the overview cites, the regulatory driver.

**Not on the customer page** — each has a home in the appendix or internal file, and moving it there
is the fix, not deleting it:

| Belongs elsewhere | Where |
|---|---|
| Maturity and enforcement tags, beta status | appendix A4 / A8 |
| Data residency or retention still open | appendix A2 |
| Service levels, NFR figures, pricing, any commercial term | nowhere — a design never quotes them (rule after A11) |
| Assumptions & open questions — any summary box | appendix A1 / A2 |
| The V1 / V2 / not-building cut; what the product does not do | appendix A2 (shipping board) |
| The "what we heard" discovery recap; talking points | internal file |
| Tier divider headings ("Tier 1 — …") | nowhere — the H1 marks the file |

#### The technical appendix (its own file)

Open the appendix with a one-line banner: *"Technical detail — for the customer's architects; omit
from the exec/customer copy."* This is where every caveat the customer page leaves out is written
down in full. Then:

A1. **Assumptions** — bulleted; every place the design assumes something not yet confirmed.
    **An assumption is ours to be wrong about.** Anything that is fixed and *not ours to choose* —
    a system that stays, a regulator, a change window, a beta limitation — is a **constraint** and
    belongs in A8, not here. Conflating the two is the specific failure: a constraint listed as an
    assumption reads as something we might revisit, and the customer's architect is the one who
    discovers, on the call, that we were designing against a boundary that never moves.
A2. **Open questions & dependencies** — bulleted, grouped (**Customer to provide / Decisions to make /
    Vendor to confirm internally / Beta constraint**). Carry forward unresolved discovery items.
    Close with the V1/V2 cut from Step 2 as the **shipping board** (`<div class="board">` — V1, V2
    recessed with `is-next`, "not building" dashed with `is-out`; see `references/html-companion.md`),
    framed as a **draft for discussion**.
A3. **Component inventory** — table of what gets configured: the product's components (from the product references). **The bridge to `implementation-runbook` — keep this heading and component inventory verbatim; the runbook consumes it.**
A4. **Identity, policy & data flow** — mapped to the product's processing steps; what's verified,
    enforced, injected, logged. **Lead with the identity spine** — for each agent in scope, walk every
    spine leg (identity, authorization, policy, audit — mechanics per the product's reference pack).
    Then close with a **capability-coverage matrix** — one row per capability the design claims, tagged
    **Enforced / Simulated / Design-target** (wrap each status in a companion pill —
    `<span class="tag ok">Enforced</span>` / `<span class="tag sim">Simulated</span>` /
    `<span class="tag warn">Design-target</span>`), aligned to the reference demo's matrix so nothing
    overclaims (the reference pack's deck/design-claims section is the ground truth for **Enforced** vs
    **Design-target** on the current build). Also state which of the product's features the chosen
    pattern exercises vs leaves on the table (lead with the flagship, real differentiators).
A5. **Standards alignment** — the crosswalk table from
    `profiles/<active>/products/<product>/references/standards-crosswalk.md`: requirement → product
    control → framework control ID → evidence artifact → owner. Cite only the 2–3 frameworks this
    account uses.
A6. **Shared responsibility** — a three-column table (**Product does / Customer does / Out of scope →
    the safety product**) + an **honest-scoping** note. Apply the honesty rules in
    `standards-crosswalk.md`: state the active company's real certs accurately (per
    `profiles/<active>/knowledge/company.md`) as a trust signal, **never assert the company lacks a
    certification**, and don't self-undermine.
A7. **Trade-offs & alternatives considered** — for each material choice (managed vs self-hosted;
    policy-in-product vs app-code; build vs buy; phased vs full), honest pros/cons and the
    recommendation. Write each one as a **decision record**, four lines, not a pros/cons blob:
    **Decision** (what we chose) · **Date** · **Alternatives** (what we did not choose) ·
    **What it cost us** (the thing we gave up, stated plainly). The last line is the one that
    earns the section: a trade-off with no named cost is a recommendation wearing a trade-off's
    heading, and six months later nobody can tell whether a constraint was weighed or missed.
A8. **Constraints** — what is fixed and not ours to choose, separately from A1's assumptions:
    systems that stay, the regulator and jurisdiction, the change window, licence or seat limits,
    data that may not leave a boundary, and any beta limitation of our own product. One line each,
    with **who owns it** — a constraint the customer can lift is a negotiation, and a constraint we
    imposed is a roadmap item.
A9. **Deployment topology** — where each component runs and in whose tenancy: our side, their
    side, region, and every boundary a request or a record crosses. A diagram plus a line per hop
    (Step 4 #5), or a table when there is no federation to draw. **Not optional**: "where does it
    run" is the first question security asks and the last one a design usually answers.
A10. **Glossary** — every term that means something specific here, defined in one line. Include the
    ones both sides think they share: what *we* mean by agent, policy, tenant, environment. A
    reader who guesses a definition disagrees with the design without knowing it, and that
    disagreement surfaces at implementation, not at review.
A11. **Internal appendix (omit from customer copy)** — persona mapping + codes (A5, persona #), ICP
    score, deal context, the "what we heard" discovery recap, talking points, and any FAQ answer
    that was inferred rather than stated. As a bulleted list, kept entirely out of the customer file.

**No quality requirements, service levels or commercial terms — ever.** A design never quotes
availability, uptime, latency or throughput targets, RPO/RTO, pricing, tier or capacity limits, or any
other commercial term, and does not list them as open questions either: they are commitments for the
commercial process, and a figure in a design reads as an offer the SA cannot make. Data location and
retention stay (A2): they are security and privacy questions. A platform behaviour the build must
respect, such as a vendor's tool time-out, is a constraint (A8), worded as how the platform behaves. A
qualitative trade-off ("whole answers are slower") stays; a figure attached to it does not.

**Formatting:** use real bullet lists (blank line before the list) and short paragraphs — never run
assumptions, open questions, or the appendix together as a dense block. The customer overview
should read comfortably on its own; the appendix can be denser.

### Mode B — bespoke

Same three files, the same Executive summary shape, the same plain-language limits and visual rules
(**never import gateway vocabulary** — see the guardrail).

#### The customer overview (Mode B)

1. **Requirements** — the jobs to be done and the constraints, stated as what the build must do
   (`.req-groups`), with a Key terms glossary.
2. **The problem** — the risk the reader is trying to avoid first, then what the manual workflow
   costs today (time, error), quantified where the numbers are real. Diagram 1 (the manual workflow).
3. **How this build works** — a one-paragraph plain-language summary of the proposed system, plus
   who does what (`.who`) and who stays accountable.
4. **Architecture** — diagram 2 (the bespoke layers + walkthrough).
5. **How it works — end to end** — the layer-by-layer walkthrough in plain language; for each layer,
   the grounding data source or API named. A swimlane when more than two parties act.
6. **What ships first — V1 / V2 / not building** — the V1 cut and the explicit **"not building (V1)"**
   list (mandatory and non-optional), framed as a **draft for discussion**. Mode B keeps this on the
   customer page: for a bespoke build the scope cut is what the customer is buying, not a caveat
   about a product.
7. **Common questions** — grouped by reader type, at most two per type, each answer ≤ ~40 words.
8. **How each requirement is met** — `table.cov`.

Assumptions, open questions, flagged risks and talking points go to the appendix / internal file,
as in Mode A.

#### The technical appendix (Mode B)

Banner: *"Technical detail — omit from the customer copy."* Then:

A1. **Assumptions** — every place the design assumes an API exists, a timeline is achievable, etc.
A2. **Open questions & dependencies** — what the customer must confirm before build starts.
A3. **Feature / feasibility assessment** — the full feasibility table from Step 2.
A4. **Tech choices** — the stack recommendation with brief rationale.
A5. **Trade-offs & alternatives considered** — a **decision record** per material choice, four
    lines rather than a pros/cons blob: **Decision** · **Date** · **Alternatives** · **What it
    cost us**. The last line is the one that earns the section.
A6. **Constraints** — fixed and not ours to choose, separately from A1's assumptions: systems that
    stay, the change window, the regulator, licence limits. One line each, with **who could lift
    it** — a constraint the customer can lift is a negotiation; one we imposed is a roadmap item.
A7. **Deployment topology** — where each component runs and in whose tenancy, and every boundary
    a request or record crosses. Not optional: it is the first question security asks.
A8. **Glossary** — every term that means something specific here, in one line, including the ones
    both sides think they share.
A9. **Internal appendix (omit from customer copy)** — deal context, ICP, persona notes.

No quality requirements, service levels or commercial terms, as in Mode A.

---

After assembling the draft, emit the gate marker on its own line:

⟦GATE:plan⟧

Do not finalise or save until the operator confirms, edits, or rejects the design above.

---

