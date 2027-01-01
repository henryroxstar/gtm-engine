# Profile Deepen — 5 Outside-In Research Waves Reference

Every fact gathered during `profile-deepen` must carry an explicit provenance tag:
- `[F]` — official filing, regulatory register, or primary technical documentation
- `[B]` — published third-party industry benchmark or analyst report (dated)
- `[P]` — verbatim first-party public pricing page on the company's own domain
- `[A]` — explicit assumption or inference requiring founder confirmation

Never invent zero-reader markdown files (do not create `market-map/*`, `commercial/revenue-model-inputs.md`, or `talent-market.md`). Only stage files read by live engine modules and skills.

## Wave 1 — ICP Taxonomy, Negative Gates & Scoring (`--wave 1` Fast Path)

Targets: `icp-personas.md`, `icp-scoring.toml`, `scorecard.toml`, and `products/<slug>/PRODUCT.md` (when product-scoped).

1. **`icp-personas.md`** — ground buyer seats, pain hierarchy, trigger events, and buying committee objections.
2. **`icp-scoring.toml`** — replace flat `weight = 30` starter cohorts with:
   - Non-increasing `[[cohort]]` weights (highest-priority segment first) + distinctive `description_keywords`
   - Explicit `[geo_bonus]` covering every market in `PROFILE.md` `target_markets`
   - First-class `[exclude]` block:
     - `industry_keywords` (e.g. staffing, recruitment, agencies, dev shops)
     - `description_phrases` (e.g. `"custom software shop"`, `"outsourcing agency"`)
     - `domains` (bare registrable hosts only — never URL paths or free-mail hosts)
     - `academic_tlds` (e.g. `[".edu", ".ac.uk"]`)
     - `use_account_relations = true` (drops direct rivals, central banks, regulators, government bodies, `.gov` endings while preserving `HOLD_KINDS` like exchanges/clearing houses)
   - Scoped `[intent].topics` listing **category-specific** buying intent topics only (never generic IT/cloud topics). Every topic here must match `market-scan-config.md ## Intent topics` in Wave 5.
3. **`scorecard.toml`** — define weighted `[[axis]]` blocks summing to `ceiling`, `required_inputs`, and `tiers` (`A`/`B`/`C`) for post-research qualification (§R19).
4. **`products/<slug>/PRODUCT.md`** (optional, product-scoped) — deepen architecture, deployment model, and verified capabilities.

## Wave 2 — Official Regulatory Registers & Hold Boundaries

Targets: `regulators.toml`, `strategic-accounts.toml`.

1. **`regulators.toml`** (`schema = 1`, `reviewed = "YYYY-MM-DD"`) — verify official supervisory bodies per target market using closed `BODY_KINDS` (`central-bank`, `regulator`, `government`, `exchange`, `clearing`, `standards`, `self-regulatory`, `public-health`). List bare registrable domains and exact aliases (`>= 4` chars).
2. **`strategic-accounts.toml`** — list named Tier-0 strategic/ecosystem partner or board-level accounts (`[[account]]` with `name` and `domains`) that require executive routing review rather than automated outbound.

## Wave 3 — Buying Motion & Verbatim First-Party Public Pricing

Targets: `buyer-journey.md`, optional `commercial/pricing.toml`.

1. **`buyer-journey.md`** — map trigger event → evaluation/PoV workflow → security/legal review → procurement & expansion path, removing any unresolved `⚠️` starter markers.
2. **`commercial/pricing.toml`** — **strict first-party rule:** only stage `commercial/pricing.toml` if the company's own public website publishes verbatim monthly or annual tier prices (`[P]`). If pricing is gated or "contact sales", **do not stage proxy `[A]` guesses** into `pricing.toml` — leave it absent (`internal_material_needed`) and add one crisp pricing confirmation question in the closing summary.
   When you do stage it, write exactly the shape `gtm_core.commercial` reads (the `commercial-proposal` skill quotes from it). `knowledge_staging stage` refuses any other shape and names each problem; fix the draft and stage it again:
   - **`[meta]`**: non-empty `source` (the page and its date), `currency`, and `as_of` as a **quoted** ISO date (`"2026-01-31"`, not bare `2026-01-31`). `tax_note` is optional.
   - **Prices**: a monthly price sits under a leaf named `price_month`, `price_month_from` (a starting price for a custom tier), or `floor_month`, or as any number under `[addons]`. Every `[tiers.<id>]` table carries `price_month` or `price_month_from`. Other numbers (seat counts, limits, allowances) keep any other name, so nothing multiplies them by months. A published annual price becomes `price_month` = annual ÷ 12, with the annual figure noted in a comment. No price is negative.
   - **`[open_questions.<id>]`**: one table per question, each with non-empty `question`, `evidence` and `status` strings, never `id = "bare string"`. Record each gap the page leaves (a missing tier, an ambiguous unit) here.
   - **Revenue share** (optional): each `partner.revenue_share.*_sourced` value is a fraction in (0, 1].

   ```toml
   [meta]
   source   = "Pricing page, example.com/pricing (checked 2026-01-31)"
   as_of    = "2026-01-31"
   currency = "USD"
   tax_note = "All fees exclude sales tax."

   [tiers.starter]
   price_month = 49
   seats       = 3        # a count, not a price

   [tiers.enterprise]
   price_month_from = 900

   [addons]
   extra_seat = 15

   [open_questions.enterprise_floor]
   question = "Is 900/month a floor or a typical Enterprise price?"
   evidence = "The page says 'from 900/mo' and gives no seat count."
   status   = "OPEN"
   ```

## Wave 4 — Competitors, Adversarial Personas & Outbound Fact Registry

Targets: `competitors.toml`, `competitive-positioning.md`, `premise-vocab.toml`, optional `role-vocabulary.toml`, `claims.toml`, `proof.toml`, `angles.toml`, `adversary-testing/<persona>-viewpoint.md`, `adversary-testing/objection-digest.md`.

1. **`competitors.toml`** (`schema = 1`) — real direct and adjacent rivals with bare registrable `domains` (never URL paths, never free-mail), `tier` (`direct` | `adjacent` | `si-channel`), `aliases`, and `watch_urls`.
2. **`competitive-positioning.md`** — head-to-head comparison grounded in dated primary docs. Never assert a competitor lacks a capability without citing a dated primary source.
3. **Outbound Fact Registry (must stay internally consistent):**
   - `premise-vocab.toml` (`schema = 1`, `[premise.<id>]` with `claim`, `min_distinct`, and non-empty `terms = [...]`).
   - `role-vocabulary.toml` — stage **only** if Wave 1 introduced custom buyer seats outside `DEFAULT_VOCABULARY`.
   - `claims.toml` — mark claims derived from public web pages without repo-local source verification as `status = "conditional"` (never fake `status = "verified"` without primary local evidence).
   - `proof.toml` — dated regulatory anchors, published benchmarks (`figure_kind = "measured"` | `"illustrative"` | `"none"`), and verifiable public outcomes.
   - `angles.toml` — mark outside-in angles as `status = "draft"` referencing valid `seat`, `premise`, `claim`, and `proof` IDs. Promotion automatically regenerates `hook-matrix.md` cleanly.
4. **`adversary-testing/`** — draft concise skeptical buyer viewpoint memos and roll up top objections into `adversary-testing/objection-digest.md`.

## Wave 5 — Live Intent Calibration, Kinetic Chains & Web-Sweep Vocabulary

Targets: `market-scan-config.md`, `kinetic-chains.toml`, `web-sweep.toml`.

1. **`market-scan-config.md`** — populate `## Intent topics` with the exact category-specific topic names pinned in `icp-scoring.toml [intent].topics`. If Vibe/RocketReach autocomplete is connected, calibrate against real provider taxonomy; otherwise tag unverified topics `[verify-in-feed]` at `$0` spend. Update news, developer, and regulatory source tables.
2. **`kinetic-chains.toml`** — define domain-specific multi-event trigger cascades (`[chains.<name>]` with `events` of length `>= 2`, `max_duration_days`, and `description`).
3. **`web-sweep.toml`** — customize `ai_vocabulary` and `[queries]` (`newsroom`, `hiring`, `eng`, `regulatory`, `funding`, `incident`) for the company's category.
