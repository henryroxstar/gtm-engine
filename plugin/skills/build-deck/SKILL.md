---
name: build-deck
description: >-
  Build an on-brand sales deck, one-pager, POC proposal, or partner brief. Not for commercial
  pricing offers. Trigger when the user says "build a deck for [company]", "make slides for
  [persona]".
metadata:
  version: "0.13.0"
  phase: "4"
  capability_tier: core
  latency_class: marathon
---
> **Heads-up (multi-minute workflow):** Before starting your first tool batch, give the operator a 1-line summary of the scope and expected duration (typically 2–15 minutes).


# GTM — Build Deck

Produce a tailored, on-brand deck the colleague can present, share, or export as PDF.
Content is grounded in the active company's knowledge pack and personalised to the named account and persona.

**Two output modes:**
- **Mode A** — `.pptx` via `plugin/skills/build-deck/scripts/render_deck_pptx.py` (or `python-pptx` using `DeckCanvas`). Default. Works anywhere, no external sidecar required.
- **Mode B** — Slidev, on-brand, cinematic, polished. The brain authors `slides.md`; the
  **deck-renderer sidecar** renders it via the `mcp__deck__export_deck` tool (no local toolchain).

---

## Step 1 — Load context & bind active profile

> Resolve the **active profile** first (if not already in the system prompt, run `uv run python -m gtm_core.active_profile show`). Everything loads from `profiles/<active>/`, never `plugin/`.
> Resolve the canonical **account folder** via `uv run python -m gtm_core.account_folder "<company name>" --profile <active> [--domain <domain>]` so all research, outlines, prep notes, and deck outputs are saved as durable evidence under `content/<active>/accounts/<account-slug>/`.
> Read the company brand and deck preferences from `PROFILE.md` (`brand_name`, `deck_byline`, `deck_speaker`, `deck_named_people`, `deck_proof_policy`, `deck_release_labels_on_slides`, `deck_cta_default`, `deck_appendix_pptx`, `deck_appendix_slidev`) — never hardcode a company name.
> Read the per-product files (`claims.toml`, `proof.toml`, `product.md`, `icp-personas.md`, `case-studies.md`) only through the `python -m gtm_core.resolve_knowledge <file> --profile <active> [--product <slug>]` calls below and read the path each prints; pass `--product` when the run is bound to one product, never open `knowledge/<file>` directly.

1. **PROFILE & Deck Preferences** — `profiles/<active>/PROFILE.md`. Pull: `name`, `title`, `email_signature`, `language`, `brand_name`, `deck_byline`, `deck_speaker`, and all `## Deck defaults` keys:
   - **Byline default = brand (`deck_byline: brand`).** Unless `deck_byline: name` is set (or the user explicitly says "put my name on it"), decks are attributed to the **company brand (`brand_name`), not the colleague's personal name or the CEO's name**. Use `deck_speaker` for the presenter line; do **not** print personal names on the cover or in `config.yml speaker.name`. This affects decks only — outreach still uses `email_signature`.
   - **Named people (`deck_named_people`).** When `none` (default), never print our CEO's name or individual buyer/attendee first names inside slide cards — keep attendee names in `deck-prep-notes-[company]-[date].md` so the deck remains forwardable across the customer's organisation.
   - **Proof policy (`deck_proof_policy`).** When `verified_only`, never add unapproved "tested in pilots" lines or named customer logos without permission; use verified architectural proof from `proof.toml` (`python -m gtm_core.resolve_knowledge proof.toml --profile <active> [--product <slug>]`) or anonymised cohort outcomes from `case-studies.md` (`python -m gtm_core.resolve_knowledge case-studies.md --profile <active> [--product <slug>]`).
   - **Release labels (`deck_release_labels_on_slides`).** When `off`, use clean product names on slide titles, badges, and cards — never group core slides by "Shipped vs Beta vs Roadmap" and never print `Public Beta`, `Closed Beta`, `Early Access`, or version tags on core slide headers (carry maturity context in speaker/prep notes or on a dedicated Product Appendix card's bottom status pill).
   - **Default CTA (`deck_cta_default`) & Appendix mode (`deck_appendix_pptx` / `deck_appendix_slidev`).** Apply the profile's default CTA (e.g., scoped technical whiteboard session + self-serve sandbox link, never an unapproved "free trial") and default appendix policy unless the user asks otherwise.
2. **Primary-source product & claim registries (mandatory before drafting any slide)** —
   - **`claims.toml`** (`python -m gtm_core.resolve_knowledge claims.toml --profile <active> [--product <slug>]`) and **`proof.toml`** (resolved above) — the machine-readable source of truth for what each capability does, its verification status (`enforced` / `conditional` / `roadmap`), its `say_instead` phrasing, and its `do_not_say` bans.
   - **`profiles/<active>/products/<product>/PRODUCT.md`** and **`profiles/<active>/products/<product>/references/`** — load the `PRODUCT.md` and code-level reference notes for the lead product and every sibling product under `profiles/<active>/products/` that may be in scope. `product.md` (resolved below) is a condensed narrative summary; how-it-works claims, token formats, protocol versions, and cryptographic primitives **must** be verified against `claims.toml` and `products/<product>/PRODUCT.md`.
3. **`product.md`** (`python -m gtm_core.resolve_knowledge product.md --profile <active> [--product <slug>]`) — high-level product suite, solution themes, competitive positioning.
4. **`icp-personas.md`** (`python -m gtm_core.resolve_knowledge icp-personas.md --profile <active> [--product <slug>]`) — ICP segments, persona cards, value props ranked by role.
5. **`case-studies.md`** (resolved above) — case-study selection map; pick the closest proof story.
6. **`profiles/<active>/knowledge/company.md`** — the company story, mission, standards contributions, verified URLs.
7. **Account dossier, market-harvest, or prior call-prep / prospect files** in `content/<active>/accounts/<account-slug>/`.

---

## Step 1.3 — Pre-outline account & regulatory fact-check gate

Never wait until after the first build to verify customer facts or regulatory scope:

1. **Account facts verified from primary public sources.** If no fresh `deck-research` file exists, verify every customer fact you plan to cite (firmographics, customer counts, launch dates, named partner integrations, internal platform names, and whether their agents are advisory vs. action-taking) against the customer's own public website, docs, or filings, and save the findings in the account folder. Tag each fact **confirmed** or **assumed**. Anything unconfirmed must be framed on the slide as *"our read"* or asked as a discovery question — never stated as flat fact.
2. **Deck central premise must cite evidence.** The deck's core thesis about the customer's transition (e.g., moving from copilot advice to automated filing) must rest on a dated public source or dossier citation, never `"our own framing"`.
3. **Regulatory & framework applicability check.** Before citing any regulation or standard (e.g., EU AI Act, MAS TRM, FINRA, CBP 19 CFR Part 111) on a slide, verify not only that the instrument is real, but that **this specific buyer's jurisdiction, entity type, and business activity are actually covered by it**. Drop any framework that does not apply to the buyer's actual operations.

---

## Step 1.4 — The account dossier is binding, not background

If an `account-dossier-[company]-*.docx`/`dossier-spec.json` exists in the account folder, it is
**not** optional colour — it decides the register, the guardrails and every question the deck is
allowed to ask. Read it before writing a single headline. Three blocks bind:

1. **"WHO [buyer] IS — AND HOW TO ENGAGE" + the DO / DON'T two-column.**
   - The DO column sets the **register**: which argument frame this buyer answers to. A buyer who
     has never once raised governance, model risk or auditability in public will not buy risk
     reduction — the same facts have to arrive as throughput, growth, or differentiation.
     **State the register explicitly in the Step 5 gate, with the dossier line that justifies it.**
   - Every DON'T becomes a deck-wide guardrail, checked mechanically by `deck_lint` D3 (it compiles
     the column into banned patterns). These are the traps that lose a room: congratulating a buyer
     on an award a competitor won, claiming a platform has no governance to someone who sits on its
     advisory board, asserting a regulatory deadline that does not exist.
2. **"QUESTIONS TO ASK".** This is the **only** source of on-slide questions (see Step 4.4). If the
   deck needs a question the bank does not have, write it into
   `deck-questions-[company]-[date].md` in the account folder **with its provenance** — an
   extension a reviewer can see, rather than an invention nobody checked.
   **Open that file with a `**Register.**` paragraph** naming the frame every question in it must
   hold, and the dossier line that justifies it. One sentence, before the table. No gate can check
   the tone of a question, so the register has to be written down where the next author — or the
   next you, three weeks on — reads it before adding a row. A deck loses a room by asking a
   risk-framed question of a growth-framed buyer far more often than by asking a bad one.
   Keep the file's **slide numbers current**: `deck_lint` prints where the questions actually are
   on every run, precisely because reordering slides silently invalidates them.
3. **"HONESTY NOTES".** Each line becomes a presenter-note boundary (⛔ never say / ⚠️ verify first).
   These are the claims that would be found out in month two.

If no dossier exists, say so at the gate — the deck can still be built, but it is being written
without a read on the buyer, and the register is a guess.

---

## Step 1.5 — Deck-research dossier (consume if present)

Look for a `deck-research-[company]-*.md` dossier in the account folder
`content/<active>/accounts/<account-slug>/` (produced by the
`deck-research` skill). This is the structured account intelligence keyed to the slot manifests in
`../deck-research/references/slot-manifests.md`.

- **Present & fresh (≤30 days):** Load **Layer 1** for narrative grounding (firmographics, agentic
  maturity, regulatory posture, why-now, proof). After persona routing (Step 3), read the **Layer 2**
  slot-fill block for the routed template and drop each fill straight into the matching
  `outline.md` slide. Carry every `[^n]` footnote marker through; reproduce the dossier's `## Sources`
  in the deck's source footer. This replaces improvised slot-filling in Step 4.
- **Present but the routed persona has no Layer-2 block yet:** offer to run `deck-research` to add just
  that persona's block (cheap — fills from existing Layer 1, no re-research), or proceed with
  improvised fills.
- **Absent:** offer to run `deck-research` first for a sourced, reusable dossier. If the user
  declines, fall back to the normal flow below (full backward compatibility).

**Cohort dossier — fallback only, never a co-equal source.** If the profile ships `knowledge/use-cases/`
and the account's workflow matches one of the cross-org cohorts in `knowledge/use-cases/README.md`'s
table, its **§10 (deck-ready block)** is a ready-shaped talking-point angle you may use to fill a slide
**only where the deck-research dossier (above) is absent or thin for that slot** — never let it override
or conflict with an existing Layer-2 fill. **Check freshness first:** past its "On refresh (Nd)" window,
treat its claims as unconfirmed and say so in the deck's source footer rather than presenting them as
current; never upgrade a `Flagged`/`(~unverified~)` tag. Every claim pulled from it still passes through
Step 1.6's capability-coverage re-tagging like any other source.

---

## Step 1.6 — Product capability claims: verify against `claims.toml` & code-level notes

If this deck makes **product capability claims** (any slide that asserts identity, credentials,
policy, tool-gating, prompt redaction, federation, or audit), `claims.toml` (resolved above),
`profiles/<active>/products/<product>/PRODUCT.md`, and the product's code-level `references/` notes are
the source of truth — **not** the sales narrative alone.

This is the deck-specific application of the shared **product-accuracy discipline**
(`docs/playbooks/product-accuracy.md`):

- **Trace every how-it-works claim to `claims.toml` and `products/<product>/PRODUCT.md`.** Use exact,
  code-verified mechanics (e.g., exact protocol versions like OpenAPI 3.0, exact redaction token
  formats, exact key derivation paths and curves, exact audit endpoints). Never invent capabilities
  such as "sub-millisecond latency", "air-gapped deployment", or "immutable cryptographic audit log"
  when `claims.toml` bans them in `do_not_say`.
- **State architectural conditions in plain buyer language on the slide.** Where `claims.toml` or
  the code-level notes state that a behaviour depends on configuration or caller token structure
  (e.g., policy evaluation reading caller identity from a signed JWT, or audit payload logging
  depending on policy settings), state that condition cleanly on the slide (*"Evaluates attached
  OPA policies and reads the principal identity from your signed token"*). **Never** print raw YAML
  config keys (`default_effect: deny`, `input.source_auth`), internal repository comparisons, or
  internal file paths (`profiles/...`, `PRODUCT.md:117`) on customer-facing slides.
<!-- lint-ok SD11: three pairs, all restatement rather than contradiction. This bullet forbids
     showing a Design-target as live; the bullet above it requires leading with what the same
     reference pack tags Enforced, and Step 4.5 requires keeping Design-target capabilities on a
     labelled roadmap band — the same rule from three sides. The third pair reads narrative
     evidence ("a deck put a generated image on six argument slides, deleted them") as a
     requirement to do it. Adjudicated 2026-09-22. -->
- **Never show Design-target / roadmap items as live controls.** Frame roadmap items only if the
  buyer specifically asks where the platform is going, never as a shipped control.
- **One Box = One Product by architectural boundary (never group by release stage).** When a deck
  covers multiple products from `profiles/<active>/products/`, capability overview slides must
  allocate **one distinct card/column per product**, anchored to the **architectural boundary**
  each product governs (e.g., Agent & Tool Traffic · LLM Prompt & Completion Traffic · Principal Key
  Custody & Signing). Use clean product names on slide headers and cards — never group core slides
  by `SHIPPED vs PUBLIC BETA vs ROADMAP` and never clutter slide headers with release-state badges.

The product produces **audit-ready evidence**; it is **not itself certified** against the frameworks
it evidences — a slide may say "evidence for X", never "certified / compliant with X".

---

## Step 2 — Gather inputs

Ask in **one short message** (skip any item already provided by the user):

- **Company / audience** — name + segment (Enterprise / Startup / Partner) + primary persona or role.
- **Output mode** — Mode A (pptx, default) or Mode B ("on-brand", "slidev", "polished").
- **Backgrounds** — generate AI backgrounds with the image tool this run has? (yes / no / auto — auto = yes for Mode B, no for Mode A unless requested).
- **Personalisation hooks** — specific pain, why-now signal, case-study preference. Leave blank to auto-select.
- **Language** — defaults to PROFILE language.

If the user has already given all this context, proceed without asking.

---

## Step 3 — Detect persona, select template, and map customer workflows to product scope

Map the primary persona or role signals to a template using the routing table in `references/slide-outlines.md`. Always prefer the persona-specific template (A4–A10, A-S1, A-S2) over the generic A1 discovery deck.

**Quick routing (full table is in slide-outlines.md):**

| Persona signals | Template |
|---|---|
| Legal · Privacy · Compliance · Risk · Audit · Counsel · CLO · GC · DPO | **A5** |
| CTO · Head of Platform · VP Eng · Enterprise/Cloud Architect · Infra | **A6** |
| Partner Platform Owner · Enterprise Architect (cross-org) · BD partner | **A7** |
| AI/Platform Engineer · Solutions Architect · technical evaluator | **A8** |
| Head of Product · BD/Monetisation · Revenue (agent commerce) | **A9** |
| Head of AI · VP Applied AI · AI Platform Lead · AI Product | **A10** |
| Startup CEO / CPO | **A-S1** |
| Startup CTO / Lead Engineer | **A-S2** |
| Mixed committee / persona unknown | **A1** |
| One-pager leave-behind | **A2** |
| PoC proposal | **A3** |
| Systems Integrator (SI) / channel / technical CoE partner | **A4** |

### Step 3.5 — Work backwards from customer workflows to product scope

Before writing the outline, perform an explicit **Customer Workflow → Product Boundary mapping**:

1. **Inventory the customer's concrete workflows and existing controls** from the account dossier and market-harvest (what they have *already built and solved* inside their perimeter vs. the production or cross-boundary workflows they are scaling next).
2. **Check every product under `profiles/<active>/products/*/PRODUCT.md`** against those workflows:
   - Which architectural boundary does each customer workflow cross (e.g., tool/API execution, external LLM prompt stream, legally binding human-principal signing, cross-org authority lookup)?
   - Explicitly classify each product in the profile as **In Scope** (naming the exact customer workflow it serves) or **Out of Scope** (naming why it is excluded), and present this scope check at the Step 5 outline gate so no relevant product is accidentally omitted.
3. **No redundant generic product slides.** Once an overview slide introduces the in-scope product suite by architectural boundary, any subsequent slide covering a sibling product must map it to a **concrete customer workflow** rather than repeating a generic feature overview.

---

## Step 4 — Build the outline

Using the selected template from `references/slide-outlines.md`:

1. **Slide titles & Concession-First Problem Framing ("Solved Today vs. The New Seam")** — lead with the problem or outcome, personalised to the named company. On the Problem/Gap slide (and Partner/SI positioning slides), **always credit what the customer or partner has already built first** (Left column: *"Solved Today in [Company]'s Stack"*), then isolate the exact runtime or cross-boundary seam that remains open (Right column: *"The New Runtime Seam"*). Never imply a sophisticated engineering or SI team has "no governance".
2. **Body** — 3–4 bullets max per slide. Ground each in `claims.toml`, `products/<product>/PRODUCT.md`, `product.md`, or `icp-personas.md`. No invented claims, and **no internal file paths** (`profiles/...`, `content/...`, `PRODUCT.md:117`, `claims.toml`) in slide bodies or source footers — cite only public sources and public documentation URLs on slides.
3. **Proof** — apply `PROFILE.md` `deck_proof_policy`, `proof.toml`, and `case-studies.md`. Never invent "tested in pilots" or add named people/logos without approval.
4. **CTA** — final core slide always ends with **one specific, symmetric ask** matching `deck_cta_default` (e.g., a scoped technical whiteboard session on one workflow + self-serve portal link).
5. **Visual assets** — after building the outline, open `references/slide-library.md` and check the persona mapping table at the top. For the selected template, insert the recommended library slugs at the slide positions indicated. Add a `[Library: SLUG]` note in the Visual notes field of the relevant outline slide — do not fabricate or omit the visual. For Mode B (Slidev), copy the full spec from `slide-library.md` into `outline.md`. For Mode A (`python-pptx`), render native vector architecture cards/flows via `plugin/skills/build-deck/scripts/render_deck_pptx.py` or embed brand assets from `profiles/<active>/knowledge/brand/`.
6. **Product claims = `claims.toml` & code-note bound (Step 1.6)** — every slide that asserts a product capability must match `claims.toml` (`enforced` or cleanly stated `conditional` architectural prose) and `products/<product>/PRODUCT.md`. Allocate one card/column per product by architectural boundary; keep release-state labels out of slide headers. Say "audit-ready evidence", not "certified".
7. **Slide budget & Appendix Policy** — one core slide per four minutes of meeting (60 min → **15 core slides**).
   - **Mode B (Slidev live screen-share, `deck_appendix_slidev: none`):** no appendix by default (`deck_lint` D6 enforces both).
   - **Mode A (`.pptx` leave-behind/shareable deck, `deck_appendix_pptx: links-1`):** always close with **1 "Where to Go Next" verified links slide** by default (and for `A4` Partner/SI decks, or when requested, include the **4-slide Product Overview + 1 Links slide appendix** [5 appendix slides total]), passing `--allow-appendix` to `deck_lint`.
   - **Verified Links Slide rules:** every URL on the links slide or appendix cards must come strictly from `PROFILE.md`, `company.md`, or `products/<product>/PRODUCT.md` (never invent URLs), must sit on its own dedicated single line at `8.5pt–9.5pt` so it never wraps mid-path, and must be verified live before handoff.
8. **Word budget (~45 words a slide) & Customer-Safe Speaker Notes vs. Seller Prep Notes.**
   A slide is a prompt for a conversation, not a document read aloud. `deck_lint` D10 warns past 55 words and errors past 90, counting component props (`AskBox question=`, `:tests`, `:layers`) as on-slide text, because that is what the audience reads. Every sentence you take off a slide moves into the presenter notes — the argument survives intact, it just stops competing with you for the room's attention. What never gets cut to hit the budget: sourced quotes, regulator language, standard numbers, and the dossier's questions.
   - **Mode B (`slides.md`):** place presenter notes inside the slide's trailing HTML comment block (`<!-- ... -->`), prefixed `SAY, don't print:`. **Never nest** `<!-- lint-ok ... -->` inside another `<!-- ... -->` comment (nested `-->` closes the outer HTML comment early and leaks raw presenter notes onto the rendered slide!); always put `<!-- lint-ok ... -->` on its own line *above* the presenter notes comment.
   - **Mode A (`.pptx`):** PowerPoint speaker notes (`notes_slide`) are **customer-visible** whenever the `.pptx` file is emailed or forwarded. Therefore, `.pptx` speaker notes must be **100% customer-forwardable** (clean executive narrative talk track — **zero** `SAY, don't print:` prefixes, **zero** `⛔` / `⚠️` markers, **zero** `PRECEDENT:` tags, and **zero** internal coaching). Write all seller-only guardrails (`⛔` / `⚠️` honesty notes, `PRECEDENT:` citations, attendee mapping, and trap questions) into a companion **`deck-prep-notes-[company]-[YYYY-MM-DD].md`** file in the account folder. (`render_deck_pptx.py` automatically strips seller markers from `.pptx` notes into `deck-prep-notes-*.md`, and `deck_lint` D11 enforces that no seller markers remain in `.pptx` notes.)
9. **Argue from the buyer's unit of work, not yours.** Read every slide that names a cost the
   buyer bears and draft the version that names an **asset they would own** instead, then compare.
   "The template can't carry the policy" and "the policy layer is a library nobody has built" are
   the same fact; only the second tells him what to build, and only the second survives an
   architect. The same move applies to questions: "how much bigger is that engagement?" asks him to
   price *our* interest, "how heterogeneous is the stack you actually meet?" asks about his week.
   **When the audience-framed version also turns out to be the more accurate one, that coincidence
   is the tell that you have found the real argument** — a slide that only works from our side is
   usually a slide resting on something we have not checked. Do this once at the outline, before
   any of it is drawn; re-framing a slide after its diagram exists costs a component rewrite.

---

## Step 4.4 — Place the questions (a deck that asks nothing is a broadcast)

The deck is a qualification instrument. Questions go **on the slides**, at the beat where each one
lands — not gathered on the closing ask, where they read as an interrogation and arrive after the
argument is already over.

- **One question per chapter beat, one per slide, none on the CTA.** By the time the ask is up you
  should already have the answers, and the close is stronger for quoting them back.
- **Every question comes from the dossier's bank** (Step 1.4) or from the deck's own
  `deck-questions-[company]-[date].md`, which records each question with its provenance.
- **Frame every question in the buyer's register.** The same question can be asked as exposure or
  as upside; a growth-register buyer will answer one and deflect the other. "How many agents are
  stuck waiting on sign-off?" and "how many of the agents you've shipped are in production versus
  pilot?" surface the same number — only one of them is a question a proud CEO enjoys answering.
- **Prefer questions the buyer can answer from memory**, about their own work. A question that
  needs research gets a promise to follow up, which is not an answer.
- **The value chapter's questions are Phase 4; the objection slides are Phase 5**
  (`docs/playbooks/sales-questions-by-deal-phase.md`). Phase 4 is the one place the evidence is strongest:
  in major sales it is *implication* and *need-payoff* questions that separate winners, because
  they get the **buyer** to state the value. So a value slide whose questions are all "does this
  solve your problem?" is asking the buyer to grade our pitch; "how much is that costing you over
  a year?" is asking them to size their own. Phase 5 is where the deck usually overreaches: the
  finding there is that the strong move after an objection is a longer pause and less talking, so
  an objection slide is a **label and a question**, not a rebuttal with three supporting bullets.
  A slide that answers an objection the buyer has not raised has raised it for them.
- Use `<AskBox question="…" />` in Mode B or `canvas.ask_box(...)` in Mode A. `deck_lint` D2 enforces placement, count and sourcing on both modes.

---

## Step 4.5 — Plan the visuals (before any image is generated)

**A generated image cannot explain a mechanism. Only a diagram can.**

This is the rule the whole step now hangs off, and it was learned the expensive way. An August
2026 partner deck put a generated image on six argument-carrying slides, deleted the prose those
slides had used to make their case — because the image was "carrying" it now — and shipped
something the reviewer described as *"background photos and a couple of headline points."* Every
gate passed. D7 saw a visual, D10 saw a short slide. What the images actually did was restate the
headline in metaphor: a queue of cubes behind a gate is a picture of the sentence "few get signed
off". It adds nothing a reader can act on.

The failure has a precise shape, so it has a precise rule:

> **Never delete explanatory content because an image is present.** Content leaves a slide in
> exactly one direction: into a *diagram* that holds the same information as structured labels, or
> into the presenter notes. It never evaporates into a picture.

Three tiers, in this order.

1. **Diagrams as code — the default for anything that carries an argument.** Free, vector in the
   PDF, themeable, correctable, and every label stays real text. Walk the *content shape →
   component* table at the top of `references/slide-library.md` and route each argument slide to
   the component matching its shape:

   | The slide's shape | Component |
   |---|---|
   | One request, two organisations, and the wall between them | `EntityCrossing` (`state="broken"` / `"resolved"` — one drawing, two states, which is the mirror) |
   | A request crossing a boundary, and the checks it must pass | `FlowSequence` (same two states; use `EntityCrossing` when the two sides are separate companies) |
   | Two spans over the same entities, and the gap between them | `ScopeMap` |
   | A wide intake narrowing through one gate | `GateFunnel` |
   | What carries across engagements vs what restarts each time | `ReuseTrack` |
   | Self-attested vs verifiable by a counterparty | `ProofContrast` |
   | Requirements, each carrying its dated source | `ReqAnchors` |
   | A sequence · layers · before/after · tests · an audit record | `FlowTrack` · `StackDiagram compact` · `DuoGrid` · `BreakTests` · `TerminalWindow` |

   If a slide is a wall of prose, it is a slide whose shape you have not identified yet. If none of
   these fit, write a new SVG component in the theme — that is cheaper than a paid render and it
   never has to be verified by eye.

   **Draw the whole picture, not the flattering half.** A schematic persuades because it reads as a
   statement of fact, which is exactly why a partial one is worse than a paragraph: it asserts
   completeness it does not have, and the one person in the room who knows the omission will say so.
   So a review funnel shows the checks that already pass (`state: 'clear'`), a reuse track shows the
   band that genuinely does carry, and a requirements strip lists the requirements your product
   does not answer. The concession is not a cost — it is what makes the gap on the same slide
   credible. When a slide's argument is "here is what is missing", the first thing to draw is what
   is not.

   **Then audit the concession for the same fault.** A corrected diagram can still overclaim in a
   subtler way. *Not packageable is not the same as not reusable*: a delivery mechanic tells you how
   something ships, never how often it is genuinely rebuilt. Before drawing "they redo this every
   time", find the real unit of repetition — work that repeats per *client* and work that repeats
   per *pattern* are different quantities, and the second is usually far smaller. If the thing
   clusters by use case, jurisdiction, or industry, it is a library, and the honest slide names the
   library they should own rather than billing them for a rebuild they do not actually do. That
   version is both more accurate and the better offer, which is the tell that you found the real
   argument.

2. **Generated imagery — chapter dividers and the cover. That is the whole list.** These carry no
   argument, so an atmospheric image costs nothing there and gives the deck its series identity.
   Plan them as a set from one style seed. **Do not put a generated image on a slide that is making
   a point** — if you think one belongs there, the real finding is that the slide's diagram has not
   been drawn yet.

3. **Anything with text baked into pixels — gated and verified.** Pin every label in a spec at the
   plan gate *before* any paid call, then run a **vision accuracy check** against that spec before
   the image may ship: look at the generated image and confirm each label is spelled correctly and
   says what the spec says. Precise text — regulator names, standard numbers, quotes, statistics,
   product names — never goes in pixels at all; it stays in the DOM. A garbled regulator name in
   front of a buyer costs more than the text it saved. You cannot see the image you just generated
   unless you go and look at it.

**Zero, tier 0 — real motion, when the argument is "the product does this."** A 6-second product
capture outperforms every one of the tiers above on the slide it fits: nothing sells "this actually
works" like watching it work. Reach for it before diagrams-as-code specifically on product-proof
slides — a live demo, a real dashboard, a real flow — not as a replacement for argument slides that
have no product to show.

| Skill / module | Wire into |
|---|---|
| `demo-capture` → `<SlidevVideo>` | product-proof slides (a real flow, recorded once, reused) |
| `screen_ui` scenes (`gtm_core/screen_ui/`) | animated `role: screen` panels — a fabricated UI walkthrough when no real capture exists |
| `excalidraw-diagram` / `json-canvas` / Slidev's built-in Mermaid | an alternative to hand-rolling a new SVG diagram component when one doesn't already fit tier 1 |
| `diagram-design` / `gtm_core.diagrams render --format svg --profile <active>` | a **brand-token** architecture, sequence, deployment or data-flow SVG dropped straight onto a slide — labels stay real text, the palette resolves from `BRAND.toml` rather than being typed, and a wrong label is an edit instead of a re-render |
| `infographic-data` | one real data visual per chapter — a chart, not a `StatBlock` restating the same number |

If none of these fit and tier 1's catalog has no matching shape, only then write a new SVG
component (tier 1's fallback) or fall through to tiers 2–3 above.

**Live and print can want different densities.** When a slide's live-room version and its printed
page should genuinely carry different amounts of content — a live slide rests on one number, the
PDF a recipient reads later needs the table that number came from — author both with Slidev's
`<RenderWhen context="main">` / `<RenderWhen context="print">`, per
`profiles/<active>/knowledge/deck-composer.md`. This is not a default wrapper on every slide; it's
for the specific slides where deleting content to fit the room, or padding the room with a table
nobody will read live, would both be wrong.

State the plan in the Step 5 gate as one line per visual: purpose · slide · component *or* label
spec · prompt intent.

---

## Step 4.6 — Worked-example reality check (build from the customer's process inward)

Every deck must include **1–2 concrete worked customer workflow slides** instead of generic feature lists or three crammed mini-scenarios. Before putting a worked example in the outline, verify four things from the **customer's real process inward**:

1. **Real inputs & document bundle:** What actual documents, data payloads, or API parameters enter this workflow in the customer's industry (e.g., commercial invoice + packing list + bill of lading + arrival notice for a customs entry, not a single guessed document), backed by a primary domain or regulatory source?
2. **Who is legally accountable & what triggers a review:** Who holds the legal licence or sign-off responsibility (e.g., the licensed customs broker under 19 CFR Part 111, the broker-dealer principal under FINRA Rule 3110), and what real domain condition triggers an exception or human sign-off (e.g., tariff classification ambiguity, dual-use screening, margin concentration — never a fictional dollar threshold invented from our product demo)?
3. **What the downstream system actually sees:** Does the external regulator or counterparty system see the AI agent, or does it only see the submitting enterprise's credentials/signature? State the boundary accurately: show where our control layer records internal principal-to-agent attribution vs. where a principal signature or credential crosses the external boundary.
4. **Every product step traced to code-level notes:** Trace each step of our product's intervention to `claims.toml` and `profiles/<active>/products/<product>/PRODUCT.md` (and `references/`), stating any configuration or token condition on the slide (*"reads the broker identity from your signed token"*).

---

## Step 5 — HITL approval gate (always required — even on rebuilds)

**Do not generate images or render the deck until the outline is approved.** Approving review suggestions or feedback on a prior draft **never** skips the Step 5 outline gate for a rebuild.

**Approve the argument, scope, and preferences — not just the titles.** The gate must explicitly surface the register, the concession split, the product scope check, the proof policy, named-people policy, CTA, and appendix mode:

```
## Outline for review — [Company] · [Template] · [Mode]

**Register:** [throughput / growth / differentiation / risk] — because [the dossier line that says so]
**Solved Today vs. The New Seam:** [what we credit their stack for already solving] → [the exact runtime/cross-boundary seam we address]
**Product Scope:**
  - **In Scope:** [Product 1 (boundary role)] · [Product 2 (boundary role)]
  - **Out of Scope:** [Excluded products from PROFILE.md + why]
**Worked Examples:** [Workflow 1: inputs, accountable actor, review trigger, source] · [Workflow 2 (if any)]
**Proof & Precedents:** [exact proof point from proof.toml / case-studies.md, aligned with deck_proof_policy]
**Named People & Attribution:** [deck_speaker brand attribution · deck_named_people policy]
**The Ask (CTA):** [one sentence matching deck_cta_default]
**Budget & Appendix:** [N] core slides for a [M]-minute meeting · Appendix: [links-1 / product-5 / none]
**Visual spine:** [slide N: diagram component / shape] · …

| # | Slide | The claim | Rests on | Asks |
|---|---|---|---|---|
| 1 | [title] | [what this slide asserts] | [confirmed public source / claims.toml ID / dossier line] | — |
| 3 | [title] | [Solved today vs. new seam] | [source] | [the on-slide question] |
...

**Claims needing a precedent or a caveat:** [outcome claims · regulatory binding status · conditional product mechanics]
**Output:** [Mode A: deck-[company]-[type]-[date].pptx + deck-prep-notes-[company]-[date].md] OR [Mode B: slides.md → `mcp__deck__export_deck` in `content/<active>/accounts/<account-slug>/`]

→ Reply **"go"** to proceed, or tell me what to change.
```

The "Rests on" column is the honest one: if a row reads "our own framing", that slide is an
opinion — replace it with a verified source or reframe it as a discovery question before presenting the gate.

Exception: if the user explicitly said "just build it", "go for it", or replied **"go"** to this outline gate — proceed directly.

---

## Step 6 — Build the diagrams, then generate the atmosphere

**Diagrams first, and they are the part that matters.** Write every component the Step 4.5 table
routed to, wire the real content into its props, and look at each one in the dev server before
moving on. A diagram slide is finished when someone who has not read the notes can point at the
picture and say what breaks and why. This step costs nothing and needs no provider.

Then — and only for dividers and the cover — generate imagery **as a series** with the image tool
this run has: Higgsfield in an operator session, `gemini_image` in a headless run (where
Higgsfield is not mounted). Use the canonical prompts and palette from `profiles/<active>/knowledge/brand-notes.md` (section:
"Higgsfield Background Images"). Backgrounds (`bg-title.png` · `bg-problem.png` · `bg-cta.png`) are
the baseline. A `problem-resolution-mirror` is served by **one component in two states** —
`EntityCrossing` when the two sides are separate organisations, `FlowSequence` otherwise — never by
a generated before/after pair. Same geometry, same labels, only the marks and the path change,
which is a parallel no two renders can hold.

**Rules that come from things that went wrong:**

- **One seed, one series.** Generate the spine in a single batch with a shared style sentence.
  Images from different sessions read as clip art next to each other; a sealed-towers image and a
  bridged-span image from the same batch read as one argument.
- **Wordless.** No text in the prompt, none expected in the output — the model cannot spell
  reliably at this size, and text in pixels cannot be re-themed, translated, or corrected.
- **Cost preflight, every time.** Higgsfield's `get_cost` before the call (`gemini_image` meters
  itself), checked against the PROFILE budget cap. Generation is metered and the **daily cap is real** — it has blocked a requested image
  mid-build.
- **On refusal or cap:** do not silently drop the visual. Reuse the nearest image from the existing
  series, and record in `IMAGES.md` what was intended and what to re-roll when the cap resets.
- **Prompt hygiene:** avoid phrases that trip the provider's safety filter on ordinary subjects —
  "financial district" has produced a false positive on architectural photography. Reword rather
  than retry.
- **Write `VISUALS.md`** into the deck folder, diagrams first: for each argument slide, the
  component carrying it and what it draws; then for each generated image, the slide it serves, the
  full URL, and the **localisation steps** (save into `inputs/images/`, switch the `image:` line to
  the local path). A deck presented offline without that last part falls back to a flat background
  mid-meeting.

Save to `inputs/images/` inside the deck folder (Mode B) or to the outputs directory (Mode A).

If no image tool is available or the user declined imagery, **nothing about the argument changes** —
the dividers get colour fills per `profiles/<active>/knowledge/brand-notes.md` and every explanatory
slide is untouched, because none of them depended on a generated image in the first place.

---

## Step 7 — Render

### Mode A — Native `.pptx` via `render_deck_pptx.py` (`DeckCanvas`)

Build the `.pptx` using the committed helper **`plugin/skills/build-deck/scripts/render_deck_pptx.py`** (either by passing a declarative `deck-spec-[company]-[date].json` to `uv run python plugin/skills/build-deck/scripts/render_deck_pptx.py <spec.json> <out.pptx> --prep-notes <deck-prep-notes.md>` or by importing `DeckCanvas` from `plugin/skills/build-deck/scripts/render_deck_pptx.py`):

- **Brand colours & typography:** resolved from `profiles/<active>/knowledge/BRAND.toml` (`uv run python -m gtm_core.brandkit --profile <active>`) and `profiles/<active>/knowledge/brand-notes.md`. Never hardcode hex values in the skill prompt.
- **Title slide:** dark canvas (`palette.canvas`) + accent bar. Headline white large. Byline + date bottom-left using `deck_speaker` (brand attribution) by default.
- **Auto-fitted slide titles (zero card collisions):** `DeckCanvas.content_slide()` automatically scales title font size (`30pt` for ≤50 chars, `26pt` for ≤65 chars, `22pt` for >65 chars) and computes the exact vertical clearance so 2-line titles never collide with cards below `y = 1.48"`.
- **Single-line URLs & Links Slide:** every documentation or repo URL on a card or on the closing `"Where to Go Next"` links slide sits on its own dedicated line at `8.5pt–9.5pt` with a live clickable hyperlink (`r.hyperlink.address`) so it never wraps mid-token across lines.
- **Customer-safe `.pptx` notes + seller prep notes:** `DeckCanvas.notes()` strips any `SAY, don't print:`, `⛔`, `⚠️`, or `PRECEDENT:` lines from the `.pptx` `notes_slide` (writing them into `deck-prep-notes-[company]-[YYYY-MM-DD].md` instead) and `DeckCanvas.save()` automatically patches `<p:notesMasterIdLst>` in `ppt/presentation.xml` so PowerPoint never reports a repair warning when opening speaker notes.

Name the output file **`deck-[company]-[template]-[YYYY-MM-DD].pptx`** (plus **`deck-prep-notes-[company]-[YYYY-MM-DD].md`** and **`deck-questions-[company]-[YYYY-MM-DD].md`**) and save to the account folder `content/<active>/accounts/<account-slug>/`.

### Mode B — Slidev via the deck-renderer sidecar

No local workspace is required: the brain composes `slides.md` and the `mcp__deck__export_deck` tool
renders it against the sidecar's baked deck-theme. Write the deck source + input files into the
account folder under the resolved content root (`gtm_core.paths.resolve_content_root()` →
`content/<active>/accounts/<account-slug>/`). Compose `slides.md` from these inputs:

**`config.yml`** — populate with:
```yaml
deck:
  name: "[company]-[deck-type]-[date]"
  title: "[deck headline from slide 1]"
  subtitle: "[PROFILE deck_speaker] · Prepared for [persona role], [company]"
  exportFilename: "deck-[company]-[date]"
  defaultSubBrand: "[PROFILE default_product]"
  aspectRatio: "16/9"
  canvasWidth: 980

speaker:
  # Default = brand attribution. Only use the colleague's personal name if deck_byline: name.
  name: "[deck_byline=brand → PROFILE brand_name; deck_byline=name → PROFILE name]"
  title: "[deck_byline=brand → PROFILE deck_speaker; deck_byline=name → PROFILE title]"
  shortBio: "[brand: one-line product framing from product.md (resolved above); name: one sentence from PROFILE voice/voice.md]"

event:
  name: "[company] · [PROFILE default_product name] [deck type]"
  location: "Remote"
  date: "[month year]"
  format: "Discovery call"
```

**`voice.md`** — populate from PROFILE `name`, `title`, and the personality framing in icp-personas.md for the selected template. Match register to persona: precise/evidence-first for legal (A5), technical-direct for engineers (A8), strategic for platform/AI leaders (A6/A10).

**`recent-news-factoids.md`** — pull the 4–6 most relevant recent signals for this account's industry and market (from the latest radar/market-scan output or `profiles/<active>/knowledge/`). Format: one signal per bullet with date and source.

**`outline.md`** — write the full slide-by-slide content spec. For each slide:

```markdown
## Slide N — [slug]

**Core message:** [one sentence]
**Layout:** [cover / content / split / table / cards / closing]
**Click count:** [N] (optional — for animated reveals)
**What to say:**
- [bullet 1]
- [bullet 2]
**Visual notes:** [layout component hints; include bg reference if applicable, e.g. "full-bleed bg (inputs/images/bg-title.png), HeroTitle layout"]
**Source references:** [public source citations only on slides; map internal knowledge refs in prep notes]
```

After writing all input files, **compose `slides.md` directly** from them (the brain's job — apply
the layout/component catalog from `profiles/<active>/knowledge/deck-composer.md`). Write `slides.md`
into the same account folder (`content/<active>/accounts/<account-slug>/`), named exactly
`slides.md`. Do **not** add a `theme:` field — the sidecar pins it. Place any `<!-- lint-ok ... -->`
directives on their own line **outside and above** the slide's presenter notes comment (`<!-- ... -->`),
never nested inside it. There is no `compose.js` step on the sidecar path. Then render via the deck MCP tool (Step 7b).

> **Runtime note (headless/VPS).** The Slidev/Playwright deck toolchain (`node`, `npm`, `npx`, the
> Slidev deck workspace) is **not present in the headless VPS environment**. The following are
> all denied by the least-privilege policy and will **never** succeed regardless of rephrasing:
> - `node`/`npm`/`npx` commands
> - `python3 - <<'PY'` heredoc (stdin code execution — same policy floor as `python -c`)
>
> If any of the above is denied, **STOP — do not retry it** (retrying only burns budget and changes
> nothing). Produce the deck **source** (`slides.md` + input files) and hand off: tell the operator
> "deck build/export must be run locally — run it from your Terminal." This note applies to every
> shell command in Steps 7 and 7b below.

> **Operator-run fallback (only when the deck tool is absent).** If the `deck` MCP tool isn't
> available (sidecar not configured → `deck_renderer_url` unset → the `deck` server is omitted), fall
> back to a local build/export by the operator: hand off the deck **source** (`slides.md` + input
> files) and tell the operator to run it from their Terminal in their local Slidev deck workspace (e.g. `npx slidev --port 3030` or `npx slidev export`). Do **not**
> attempt `node`/`npm`/`npx` yourself — they are denied by the least-privilege policy; retrying only
> burns budget. This fallback applies to Steps 7 and 7b below.

---

## Step 7b — Export (Mode B default = PowerPoint, not PDF)

**Default deliverable is `.pptx`.** The sidecar's `pptx` format flattens the deck to
compressed images natively — small and instant to load, no manual `slidev export` →
`pdftoppm` → python recipe to run. A Slidev PDF export is a legitimate ask (the user
may want an editable/vector artifact). A theme that rasterizes its own ambient/blur/
gradient-text layers with no print-mode fallback bloats the PDF; `gtm_core.deck_lint
--theme` (D9) catches that pattern before export, and `deck_export_verify`'s
bytes-per-page ceiling backstops a stale or reverted theme.

Render by calling **`mcp__deck__export_deck`**:

- **PPTX (default):** `mcp__deck__export_deck(slides_md_path=<abs path to slides.md>, format='pptx')`
- **Editable/vector PDF (only if the user explicitly asks):**
  `mcp__deck__export_deck(slides_md_path=<abs path to slides.md>, format='pdf')`

`slides_md_path` is the absolute path to the `slides.md` you wrote in Mode B, under
`content/<active>/accounts/<account-slug>/`. The tool returns the output path. **On a `[deck-error]`
string, DO NOT retry** — surface it to the operator and use the operator-run fallback above.

---

## Step 7c — Definition of Done (unified across Mode A `.pptx` and Mode B `slides.md`)

A deck is not done because it rendered. Run these gates in order and report the results — every one of
them exists because its failure shipped into a review.

**0 · Deck-level consistency (Mode B `slides.md`) — runs everywhere, including headless.**

```
uv run python -m gtm_core.deck_consistency <slides.md>
```

Rules: **C1** concentration (no component above 35%) · **C2** breadth (12+ slides → 8+ distinct
components) · **C3** layout run-length (max 2 consecutive) · **C4** tempo · **C5** reach past
the default five · **C6** a component the theme does not ship (Vue renders it as *nothing*, so
the slide silently loses its content — this is what shipped an `AskBox` deck the sidecar could
not render).

Errors block. Suppress a rule that is genuinely wrong about a deck with
`<!-- lint-ok C3: reason -->` inside the offending slide — same convention as `deck_lint`.

**1 · Deck Lint (runs on BOTH Mode A `.pptx` AND Mode B `slides.md`) — runs everywhere, including headless.**

```
uv run python -m gtm_core.deck_lint <deck.pptx or slides.md> \
    --profile <active> \
    --dossier <account-dossier-spec.json> \
    --inputs <deck inputs/ dir or account folder> \
    --template <A1–A10> --minutes <meeting length> [--allow-appendix]
```

`deck_lint` inspects `.pptx` archives and `slides.md` files alike, enforcing:
- **D1** layout & `.pptx` bounding-box geometry (catches 2-line title-to-card vertical collisions and narrow-card URL wrap risks)
- **D2** on-slide discovery questions (one per beat, none on CTA, traced to the dossier or `deck-questions-*.md`)
- **D3** dossier `DON'T` guardrails
- **D4** claim classes (outcome precedents, regulatory binding status, verbatim quotes)
- **D5** presenter notes presence + `.pptx` `<p:notesMasterIdLst>` XML integrity
- **D6** slide budget & appendix policy (`--allow-appendix` when Mode A includes the closing links/product appendix)
- **D10** slide word budget (~45 words target; >55 warn, >90 error)
- **D11** customer-artifact hygiene (blocks internal file paths `profiles/...`, `PRODUCT.md:117`, raw YAML config keys on slides, and seller-only markers `SAY, don't print:` / `⛔` / `⚠️` / `PRECEDENT:` inside customer-visible `.pptx` speaker notes)
- **D12** active-profile `claims.toml` `do_not_say` enforcement + release-stage badge check on core slides
- **D13** link & URL verification against the profile knowledge pack and account inputs

Errors block. Warnings are judgement calls — read them, then either fix or say why not. A rule
that is genuinely wrong about a slide can be suppressed with `<!-- lint-ok D4: reason -->` inside
that slide; naming the tier and the reason is the price of the exemption.

**2 · Fit probe (Mode B) OR Visual Raster Inspection (Mode A) — local verification.**

- **Mode B (`slides.md`):**
  ```
  node scripts/deck_fit_probe.mjs <deck-dir>
  ```
  Walks every slide at its **max click count** and measures the real DOM against the clipping
  boundary. `✗` is a clipped slide with a screenshot to prove it; `!` is under 24px of headroom —
  one edit from breaking. This is the authority: where it disagrees with the linter's D1 estimate,
  the probe is right. **A `v-click` element still occupies its box, so clicks never buy space.**

  > ⛔ **A SCREENSHOT IS NEVER EVIDENCE ABOUT LAYOUT IN SLIDEV. Measure the DOM.**
  > On Slidev, the scaled canvas and transformed SVG text do not survive a downscaled capture
  > reliably. Measure `getBBox()` against container bounds (`--slidev-slide-scale`) rather than
  > trusting a browser screenshot alone.

- **Mode A (`.pptx`):**
  Convert the `.pptx` to PDF via LibreOffice (`soffice --headless --convert-to pdf <deck.pptx>`), run `deck_export_verify.py` (Gate 3 below), rasterize every page (`pdftoppm -jpeg -r 150 <deck.pdf> <prefix>`), and view every slide image to confirm zero text overflow, zero card collisions, and single-line URL formatting before presenting to the user.

**3 · Export verify — the export can succeed and be empty, or succeed and be bloated.**

```
uv run python scripts/deck_export_verify.py <deck.pdf> --slides <slides.md>
# or for Mode A (.pptx converted to .pdf):
uv run python scripts/deck_export_verify.py <deck.pdf> --pages <expected_slide_count>
```

Page count, a bytes-per-page **floor** and **ceiling**, and embedded ink. If you authored a **new**
Slidev theme component, also run:

```
uv run python -m gtm_core.deck_lint --theme .engine/deck-theme
```

before calling it done — this is D9, the static check that catches raster-bloating CSS patterns.

**4 · Typography — runs everywhere, including headless.** Invoke the `ui-typography` skill in
enforcement mode against the composed deck: hierarchy that actually reads as hierarchy
(not four headings at the same visual weight), consistent scale steps, no orphaned single words
on a wrapped line, and every URL on its own single line.

On the headless path, local browser/LibreOffice gates belong to the operator: hand off the source and say plainly which gates you ran and which you could not.

---

## Step 8 — Output

Tell the colleague:
- **Mode A:** "Deck saved as `deck-[company]-[type]-[date].pptx` (with seller notes in `deck-prep-notes-[company]-[date].md`) in the account folder `content/<active>/accounts/<account-slug>/`." Report the `deck_lint` and `deck_export_verify` results, and offer to adjust any slide.
- **Mode B (default):** "Deck saved as `deck-[company]-[type]-[date].pptx` (flattened, fast-loading) at the path the deck tool returned, in the account folder `content/<active>/accounts/<account-slug>/`. Editable `slides.md` lives beside it — edit it and re-run `mcp__deck__export_deck` after changes." Offer to adjust any slide content.

Only when running under the Telegram cockpit, append a `⟦FILE:…⟧` sentinel for the .pptx so the Telegram cockpit delivers it automatically:

```
⟦FILE:/absolute/path/to/deck-[company]-[type]-[date].pptx⟧
```

Put this on its own line at the very end of your response, after all prose.

---

## Guardrails

- **Never fabricate** customer quotes, statistics, or case-study outcomes not in `case-studies.md` or `proof.toml`.
- **Claim only what's enforced in `claims.toml` and `products/<product>/PRODUCT.md`.** Trace every how-it-works claim to `claims.toml` and the product's code-level notes (`D12` enforces `do_not_say` bans automatically). State architectural conditions in clean prose on the slide — never print raw YAML config keys or internal file paths (`D11`). The product gives audit-ready **evidence** — it is not itself certified against the frameworks it evidences.
- **One Box = One Product by architectural boundary.** Never group multi-product overview slides by release stage (`Shipped vs Beta vs Roadmap`), and never put release-state badges on core slide headers (`D12`).
- **Build worked examples from the customer's real process inward (Step 4.6).** Verify the actual document bundle, the legally accountable party, the real review trigger, and what the downstream system actually sees before mapping product steps.
- **Keep `.pptx` speaker notes customer-safe (`D11`).** Never leave `SAY, don't print:`, `⛔`, `⚠️`, or `PRECEDENT:` inside `.pptx` `notes_slide`; put seller coaching in `deck-prep-notes-[company]-[date].md`.
- **Never skip the Step 5 HITL gate** (even on rebuilds after review feedback) unless the user explicitly bypassed it.
- **Outline before images** — generate backgrounds only after outline is approved.
<!-- lint-ok SD11: the pair for this bullet is the narrative in Step 4.5 that a deck once put a
     generated image on six argument-carrying slides and they were deleted. That is the evidence
     for this rule, read as a requirement to do it. Adjudicated 2026-09-22. -->
- **A generated image never carries an argument** — dividers and the cover only. An argument slide
  gets a diagram component or it is not finished (Step 4.5, D7 `image is doing the explaining`).
- **Never cut prose because a visual appeared** — content moves into a diagram's labels or into the
  presenter notes, never into nothing. A slide can fail by saying too little just as easily as too
  much (D10 `under-explained`).
- **Slides sparse** — 3–4 bullets max per content slide. Split if longer.
- **No invented claims or unverified links** — every factual claim and URL must trace back to a knowledge file or a verified source in the account folder (`D13`).
- **Mode B fallback** — if the `deck` MCP tool returns a `[deck-error]` or is absent (sidecar not configured), do not retry: either hand off `slides.md` for the operator-run local render (see the fallback note in Mode B) or fall back to Mode A and note it.

### The four claim classes (`deck_lint` D4 checks all of them)

Product capabilities are covered by `claims.toml` and `PRODUCT.md` above. These four are the ones that slipped past it, each on a real deck:

- **Outcome claims** — "shorter security review", "more margin", "higher win rate". A claim about
  what happens to the buyer's business needs a **precedent** in the presenter notes (`PRECEDENT: …`
  or a source link) or it must be reworded as a question the buyer answers themselves. Say what the
  design does; let them draw the conclusion.
- **Outcome accuracy** — say what actually happens. Security review rarely *kills* an agent; it
  **descopes** it, and the descoped version ships without the capability that justified the build.
  The precise version is both more defensible and more alarming.
- **Regulatory claims & buyer applicability** — verify that the cited framework actually covers this
  buyer's jurisdiction and business activity (Step 1.3), and carry its binding status in the notes
  (voluntary · non-binding · no deadline · consultation not yet issued). **Never sell on "the
  regulator requires this."** A compliance officer who reads their own regulator will correct you,
  and the room is gone.
- **Quotes and borrowed terms** — a quoted string must exist **verbatim** in the deck's `inputs/`,
  and a borrowed term must be attributed on the slide. Two regulator phrasings and one buyer quote
  reached slides on one partner deck without existing anywhere; that is what the check is for.

### Questions and visuals

- **A deck that asks nothing is a broadcast** — questions on the slides, from the dossier's bank,
  one per beat, none on the CTA (Step 4.4, D2).
- **A slide of prose is a slide whose shape you haven't found** — route it through the content
  shape → component table before writing another paragraph (Step 4.5, D7).
- **~45 words a slide.** Past that you are asking the buyer to read while you talk, and they will
  do neither. Cut into the presenter notes, never into the sourced evidence (Step 4 item 8, D10).
- **Never bake precise text into a generated image.** Short uppercase labels are fine and make an
  image explanatory; regulator names, standard numbers, quotes and statistics stay in the DOM
  where they are crisp and correctable. Every label-bearing image passes a vision check first.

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
