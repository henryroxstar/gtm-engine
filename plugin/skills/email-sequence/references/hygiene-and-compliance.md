# Email Sequence — Account Integrity, Enrollment Hygiene & Compliance Preflight

## Account-integrity gate (is the ACCOUNT behind each row safe to write to)

The merge-render gate above judges whether the copy *renders*. It says nothing about whether the
account it renders for is the right one, correctly researched, or safe to pitch cold. On 2026-08-12 a
496-contact bulk sequence staged and reached live with 439 accounts carrying zero research behind
their Why Now clause, at least one row addressed to a person who worked at a different company
entirely (the resolved contact's own email domain gave it away), and roughly two dozen accounts that
already ship a directly competing or adjacent product — none of it caught by any existing gate.

**Run this before staging copy:**

```bash
uv run python -m gtm_core.account_integrity \
  --csv content/<active>/prospects/sequences/ready-to-load-personalised-<date>.csv \
  --profile <active> --lane personalised
```

**`--lane` is not optional — name exactly one enrollable lane, on every invocation.** The command
refuses to run without it (2026-09-23). It is required rather than defaulted because it selects
which rule set applies, not how strict the run is: omitting it never produced a stricter read, it
produced a read whose rules did not match its list. On 2026-09-23 a generic list gated with no
`--lane` was read under personalised rules, refused rows that were fine, and the report then
defended the wrong number. A default would have been the same mistake with the code making the
choice instead of the operator. `gtm_core.prospects
lanes route` writes two lists a human may load, both dated and visible in `sequences/`:
`ready-to-load-personalised-<date>.csv` and `ready-to-load-generic-<date>.csv` (`repair`, `hold`
and `excluded` are pool artifacts under `sequences/.pool/lanes/` — never load them). Naming
`--lane` widens `--require-verdict` to that lane's admissible set (`generic`: send / re-angle /
empty verdict, with no-dossier / verdict-missing / relation-unresolved reported as one advisory
line each) and the gate now **refuses** — exit 2, before anything is read for content — a CSV
whose own `lane` column disagrees with the flag, carries a `hold`/`excluded` row, or names more
than one enrollable lane with no `--lane` to say which is meant. Omitting `--lane` on a list that
carries multiple enrollable lanes is a refusal, not a skip: always name `--lane` to be unambiguous:

```bash
uv run python -m gtm_core.account_integrity \
  --csv content/<active>/prospects/sequences/ready-to-load-personalised-<date>.csv \
  --profile <active> --require-verdict send --lane personalised

uv run python -m gtm_core.account_integrity \
  --csv content/<active>/prospects/sequences/ready-to-load-generic-<date>.csv \
  --profile <active> --require-verdict send --lane generic
```

Suppressed rows are skipped by **default** now — the ledger is consulted, not just the cache column
a rebuild may have dropped. `--include-suppressed` opts back in; `--skip-suppressed` still parses
and is a no-op. The same default holds for `list-fit` and the merge-render linter, which used to
disagree with each other about this.

Exit 1 on any ERROR — **or on a WARN tier that has stopped being readable.**

### Hard CxO Signal Quality Gate & `--write-kept` Staging

When `--require-verdict send` runs, the gate enforces **Signal Quality Scoring** across all senior CxO recipients (CEOs, CTOs, CISOs, etc.):
- **Admissibility Floor:** CxOs must carry **Tier 1 (elite)** or **Tier 2 (strong)** signals derived from 3D scoring (`signal_fit >= 2` + recent date, or `signal_fit == 3` with warm recency). Non-CxOs require Tier 1–3 (Tier 4 is prohibited engine-wide).
- **Row-Level Triage:** Low-tier CxOs (Tier 3/4) and unverified CxOs (missing `signal_fit`) are triaged to refused lines with `cxo-signal-quality-low` or `cxo-signal-quality-unverified`.
- **Surviving Leads Staged:** Surviving clean leads are written to `--write-kept <dir>/kept.csv` (confined beside input CSV), stamped with point-in-time `signal_quality_tier` and `signal_recency_score`.
- **Enroll `kept.csv`, Never the Raw List:** Downstream sequencer enrollment must stage `kept.csv`, never the raw un-triaged input CSV.
- **Refusal & Strict Mode:** If an all-CxO list yields 0 kept leads, or if `--strict` is passed and any CxOs are triaged, `account_integrity` refuses with **exit code 2**.
- **Optional Refusal File:** `--write-refused <dir>/refused.csv` writes triaged rows beside the list with refusal reasons.

### The warning budget (why this gate blocks on volume)

The old instruction here was "WARN findings need one explicit operator acknowledgment." Measured on
2026-08-19 across the four staged run-500 lists, this gate emitted **388 warnings**, of which **11
(2.8%) were competitor flags** — naming four direct competitors outright — alongside **two hard
ERRORs on lists that were loaded into the sequencer anyway**. The gate had already found, by name,
most of what three subsequent rounds of manual email review "discovered". Nothing was wrong with the
checks. Acknowledging 388 findings is not an action a human performs, so the block was accepted
wholesale, which has the same effect as never running it.

So the WARN tier is now **budgeted** (`gtm_core.finding_budget`, default 15):

- Under budget → every finding is enumerated, as before, and one acknowledgment is a real decision.
- Over budget → enumeration is **suppressed**, each class reports as a **rate with three exemplars**,
  and the gate **blocks**. An over-budget gate is not reporting many small problems; it is reporting
  that its own signal-to-noise has collapsed.
- A class firing on **more than half** the population is marked `SATURATED` — it is a property of the
  list, not a finding about its members. `leadership-freshness` at 93% is one fact restated
  eighty-two times, and it was hiding the 1% class that mattered.

Two operator moves, both per class and both auditable:

```bash
# accept ONE class for this run (repeatable). Never a blanket pass.
uv run python -m gtm_core.account_integrity --csv <list> --profile <active> --lane <lane> \
  --ack domain-mismatch --ack leadership-freshness
```

or fix the class. **Acknowledging a class buys no headroom for the others** — the budget counts only
unacknowledged findings, so accepting the one you understand cannot silently clear the four you have
not read. If you find yourself acking the same class every run, that class has not earned its place:
either it should be an ERROR, or it should be deleted. A rule nobody acts on is worse than no rule,
because it costs attention that the acting rules need.

**Do not raise `--budget` to make the gate quiet.** The number is a claim about how much a human
reads, not a tuning knob for how much a run emits.

### What it checks

- **`no-dossier`** (ERROR) — the account has no research on file behind its Why Now clause. If this
  fires here, the `prospect` skill's dossier sweep (its Step 11) was skipped or is behind — go run it
  (`accounts-needing-dossier`, not the old Tier-A-only form) rather than loading anyway.
- **`domain-academic`** (ERROR) — the contact's email is on an academic-institution domain
  (`.edu`/`.ac.xx`) instead of the company's own — the university-mail-domain shape
  found 2026-08-12. There is no legitimate reading of this on a corporate contact; find the right
  person before this row loads.
- **`stale-artifact-string`** (ERROR) — the `company` field carries a research-note artifact
  ("Acme Corp Parent", "Acme Corp (dup)") that was meant to disambiguate two entities during research
  and leaked into the live merge field instead of being resolved to the real name.
- **`domain-mismatch`** (WARN) — the contact's email domain diverges from the company's own on file,
  but isn't the academic shape above. Frequently benign (a parent/subsidiary or brand-vs-legal-name
  split — a retail brand mailing from its holding company's domain, a subsidiary from its
  parent's) — review each one,
  but don't treat the whole batch as broken over it.
- **`competitor-direct`** (ERROR) — the account is on the profile's `knowledge/competitors.toml` at
  tier `direct`. Graded by the tier the profile already recorded, not by a second judgement here.
  There is no framing that rescues a cold pitch to a company selling the thing you are selling, so
  this is not a decision the gate defers. Two direct competitors reached a live sequencer on
  2026-08-19 while this was a flat WARN buried in a 388-finding block.
- **`competitor-flag`** (WARN) — the same list at any other tier (`adjacent`, `nhi-native`,
  `si-channel`, `standards-body`, `status-quo`, `unknown`; the closed list is `COMPETITOR_TIERS` in
  `gtm_core/competitor_index.py`). These genuinely can be reframed — decide the framing
  (partner/ecosystem angle vs. skip) before this account's copy is drafted, not after it is already
  staged.
- **`leadership-freshness`** (WARN) — the account's only dossier is the prospecting-brief or
  research-pack variant, both of which skip the fresh leadership re-check by design (cost
  containment at bulk scale). Not a leadership-change detector — a flag that the check was never
  attempted, so a departure, a death, or a reorg would not have been caught. Read every WARN in this
  bucket before enrolling if the batch includes any account where that matters (regulated-industry
  accounts, anything time-sensitive). Reported as **one aggregate finding**, not one per account —
  the dossier variant is chosen once for the whole run, so per-account it saturates the WARN tier at
  80–95% and buries everything else.
- **the research record** (`gtm_core.signal_record`) — the row's provenance and verdict, written by
  the `prospect` skill's Steps 7-8 (record the signal, then gate and score). These are the checks that turn what used to be careful
  reading into type errors:
  - `signal-source-missing` / `-malformed` / `-is-search` (ERROR) — no https source, or a
    search-results page, which is where you went looking and not what carries the fact.
  - `signal-observed-missing` / `-future` / `signal-stale` (ERROR) — freshness moved off the clause
    (which is forbidden from containing a date) and onto a real ISO column, so it is finally checkable.
  - `signal-evidence-missing` / `-unsupported` (ERROR) — the clause asserts words its own quoted
    source span does not contain. This is the metric-drift class: a number that stayed constant
    across three documents while what it measured quietly changed.
  - `signal-number-unsourced` (ERROR) — a number in the clause that is absent from the source. No
    threshold: a number the source does not contain is fabricated, however plausible its sentence.
  - `signal-subject-mismatch` (ERROR) — the fact is about the investor, the parent, or a same-named
    stranger, and the email is going to the account.
  - `signal-subject-short-form` (WARN, needs an ack) — the subject is the company's shorter form
    ("Quillon" for "Quillon Financial"); confirm it is the same company, not a namesake.
  - `agent-kind-human` / `-contradiction` / `-unresolved` (ERROR) — the account's "agents" are people
    (insurance agents, recruiters), or research never said which.
  - `relation-competitor` (ERROR), `relation-regulator` (ERROR), `relation-partner` / `-adjacent`
    (WARN), `relation-unresolved` (ERROR) — what the account is to us, decided during research
    rather than at send time. `regulator` was added 2026-08-21 after a supervisory body was
    researched, recorded `prospect` (the only value that fit), given `verdict: send`, and staged on
    a clause describing the framework *it* published. Nothing objected, because a fail-closed field
    cannot fail closed on a value its vocabulary cannot express.
  - `verdict-missing` / `-unknown` / `-reason-missing` (ERROR) — every row carries `send`,
    `re-angle`, or `drop`, with a reason for the latter two.
- **A list that predates the record columns** produces **one file-level ERROR**, not one per row, and
  every other check still runs and still prints. The fix is re-running the `prospect` skill's research
  step. It is not repairable by editing the CSV: the fields record what research found, and inventing
  them is exactly the defect they exist to catch.

**A missing `knowledge/competitors.toml` or an account with no `company_domain` on file isn't a
failure** — those checks simply have nothing to compare against and are reported as an unverifiable
count, not a finding. The profile owns both inputs; this gate never fabricates them.


## Enrollment hygiene gate (check EVERY batch before enrolling)

Two failure modes silently break a "clean" send: bad mailboxes and duplicate contact. Check both
before any enroll/import call — never after, and never rely on being asked.

- **Exclusions live in the ledger, never in a build output.** `ready-to-load.csv` and
  `.pool/master-list.csv` are **regenerated** by `prospects_consolidate`. A `suppression` column
  written onto them is a cache that the next rebuild silently discards — on 2026-08-11 that
  returned 55 excluded people (24 already contacted, 3 opt-outs, 31 wrong-role) to the sendable
  pool within the hour, with no error anywhere. The source of truth is
  `sequences/.pool/suppression.csv`. Name the company, never the file: `--profile` resolves the
  ledger itself (and, on a hosted workspace, reads the workspace ledger with it):
  ```bash
  python -m gtm_core.suppression apply  --profile <active> --target <the pool CSVs>
  python -m gtm_core.suppression verify --profile <active> --target <the pool CSVs>
  ```
  Run `verify` **after every consolidate and before every enrolment**. Exit 1 means someone is
  about to be emailed twice.
- **Only a real opt-out goes on the provider DNC list.** DNC is global, permanent, and the MCP
  surface exposes **no removal tool**, so putting a merely already-contacted person on it forfeits
  them for every future sequence. Already-contacted and wrong-role are *local* exclusions
  (`contacted-*`, `role-mismatch`) and stay in the ledger only.
- **Prove the `dnc-optout` rows are really on the provider — don't assume it.** A `dnc-optout` row
  is a claim about a *third-party system*: that this person cannot be mailed by any sequence,
  including ones outside this repo. Every other reason here is a claim about our own files, which
  `verify` settles by reading them; this one cannot be settled locally at all. Until 2026-09-21 it
  never was — three real opt-outs sat on a live tenant's provider DNC list for six weeks with no
  ledger row, so the wave gate could name none of them. Read the provider list back and pipe it in:
  ```bash
  # the connector returns the list; this command performs no network I/O of its own (§R6)
  saleshandy list_dnc_lists -> get_dnc_items_by_id  # via MCP, then pipe the JSON:
  python -m gtm_core.suppression reconcile-dnc --ledger <pool>/suppression.csv < dnc.json
  ```
  Exit 1 names a person this repo believes is globally suppressed and who is not. Always pipe a
  **fresh** provider read. The cache at `prospects/.cache/dnc-emails.json` is not a valid input
  even though its shape parses: it is merged, never replaced, so it keeps every entry the provider
  has ever returned, can still hold a person the provider has since dropped, and would let this
  check pass when it should fail. An **empty**
  payload is refused rather than reported clean — an unparsed response and an empty DNC list are
  indistinguishable, and reading one as the other is how a broken pipe becomes a PASS.

- **Refresh the consolidated pool before pulling the lead list.** Prospect runs pile up
  un-consolidated between sessions (a run gets interrupted, or the operator only runs part of the
  flow) — so before sourcing a bulk batch, dump the live DNC list to the cache the sweep reads and
  re-run it:
  ```bash
  python -m gtm_core.prospects_consolidate consolidate --profile <active>
  ```
  The sweep also applies the profile's `target_markets` as a **jurisdiction gate** — out-of-market
  rows are dropped from both the ready list and the hold queue (they stay in the master list, so a
  market change re-admits them), and the run reports `out_of_market_excluded` / `unknown_country`.
  Pass `--strict-market` to drop unknown-country rows too. The *Compliance preflight* below still
  re-checks the actual list you load, in case it was hand-built or predates a market change.
  Load from the refreshed `sequences/ready-to-load.csv` — the **one** human-facing list; the sweep
  keeps deliverability-confidence `high` only (RocketReach A/A- or `verified`/
  `account-folder-verified`), person-unique (same human under two email formats is collapsed), and
  DNC/already-sent-clean including cross-address (someone sent as `sam@vertex.example` is excluded even
  if re-resolved as `sortega@vertex.example`). Everything else — the full `master-list.csv`, the
  `needs-verification.csv` hold queue — lives hidden under `sequences/.pool/`; you never hand-load
  from it.
- **Auto-drain the hold queue (don't make the operator manage lists).** When `ready-to-load.csv` is
  smaller than the batch the operator wants, do NOT tell them to go verify a file. Instead ask **once**
  for approval to verify the next N (name the count and that verification runs inside the sequencer,
  pushing that batch's PII to the provider — a gated step), then on yes do it in one shot:
  ```bash
  python -m gtm_core.prospects_consolidate verify-batch --profile <active> --limit 50 > content/<active>/prospects/sequences/.preflight/verify-batch.json
  ```
  Import that JSON to the provider as **prospects (not into the sequence)** with `verifyProspects=true`.
  The provider's verifier grades them; the `Valid` ones are then enrollable **directly in the
  provider** — they're now in its prospect list, graded — so that batch becomes provider-native and
  never needs to round-trip through a local CSV. (Grades live in the provider, not the local file; a
  later RocketReach pass is the only thing that writes deliverability back into `ready-to-load.csv`
  for net-new local loading.) The operator approves the spend once and never hand-manages a list.
- **Verify email deliverability.** Filter the provider's CRM/import view by Email Verification
  Status; exclude anything `Bad` or `Risky` from enrollment. This is the provider's own
  deliverability signal — independent of whether the person has been contacted before. Don't
  conflate the two reasons when logging (see below).
- **Cross-check the Do Not Contact list and any manual-outreach packs.** Before enrolling, diff the
  lead list against the provider's DNC list and against `content/<active>/prospects/sequences/*` for
  any manual 1:1 pack covering the same accounts — someone may already have been emailed by hand
  outside the provider. Add any hit found only in a manual pack (not yet in the DNC list) to DNC
  first, then exclude it from enrollment.
- **Jurisdiction is proven, not declared.** The `country` column is enrichment-supplied, and it has
  been wrong twice in the direction that widens the send — once for a single lead (a Madrid company
  labelled `United States`, which passed `--strict-market` 8/8 on false data), then for 34 rows at
  once (`United States`/`Singapore` declared over Bengaluru, Mumbai, Dubai, Sydney, Toronto,
  Shanghai and Ghent addresses). Never treat a market PASS as evidence on its own: a gate that reads
  only the field it is policing proves nothing. `check_markets` now cross-examines `city` against
  `country` and FAILs the conflict, so **run the compliance preflight and read its market section**,
  rather than trusting the column. A city that resolves to a different jurisdiction is a blocking
  data defect even when the implied country is *also* in-market — the row is sendable but the record
  is wrong, and the next sweep re-inherits it.
- **Run all three gates; none subsumes another.** `outreach_linter render` lints the *copy* and the
  merge fields; `gtm_core.account_integrity` lints the *account* behind each row (dossier coverage,
  domain integrity, competitor conflicts); `gtm_core.email_compliance preflight --strict-market` lints
  *jurisdiction*, postal address and opt-out. A green linter says nothing about whether the account is
  safe to write to, a clean account-integrity pass says nothing about whether a lead may lawfully be
  emailed, and a green preflight says nothing about whether the email renders. All three, every time,
  before enrolling.
- **Log the tally, not just the headcount.** The `sequence_staged` ledger event (below) must itemize
  every excluded lead with its `reason` (`email_verification_bad`, `email_verification_risky`,
  `dnc_suppressed`, or `out_of_market`) — not just a final count — so a later read of the ledger
  reconciles `leads_total = leads_enrolled + leads_excluded` without re-deriving it from the provider.
  An exclusion must land somewhere **persistent** — the provider's DNC list *and* an `email_status`
  annotation on the pooled row — not only in the ledger. A ledger-only exclusion silently resurfaces
  the next time the pool is rebuilt, which is exactly how a known-bad address re-entered a sequence
  three weeks after it was first caught.

### Provider-write preflight (check-then-act — run before EVERY write)

A provider write is any `import_*`, `upsert`, `update_step_variant`, or field mutation. All four
rules below exist because each was violated on 2026-08-11 and cost a recovery. Read them *before*
the call, not after the error — that inversion is itself the failure mode.

1. **Read the governing spec section end-to-end first.** The sequence spec on disk is not just
   reference; it *pre-decides* field choices, substitutions, and operator steps, with reasons.
   Skimming the top and acting is how a written "do NOT do X" gets violated by the agent that
   wrote it. If the spec names a footgun for the tool you are about to use, that is a blocking
   read, not an optional one.
2. **Never write a field you have not proven unwritten.** Provider field *contents* cannot be read
   back over MCP, so an `upsert` into an occupied field destroys data nobody can inspect first.
   Proof means a header sweep of every enrollment/import CSV in
   `content/<active>/prospects/sequences/` (the only fields this repo has ever written), or an
   explicit spec statement. No proof → treat the field as occupied.
3. **Omit keys; never send blanks.** Under `upsert` a blank incoming value *clears* the stored
   field. Omitting the key leaves it untouched. Send `""` only when clearing is the intent.
4. **A 400 on an unknown field/label is fail-closed design, not an obstacle.** `conflictAction:
   "upsert"` creates field *values*, never field *definitions*, and there is no create-field tool
   on the MCP surface. Surface the operator UI step and stop. Substituting a different field to
   route around the deny is the §R3 violation — and it silently breaks the merge-render gate,
   which lints the *spec's* tags against the CSV and cannot see live copy.
5. **After any live-copy edit, re-establish spec == live.** Mirror the edit into the spec, re-fetch
   `list_sequence_steps` to confirm, and re-run `outreach_linter render`. A linter PASS taken while
   spec and live disagree is not evidence of anything. This applies to the **initial** staging too,
   not only to later edits — see the read-back gate in *Stage in the provider*. Every gate in this
   skill reads the spec; none of them can see what the provider actually holds, so an unverified
   staging has had **zero** checks applied to the thing that will really send.

## Compliance preflight (operator confirms — BEFORE any lead is enrolled)

Every send carries truthful identity, a working opt-out, and a valid physical postal address. These
are this repo's operating defaults, not a statement of any market's legal minimum — the operator
owns that question (`docs/playbooks/email-compliance.md`). Two of the three live in **provider config**, not
in the copy, so they never appear in the spec and they silently default to off or empty. Check all
three against the live provider, then **show the operator what you found and get an explicit
confirm**. This runs before `add_leads_to_sequence`, every time, on every sequence — never inferred
from a previous run or an earlier session.

**Run the checker; do not eyeball it.** Fetch the two live payloads, write them verbatim under
`content/<active>/prospects/sequences/.preflight/` (no reshaping — the checker reads the raw provider shape), and let code judge them:

```bash
# 1. list_email_accounts (the mailboxes you are attaching) → accounts.json
# 2. get_sequence_settings (the sequence you are loading into) → settings.json
uv run python -m gtm_core.email_compliance preflight --profile "<active>" \
  --accounts-json "content/<active>/prospects/sequences/.preflight/accounts.json" \
  --settings-json "content/<active>/prospects/sequences/.preflight/settings.json" \
  --leads-csv "content/<active>/prospects/sequences/ready-to-load.csv" \
  --strict-market \
  --suppression-ledger "content/<active>/prospects/sequences/.pool/suppression.csv" \
  --provider saleshandy --sequence-id "<sequence-id>"
```

**`--provider` adds the fourth check: the sequencer's own capability contract (SC2/SC4).** The
three checks above judge what THIS SEQUENCE carries. That one judges what the PROVIDER does and
what somebody switched on in its UI — the two facts that were believed rather than read, and that
let three real opt-outs sit unmirrored for six weeks. It resolves each capability through the
committed registry (`gtm_core/sequencers.toml`: cited, dated, and refusing to load a row without a
source URL and a `verified_on`), then asserts the live setting. It shares the SAME exit status; it
is not a second gate.

Four words appear in that table and **only `BLOCKS` blocks**: `verified by a live read`,
`ATTESTED — an operator confirmed it, nothing was read`, `advisory — does not block`, and `BLOCKS`.
An `ATTESTED` is never a `PASS`, because a human's say-so is not the same evidence as a read.

- **`--attest <capability>`** is accepted only where the registry records that the setting cannot
  be read back, and only for that run — it is never carried into the next one. Today that means
  `--attest ooo_auto_pause` after you have confirmed Out of Office in the Saleshandy UI.
- **`--sequence-id`** writes a `capability_asserted` row so "was this sequence checked, and when?"
  is answerable from `ledger_cli` with no provider call. Written for a FAIL too.
- **Expect `stop_on_reply` to BLOCK** until a live unfiltered `get_sequence_settings` read finds
  its numbered code and dates the registry row. That is the intended state, not a bug: the setting
  decides whether follow-ups keep going after someone replies, and nobody has read it back yet.

See the provider adapter's "Capability contract" section for what each capability costs if it is
wrong, and `python -m gtm_core.sequencers <provider>` to inspect the registry directly.

**Exit code 1 means DO NOT LOAD** — fix the cause, re-run, and only then continue. Add `--markdown`
to emit the table that goes in the sequence spec, and `--strict-market` to treat a lead with no
country as a failure rather than a warning. The checker judges *mechanics*; the numbered items below
are what it is judging and what you do when one fails.

**Always pass `--suppression-ledger`, and drop a row by writing it to the ledger — never by hand-
editing the CSV.** The market check counts *every* row otherwise, so a list whose out-of-market
leads are already excluded still fails, and a gate that can never go green is a gate people stop
running. It reads the **ledger**, deliberately not the CSV's own `suppression` column: that column
lives on a build output `prospects_consolidate` regenerates, so trusting it would let a rebuilt file
inherit a pass it no longer earns. The ledger is also the only half of an exclusion that survives a
rebuild — and a ledger entry alone does **not** remove anyone from a sequence they are already
enrolled in (there is no unenroll tool on the MCP surface), so a row excluded *after* enrolment must
also leave the provider: rebuild the sequence from the clean list, or remove it in the UI. On
2026-08-12 this exact gap put 32 out-of-market leads into a live sequence — the ledger did not
exist, the exclusions were written onto `ready-to-load-*.csv` after the import, and nothing
provider-side ever changed.

1. **Physical postal address — per sending mailbox.** From `list_email_accounts` → that account's
   `settings[]` entry with `code: "signature"`. It must be non-empty and carry the company's
   **legal entity name + a physical postal address**. A blank signature means the send goes out with
   **no address at all**. Stop and have
   the operator set it (`my.saleshandy.com` → Settings → Email Accounts → the mailbox → Signature)
   before you continue; do not write it for them. The checker can only see address *shape* — it prints
   every signature so the operator confirms the address is real and current. On Instantly and lemlist the
   signature is sent only where the email carries that vendor's signature tag: staging adds it, so leave it
   in, and read the `why:` line under the postal address row when the check fails.
2. **Opt-out — per sequence.** From `get_sequence_settings`: the **one-click unsubscribe header**
   must be on (Saleshandy setting code `13` = `"1"`) and an unsubscribe **link or text** must be set
   (codes `1` / `2` — **mutually exclusive**, setting one clears the other; for plain-text cold email
   prefer the text and let the header carry the one-click, per `docs/playbooks/email-deliverability.md` §5).
   Code 13 defaults to `"0"` — turn it on with `update_sequence_settings` (config, never a send) and
   say you did.
3. **Market / jurisdiction.** Read `target_markets` from PROFILE. Every lead's country must fall
   inside it. **The rules differ materially between markets and this skill does not know them** —
   `target_markets` is the operator's standing answer to that question, decided with counsel, so
   treat it as the entire boundary and never reason your way past it. Drop out-of-market leads from
   the batch rather than sending under a regime the sequence was not built for, and surface the
   dropped count with the exclusions. A lead with no country on file is unresolved, not in-market:
   exclude it or have it resolved. Never add a market yourself, and never tell the operator a market
   is probably fine — adding one is their decision, not an inference from a prospect list.
4. **Message identifiable as an advertisement.** A commercial message should be recognisable as one
   — an expectation independent of identity, opt-out, and address. For personalised 1:1 cold
   outreach this is normally carried by transparent framing
   (who you are, why you are writing, that you are selling something) rather than a literal "ADV"
   label; what it may **never** be is a message engineered to read as personal correspondence when
   its primary purpose is commercial. Confirm the touch-1 copy passes that bar before enrollment.

**Then confirm, in one message.** Quote the exact address block, the exact opt-out setting, the
markets in scope, and the lead count — and ask the operator to confirm before enrollment. It is their
legal exposure, and provider-side values can change outside this repo between runs.

**Prove it once per sending domain.** Config flags are not proof that the recipient sees anything.
Before the first activation on a new sending domain, the operator sends one live test from that
mailbox to an address they control and confirms the received mail actually carries the signature
block (the address) and a `List-Unsubscribe` header. Record the date of that check in the spec.

