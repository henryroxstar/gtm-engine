# Prospect — Output Generation, Consolidation & Dossier Sweep

**Step 10 — Generate outputs.** Run `python -m gtm_core.run_state --profile <active> [--product <slug>] start-stage --stage output` before this step and `... complete-stage --stage output` after it. Run-level files under `content/<active>/prospects/`; per-account
packs under `content/<active>/accounts/<canonical-slug>/`, per the rule in Step 1. **The bullets
describe outputs; the command order is fixed: `prospects_import finalize` (merges `latest.json`,
emits the HubSpot CSV) → `consolidate` → `lanes route` → the status block (Step 12).**
- `prospects-YYYYMMDD.md` — header + one section per account (per-account template). Pull the **recommended opening hook** from the hook matrix (don't free-write); map a case study from `case-studies.md` (resolved as above) — when the account is in a vertical with an industry pack, prefer that pack's **"Matching proof shape"** for the proof and seed the hook from its **"Email angles"** (industry-level `[bracketed]` fills only, never account-specific).
- `prospects-YYYYMMDD-hubspot.csv` — one row per contact, per the CSV map.
- **Fold this run's emails into the loadable pool now — don't wait for the whole flow to finish.**
  Consolidating emailed contacts into a sequencer-ready list has historically been a manual,
  end-of-flow step the operator often can't reach (a run gets interrupted, or only part of the
  flow runs) — exports then pile up invisibly, since `latest.json` is account-level and never
  holds person+email rows. Run consolidate right after `finalize` (below) has written the CSV, so
  even a run that stops here still lands its emails:
  ```bash
  python -m gtm_core.prospects_consolidate consolidate --profile <active> --require-dnc
  ```
  It builds the pool and deletes nothing: retention is never part of a prospect run (a separate,
  operator-initiated `gtm_core.retention_sweep` prints a plan first and refuses to act while any
  campaign is unfinished). Consolidate dedupes by email against every prior `prospects-*-hubspot.csv`, excludes the Do Not Contact
  list (`--require-dnc` enforces the 24-hour freshness check so suppression cannot run against a stale cache. The cache has one writer, `python -m gtm_core.suppression write-dnc-cache --profile <active>`,
  fed the provider's own list (`list_dnc_lists` → `get_dnc_items_by_id`, every page); never write the file by hand. A company with
  no sequencer connected has no provider list, and the run itself records that as a dated state the check accepts. When the check
  refuses and this run has the sequencer's read tools, refresh the cache and rerun with the flag; when it has none (a pack's
  prospect step does not: the run read the list before the step, so a refusal means that read failed), rerun without
  `--require-dnc` and report `dnc-cache-not-fresh` in the run summary — nobody is enrolled until the enrolment step has read the
  provider's list itself, and SKILL.md Step 10 says the same), and gates by deliverability confidence — RocketReach A/A- or
  `verified`/`account-folder-verified` → `sequences/ready-to-load.csv` (the **one** visible list,
  safe to load today); everything else with no or weak signal → the hidden hold queue
  `sequences/.pool/needs-verification.csv` (needs a verification pass, never load blind); known-bad
  grades → excluded and logged. The full audit `master-list.csv` and all snapshots also live under
  `sequences/.pool/` — so a human browsing `sequences/` sees exactly one load file. Consolidate is also
  person-unique and cross-address DNC-clean when the suppression cache is kept fresh (the same human under two email formats, or already
  contacted under a different address, is collapsed/excluded).

  **Correcting a fact on a row that already exists is a DIFFERENT write, and the obvious one is
  wrong.** Consolidate skips an already-present email except to re-rank its confidence, and no flag
  re-reads `why_now` from an export — so a corrected clause written into `ready-to-load.csv` (or
  any pooled CSV) is silently discarded by the next consolidate. A lock does not help: the file is
  *rebuilt*, not raced. On 2026-08-29 one batch was lost to this three times, twice after being
  re-applied under `gtm_core.locks.profile_lock`. The record's durable home is the **account**:
  ```bash
  python -m gtm_core.signal_backfill --list <list.csv> --records <records.json> \
    --profile <active> [--product <slug>] --promote
  ```
  `--promote` writes each record onto its account in `latest.json` and reports any record whose row
  has no account rather than dropping it; the next `consolidate` carries it back onto every row.
  Aiming `--out` at a pooled CSV is refused outright. A record that carries a `verdict` also stamps
  the account's `verdict_on` with today's date, and so does `prospects_state mutate --set
  verdict=… --reason "…"`. The stamp is what lets a newer research `send` lift pool rows still
  holding an older `re-angle`. Without it the account's verdict can only make a row stricter.
  `consolidate` promotes only `re-angle` → `send`, only on a stamp newer than the row's, and only
  when the account carries its clause, source, date and evidence. `drop` never moves. Always pass
  a new `--reason` with the verdict: the reason travels with it, and a stale one would sit beside
  the `send`.

  **"How many emails are ready to send"
  is always consolidate's `ready_to_load` output, never a hand-built or dated list.**
- For **each Tier-A (🔥)** account: `prospects-YYYYMMDD-outreach-[company-slug].md` using the Tier-A pack template — a pre-drafted **4-touch / 2-channel arc** (LinkedIn first, then email, over ~12 days) threading **4–6 personas** with role-differentiated first lines. The exact touch shape lives in `references/output-templates.md`, which renders the ceiling `voice.md` sets — do not restate a touch count here, or the two drift (they did: this file said 5 while `voice.md` said 4, and packs shipped both). **Read `profiles/<active>/knowledge/voice.md` first**; every line must pass the voice rules. These are drafts — never auto-send, and never presented as sendable until the pack passes `gtm_core.outreach_lint pack --format prospect-pack` with zero errors (run it `--batch` over the run so cross-account subject/hedge reuse is caught too).
- **Nurture split (5/95):** fit-but-cold accounts (Tier-B, heat 0) get **no meeting-ask sequence** — list them in the run file under "Nurture" with a suggested monthly no-ask value touch (give-first artifact, LinkedIn presence). A later signal promotes them into a sequence.
- **Refresh the outreach log** — after writing this run's outreach pack(s), regenerate the cross-run rollup so there's always one place to see everything drafted:
  ```bash
  python -m gtm_core.outreach_log build --profile <active>
  ```
  This rebuilds the cross-run log under `content/<active>/prospects/`: `outreach-log.csv` (one row per person per sequence, plus every drafted pack, with each person's email text), `outreach-log.md` (the readable version, with any findings) and a stamp. It parses every pack under `content/<active>/accounts/*/prospects-*outreach-*.md` (this run's and all prior ones) and reads — never writes — the sequencer records (`cells.toml`, the closed-out `contacted-*.csv`, the Saleshandy figures), so it is only as current as the last figures refresh. Idempotent and cheap (0 credits, no LLM call); safe to run even if this run produced zero Tier-A packs. Exit 1 means it wrote the log but something needs a look (read its last line); exit 3 means it did not write and the previous log stands.
- If appending to a local tracker spreadsheet, add the run's rows now.
- **`content/<active>/prospects/latest.json`** — **MERGE this run's accounts in; never overwrite the file.** `latest.json` is the **cumulative** dashboard-state file: it holds every prior run's accounts *and* the operator's between-run `status` edits (disqualified/replied/do-not-contact). Writing only this run's items destroys all of that (a real incident — 2026-07-19). **Do not hand-write this file.** Pass the scorer's published items (`company`, `segment`, `market`, `score`, `tier`, `contact_name`, `contact_title`, the Step 7 record, `verdict`) to `gtm_core.prospects_import finalize`:
  ```bash
  python -m gtm_core.prospects_import finalize --profile <active> [--product <slug>] [--identity-only] \
    --items <path-to-items.json> --source-run <run-id>
  ```
  Or stage them first via `python -m gtm_core.prospects_import stage-standard --items <items.json> --out <staged.json>` before merging. `finalize` normalises every item (`--standard` is accepted but is now a no-op), derives the canonical slug `id`, merges atomically into `latest.json` and emits `prospects-<run-id>-hubspot.csv`. **It fabricates nothing:** `verdict`, `category_relation`, `signal_subject`, `signal_agent_kind` and `lane` stay blank unless you supplied them, and the record gate then BLOCKs that row honestly — so supply them. A blank never overwrites a populated field, and `verdict` moves only when supplied, so re-discovering an account with a minimal item cannot erase what is on it. A `tier: drop` / `verdict: drop` item is recorded as `verdict: drop`, `lane: excluded`, never exported, and counted as `refused` in the JSON summary. `--source-run` is a bare segment (no `/`, no `..`); an invalid value prints one `ERROR:` line, exits 2 and writes nothing.

  **Bulk mode:** the same command with `<scored-items.json>` as `--items` — one call merges and
  emits the HubSpot CSV, so bulk mode needs no separate CSV-writing pass.
  Each canonical item object (the fields you supply; `id` and `status` are derived):
  ```json
  {
    "id": "<company-slug>",
    "company": "<company name>",
    "segment": "enterprise|startup",
    "market": "<market>",
    "tier": "A|B",
    "score": <number>,
    "why_now": "<one-line signal>",
    "qualification_path": "<optional — set only when a gate was relaxed, e.g. 'intent-only-relaxed'; omit under a normal full-gate qualification>",
    "contact_name": "<primary contact>",
    "contact_title": "<title>",
    "status": "new",
    "priority": "<high|medium|low>",
    "heat": 0,
    "intent_feeds": ["vibe-topic|rr-intent|rr-news|rr-jobs|apollo-intent"],
    "new_in_role": false,
    "signal_source_url": "https://<the page that carries the fact>",
    "signal_observed": "YYYY-MM-DD",
    "signal_evidence": "<verbatim span of that source>",
    "signal_subject": "<the entity the fact is about>",
    "signal_agent_kind": "ai|human|none|unclear",
    "signal_fit": 2,
    "signal_virality": 1,
    "category_relation": "prospect|competitor|regulator|partner|adjacent|unclear",
    "signal_column": "<the matrix's signal column label for this account's own segment, verbatim>",
    "hook_cell": "<deterministic segment|signal coordinate derived via gtm_core.hook_cell.derive_hook_cell, e.g. enterprise|security>",
    "verdict": "send|re-angle|drop",
    "verdict_reason": "<required unless verdict is send>",
    "lane": "personalised|repair|generic|hold|excluded",
    "lane_reason": "<why this lane — required for anything but `personalised`>"
  }
  ```
  `id` = company name lowercased, non-ASCII stripped, spaces to hyphens (e.g. `acme-corp`). Tier-A accounts get `priority: high` by default. `heat` is 0–3 per the heat axis; `intent_feeds` lists which feed(s) fired (empty array if none); `new_in_role` is true when a 🆕 champion/economic buyer was found. If the merge is ever wrong, recover with `python -m gtm_core.prospects_state restore --profile <active> [--product <slug>]` (newest snapshot) — snapshots live in `content/<active>/prospects/.snapshots/`.

  **`lane` must reach `ready-to-load.csv`, or the routing decision is invisible where it is used.**
  `gtm_core.lanes route` writes its assignment to `evals/lanes-state.jsonl`, and the enrollment gate
  reads a `lane` **column on the CSV** (`--lane` refuses a list whose own column disagrees). A lane
  that lives only in the jsonl is a decision nobody downstream can see: on 2026-09-04 the pool had
  592 rows routed — 363 of them `generic` — while `ready-to-load.csv` carried no `lane` column at
  all. So after consolidate, route and re-stamp — **with no `--records` on a prospect run**: the
  judge runs later, in `email-quality`, so rows route as unjudged and the status block has real
  numbers from the first run. Add `--unattended` when nobody can answer Step 8's question:
  ```bash
  python -m gtm_core.lanes route --profile <active> [--product <slug>] \
    --csv content/<active>/prospects/sequences/ready-to-load.csv [--unattended]
  ```
  Pass `--records` only with the explicit file(s) the current `email-quality` pass wrote — **never
  a glob**, which aborts in zsh when nothing matches and mixes in stale judge records when something
  does.  Routing a subset CSV carries every other row's record forward (it prints `carried forward N
  record(s)`); `--replace-all` is the explicit wholesale rewrite.
  
  **Automated hold resolution & upfront defaults:**
  To maintain pipeline momentum without stalling in manual review:
  - **Competitor Auto-Exclusion:** Accounts classified as `competitor` or `adjacent` are excluded by default directly into the opt-out ledger, `content/<active>/prospects/sequences/.pool/suppression.csv` (`gtm_core.prospect_paths.suppression_ledger()`, written only through `gtm_core.suppression.record()`; `reason = "competitor"`). No manual hold approval is required.
  - **Multi-Contact Seat Disambiguation (`duplicate-contact`):** For accounts with multiple contacts, check their resolved seats against `role-vocabulary.toml`. If contacts resolve to distinct seats (e.g., CISO in `security` and VP in `architect`, `cto`, or `ai-platform`), route both so each receives tailored messaging. If contacts share a seat, prioritize the wedge champion or primary evaluator and suppress the duplicate.
  - **Enterprise Cross-Org Hooks (`missing-hook-cell`):** When accounts exhibit a valid signal/premise (e.g., `cross-org-agents`), ensure the appropriate angles are registered in `angles.toml` and regenerate `hook-matrix.md` so accounts route cleanly to their coordinate.
  - **Automated Champion Discovery (`champion-missing`):** When an enterprise account lacks a champion in wedge seats, run credit-free RocketReach search (`rocketreach_person_search`) or Vibe search for VP/Director/Head titles in InfoSec, Architecture, or AI Platform before routing. If found, enrich and add the champion to the pool. When an account has an economic buyer with upfront operator approval, advance the contact to the `generic` lane (`decision: generic`) rather than holding the account.

  Then report where the list stands with the status block (Step 13). Never hand-write a `lane` value into a pooled CSV — those files
  are rebuilt, so the edit is discarded on the next consolidate, exactly as with a corrected `why_now`
  (Step 10's `signal_backfill --promote` note). The account is the durable home; the router is the
  only thing that stamps the row.

  **Bulk mode's items carry a richer, optional superset** — because `prospects_import finalize` derives the HubSpot CSV from the *same* item objects (see `references/hubspot-csv-map.md` for what each maps to): `contact_email` (blank/omit if unverified — never guess), `contact_phone`, `contact_linkedin_url`, `domain`, `city`, `employees_range` (e.g. `"5001-10000"`, midpointed automatically) or a precomputed `employees_number`, `persona_tier` (e.g. `Champion`), `case_study`, `gtm_source` (`Cold` / `Warm-Event: <name>`, defaults to `Cold`), `top_intent_score` (raw 0–100, behind the bucketed `heat`), `intent_topics` (`[{"topic": "agentic ai", "score": 86}, ...]` — `candidates-<run-id>.json` already carries this from ingest; which signal(s) actually fired, not just the heat bucket), `industry`, `revenue_range`. Standard mode's `latest.json` items don't need these — extra keys merge through harmlessly (the writer treats items as plain dicts) — but bulk mode should populate what it has, since `candidates-<run-id>.json` already carries `domain`/`city`/`employees_range`/`industry`/`revenue_range`/`top_intent_score`/`intent_topics` from ingest.
- **`content/<active>/prospects/runs/<run-id>.json`** — per-run manifest:
  ```json
  {"run_id":"<run-id>","profile":"<active>","kind":"prospects","started_at":"<ISO>","completed_at":"<ISO>","discovery_path":"vibe|apollo|web","total_accounts":<N>,"tier_a_count":<N>}
  ```
- Record in the ledger:
  ```bash
  python -m gtm_core.ledger_cli append-history --profile <active> \
    --json '{"event":"prospect_run","skill":"prospect","run_id":"<run-id>","total":<N>,"tier_a":<N>,"path":"<vibe|web>","snapshot":"content/<active>/prospects/latest.json"}'
  python -m gtm_core.ledger_cli write-run-manifest --profile <active> \
    --json '{"run_id":"<run-id>","trigger":"scheduled","stages":[{"name":"prospect_run","status":"ok","outputs":["content/<active>/prospects/prospects-YYYYMMDD.md","content/<active>/prospects/latest.json"]}]}'
  ```
  For each metered source used, append a cost row:
  ```bash
  python -m gtm_core.ledger_cli append-cost --profile <active> \
    --json '{"tool":"vibe-prospecting","skill":"prospect","cost_usd":<usd>,"run_id":"<run-id>"}'
  # RocketReach: lookups are unlimited; log the run's person EXPORTS (the metered unit) and their $ share of the plan
  python -m gtm_core.ledger_cli append-cost --profile <active> \
    --json '{"tool":"rocketreach","skill":"prospect","cost_usd":<usd>,"units":{"exports":<n>},"run_id":"<run-id>"}'
  ```
  **Apollo — log a cost row here ONLY if you called the hosted OAuth connector this run.** The
  in-repo worker (`agent/mcp/apollo`) self-meters — it writes its own `costs.jsonl` row per
  metered call, same as RocketReach — so logging it again here would double-count. Check which
  surface answered (its tool-call result, or the run header's connectivity note) before deciding:
  ```bash
  # ONLY for the hosted "Apollo" OAuth connector path — the in-repo worker already logged this.
  python -m gtm_core.ledger_cli append-cost --profile <active> \
    --json '{"tool":"apollo","skill":"prospect","cost_usd":0,"units":{"credits":<n>},"run_id":"<run-id>"}'
  ```

**Step 11 — Dossier + outreach-draft sweep.** After Step 10's consolidate, check whether any
account is missing a dossier — this is the only variable-cost step here (each candidate is a real
agent turn), so it always asks before it runs, never on autopilot. This step used to check **only**
Tier-A; on 2026-08-12 a 496-contact bulk sequence staged and reached 439 accounts (mostly Tier-B/bulk
sourced) with **zero** research behind their Why Now clause — Tier-A coverage alone does not protect a
bulk load, so this now checks every tier by default:
```bash
python -m gtm_core.prospects_consolidate accounts-needing-dossier --profile <active> --eligible-only --limit 50
```
Pass `--tier A` to restrict to the old Tier-A-only scope (rarely needed — the wider check is cheap to
run and idempotent, see below). This returns accounts (across the **whole cumulative** `master-list.csv`,
not just this run's new accounts) whose own folder — the one `python -m gtm_core.account_folder`
resolves — holds no dossier of any kind. An account whose folder is ambiguous (exit 3) is listed too:
decide which folder is the account's before generating, and never create a new folder to get past it.
The `canonical_slug` field is `slug(company)`, not the account's folder — write through `account_folder`.

- If the candidate list is empty, say so in one line and move on — nothing to do.
- Otherwise, **ask the operator once via `ask_question`**, naming the count and a few example companies, before
  generating anything. This batch operation is a **global, binary pipeline state** (Yes/No to generating dossiers for the batch; same pattern as the email-sequence skill's hold-queue auto-drain approval —
  a batch operation with real per-account cost gets exactly one confirmation via `ask_question`, not per-account nagging
  and not silent execution):

  Use `ask_question`:
  - **question**: "N accounts have no research file yet. Research them now?"
  - **options**:
    - "(Recommended) Yes, research them now"
    - "No, skip dossier generation for this run"

  At bulk scale, name the cost tradeoff too: a **Tier-A** candidate gets the
  full prospecting-brief pass below; every other candidate defaults to the cheaper **research-pack**
  variant (`account-dossier` skill §"Research pack variant") unless the operator asks for more depth —
  say so explicitly so the operator isn't surprised by the lighter output on a Tier-B account.

  **Unattended: do not ask and do not generate** — this step never runs on autopilot. State in the
  run header that N accounts have no research file yet, and move on to Step 12.

- **On confirmation, for each candidate:**
  1. Invoke `account-dossier` — **prospecting-brief mode** for a Tier-A candidate (its lightest *docx*
     variant: no deep web research, built from the candidate's `why_now`/`cohort`/`top_intent_score`
     plus one light company-overview lookup; output
     `content/<active>/accounts/<canonical-slug>/prospecting-brief-<canonical-slug>-<YYYY-MM-DD>.docx`),
     **research-pack mode** for everything else (a markdown-only pass at the same research depth, no
     docx/pdf/images — the mode this sweep needs to stay affordable across hundreds of accounts;
     output `content/<active>/accounts/<canonical-slug>/dossier-<canonical-slug>-<YYYY-MM-DD>.md`).
     Both write to the folder `python -m gtm_core.account_folder "<company>" --profile <active>
     --domain <company_domain>` returns, **not** the sweep's `canonical_slug`: an account with no
     dossier can still have a folder holding its outreach packs, and a dossier written to
     `canonical_slug` beside it is the split this resolver exists to stop.
  2. Invoke `draft-outreach` for that account's resolved contact, saved with the same naming
     convention Step 10 already uses (`prospects-YYYYMMDD-outreach-[company-slug].md`, same resolved
     folder) — this is what makes the draft automatically show up in the outreach-log rollup below with
     zero new plumbing. Ensure drafts follow the **4-type subject line rotation taxonomy** (Signal Trigger,
     Friction Observation, Inquiry/Casual, Internal/Project; 1–4 lowercase words), route Touch 2 strictly
     by `signal_fit` via `touch2_archetype_for_fit` (Fit 3 = Gift, Fit 2 = Friction Point, Fit 1 = Sanity Check,
     Fit 0 = None), and adhere to conversational craft metrics (reading grade 6–8, ≥2 `you`/`your`, zero "I"
     before line two, bodies ending cleanly with no manual sign-offs when sequencer signatures are active).
- **Re-run the outreach log** after the loop so the rollup reflects every draft just generated:
  ```bash
  python -m gtm_core.outreach_log build --profile <active>
  ```
- Idempotency is free: an account drops out of the `accounts-needing-dossier` list the moment it has a
  dossier of any variant (prospecting-brief, research-pack, or a full dossier), so re-running this step
  later (e.g. next scheduled run) only ever processes genuinely new accounts — no separate tracking
  needed.
- This step closes the **research** gap. It does not, on its own, prove a batch is safe to load into a
  sequence — a wrong email domain, a stale research-note artifact in `company`, or an unflagged
  competitor can all still be sitting in `ready-to-load.csv` even when every account has a dossier. The
  `email-sequence` skill's account-integrity gate is what actually blocks on those before copy is
  composed; running this step first just means fewer of its findings are `no-dossier`.

