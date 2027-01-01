# Prospect — Signal Hunt, Verification & Gate/Score Details

**Step 6 — "Why now" signal hunt (0 credits).** Run `python -m gtm_core.run_state --profile <active> [--product <slug>] start-stage --stage signal_hunt` before this step and `... complete-stage --stage signal_hunt` after it.

**Before you sweep, check whether the research already exists.** Step 4's "work the backlog before
discovering" applies to signals too, and the sweep is the most expensive free thing this skill does.
An account whose dossier is already on disk usually carries the source, date, and verbatim span the
six fields want — that is a **backfill**, not a research pass:

```bash
python -m gtm_core.prospects_consolidate accounts-needing-dossier --profile <active> --eligible-only --limit 50
```
An account **absent** from that list already has a dossier: open it and promote what it carries onto
the row via `gtm_core.signal_backfill --promote` (Step 10) instead of re-researching it. Measured
2026-08-30 on the live pool, of 724 rows carrying a substantive claimed fact with no provenance on
the row, **321 already had a dossier on disk** — 159 of them with a source URL in it. Re-sweeping
those is paying twice for a fact already bought. Verify the join per row before promoting: a URL in
the dossier is not automatically the source for *this* clause.

**First, check whether a verified signal already exists in the rolling ledger.**
- If the run was initiated via **Signal-first mode**, the candidate row already carries its `BusinessEvent` evidence (source URL, headline, snippet, date, and frameworks) from `gtm_core.signal_events`; format it directly into the Step 7 record fields without re-querying.
- In **Account-first mode**, check the rolling monthly signal ledger (`content/<active>/signals/events-YYYY-MM.jsonl`) for `<company>`. If the account already has recent verified events or a detected hiring cluster (`cluster_expansion` via `gtm_core.signal_events.cli.detect_clusters`), consume that record immediately—zero search queries, zero scraping tokens, and immediate grounding.

Then run the standardized 6-source web sweep per candidate — the intent/trigger feeds pre-flag, the sweep **confirms and dates** (the 🔥 cites the public source, never the feed). Offload query generation and hit normalization to `gtm_core.web_sweep` to eliminate unstructured search thrashing:

Generate deterministic queries across the 6 sources (the search vocabulary comes from the profile's `web-sweep.toml`, resolved product-first; neutral defaults when the profile has none):
```bash
uv run python -m gtm_core.web_sweep queries --company "<company>" --profile <active> \
  [--product <slug>] [--domain <domain>] --segment <enterprise|startup>
```


Execute these queries using your available search tools. **Crucially, you MUST fetch the actual page text** (e.g. using Firecrawl's `scrape` or `search` tools) for any URL you intend to use as evidence. Do not rely solely on web search snippets. The engine's PostToolUse hook captures the page text at the tool boundary. If you skip fetching the page, the hook won't fire, and the downstream `signal_record` check will refuse your evidence with `no-source-capture` or `evidence-not-in-source`.

Save the raw hits to a JSON **file** — an array of objects with `url`, `date` (`YYYY-MM-DD`), `type` (`newsroom|hiring|eng|regulatory|funding|incident`), `evidence`, and optionally `title`, `strength` (`H|M|L`), `subject` — then pass the file's **path** (or `-` for stdin, never inline JSON) to the normalizer, which validates HTTPS URLs, rejects search engines, enforces the freshness window (≤90d enterprise, ≤210d otherwise) and extracts the top 🔥 signal tagged `[type | date | URL | H/M/L]`:
```bash
uv run python -m gtm_core.web_sweep normalize --company "<company>" --hits <hits.json> \
  --profile <active> [--product <slug>] --segment <enterprise|startup>
```

**Always pass `--segment`** — without it the enterprise 90-day window is never applied. Read the whole result, not just the top signal: `rejected` says why each refused hit was refused (evidence that does not mention the account is `subject-mismatch`; `signal_subject` is the entity the evidence is *about*), and `context_hits` holds startup funding older than 210 days — background only, never the why-now, because the load gate refuses a `signal_observed` that old. **Exit 2 means every hit was mis-keyed — fix the keys and re-run; it is not a "nothing found".**

If no fresh signal passes, the CLI outputs `verdict: "re-angle"` with an empty `why_now`, ensuring negative prose never pollutes the field. The top signal must map to an ICP "why now" trigger **and pass both
tests in Step 7 — sendable and sellable — before you stop looking.** A fact that fails either one
is not a why-now you can use, and finding that out at staging means the research spend is already
gone: measured 2026-08-29 on the live pool, **74% of rows carrying a researched fact reduce to a
clause that cannot ship**, and of the ones that can, **40% attest a premise no argument can carry**.
Both are cheap to check here and expensive to discover three gates later. When the account maps to a vertical pack, prefer its **"Why now — urgency drivers"** + **"Regulatory & compliance landscape"** — they name the specific dated instruments (e.g. a named runtime-governance mandate for that industry) that count as a why-now, so you qualify on the real industry trigger rather than a generic guess.

**A candidate that fails a GATE is dropped. A candidate with no dated hit is ROUTED, not dropped.**
The distinction is the whole point and it used to be collapsed:

> **Gates disqualify on properties of the ACCOUNT. Research thinness downgrades the ANGLE, never
> the account.**

A Gate A/B/C failure is a finding about the company — it is a competitor, it is a body shop, its
agents draft text a human sends, it is outside the market. Drop it. But "the sweep found nothing
dated this pass" is a fact about *our research*, not about them, and hard-dropping on it silently
converted an unworked account into a rejected one. That is how `latest.json` came to hold 545
accounts whose `why_now` asserts no signal was found, 541 of them with a blank `verdict`, sitting
in the backlog looking exactly like researched accounts.

So: a candidate that clears the gates but yields no usable signal leaves this step alive, as a
**generic-lane candidate** (Step 8 stamps the lane). It is not enrollable on a personalised body —
there is no clause to carry one — but it is enrollable on a body that makes no account-specific
claim at all. **Keep looking first**: the generic lane is the fallback after research fails, never
a substitute for doing it, and it is emphatically not the destination for a high-fit account you
simply have not worked yet.

### A dropped candidate is a VERDICT, never a sentence in `why_now`

When the sweep comes back empty, that outcome is recorded as **`verdict: re-angle`** (or `drop`)
with a `verdict_reason` — the vocabulary Step 8 already defines. **Never write the negative result
into `why_now`.** It is the field every downstream count reads as "this account has a signal", so a
`why_now` reading *"Bombora topic-intent: agentic ai (79) — feed signal; dated public why-now not
found"* makes an unresearched account indistinguishable from a researched one in every query that
matters — the account backlog, the status dashboard, and the funnel sizing in Step 4.

This is not hypothetical and it is not rare. Measured 2026-08-30 on the live pool: **545 accounts
carried a `why_now` that asserts no signal was found** — feed-only hits, "no dated public article
found this pass", "firmographic + cohort fit only" — and **541 of those 545 had a blank `verdict`**.
452 sat at status `new`, in the backlog, looking exactly like researched accounts. The whole
population then reads as 99% `why_now` coverage, and a reader sizing the remaining work from that
number sizes the wrong work.

Note what this costs to comply with: nothing. The refusal vocabulary is two steps down this same
file, and `verdict` is the one column research owns outright. A free-text field that can hold a
negative result is the same defect `signal_record` exists to remove — an unverifiable claim in prose
— one field to the left. The candidate stays in `latest.json`; what changes is that it says what it
is, and the sweep concludes in plain language:

<!-- operator -->
> "No dated public reason to reach out — this account keeps its place, on a standard email."
<!-- /operator -->

**Re-research that retires a signal an account already carries** records the negative as a state,
not a sentence: `python -m gtm_core.prospects_state mutate --profile <active> [--product <slug>] --account <id> --set
signal_state=cleared`, plus the verdict as above, and blank the old clause and its provenance on
the account. Blanking alone is not enough: a blank record means *no opinion* and never overwrites
a row, so every pooled row would keep the old source, date, evidence and subject, and
`account_integrity` blocks them. `cleared` is the one value `consolidate` acts on: it blanks the
whole signal group (`why_now`, the six provenance columns, `signal_column`) on the account's rows.
Never write a marker such as "no signal found (re-researched <date>)" into `why_now` instead; its
digits read as an unsourced number (`signal-number-unsourced`). When research finds a signal again,
lift the state with `--set signal_state=`. While both are set, cleared wins, and `consolidate`
reports the account under `signal_cleared_conflicts`.


**Step 7 — Record the signal, don't just write the clause.** A why-now is not finished when a
sentence exists. The sentence is the *output*; what makes it checkable later is the record behind it.

### The two tests a fact must pass — check them BEFORE you record it

Research is the most expensive input in the pipeline, and both of these are free to check while
you still have the source open. Neither is enforced here; both are enforced later, by which point
the spend is unrecoverable.

**1. SENDABLE — can this fact reduce to a clause that ships?** The clause is what renders into
`{{Why Now}}`, and `gtm_core.merge_hygiene.signal_clause` is fail-closed: a fact it cannot reduce
goes to the generic arc instead. Aim the *research* at a fact that satisfies this, rather than
recording one that cannot:

- **No digits at all** — no dates, no money, no counts. `signal-stray-digit` is a hard ERROR, and
  freshness lives in `signal_observed`, which is why the clause is forbidden from carrying it.
  This is the single biggest loss in the pipeline: a funding round is the most common thing a
  research sweep finds and **"$27M Series A for agentic healthcare-finance AI" can never open an
  email here.** When the money is the only fact, keep looking for what the money *bought*.
- **Between `SIGNAL_MIN_CHARS` and `SIGNAL_MAX_CHARS`** (`gtm_core.merge_hygiene`) — a standalone
  sentence, not a paragraph of notes and not a fragment.
- **A verbatim reduction of `signal_evidence`** — you may drop trailing facts; you may not reword.
  A reworded claim is a new claim about a real company that nobody verified.
- **Carries agent/AI content** — `signal-off-topic` fails a clause whose subject the body then
  makes a claim about. A clause with no agent content under an agent body is the most reliable
  "this is generated" tell a recipient gets.
- **No trailing source citation or date stamp.** Those belong in `signal_source_url` and
  `signal_observed`; a clause reading `agentOS launch 2026-05-14 - acme.example/agentos` is a
  research note, not an opener.

**2. SELLABLE — does this fact attest a premise an argument can carry?** Check it against
`premise-vocab.toml` (resolve it: `python -m gtm_core.resolve_knowledge premise-vocab.toml --profile <active> [--product <slug>]`), which is the run's product's own list of what a body may
assume the recipient's evidence establishes. A fact can be fresh, sourced, on-topic and about the
right company and still be unusable, because no spec can rest on it.

**`ships-agent-product` is a FILTER, never a spec premise.** "They built an agent" does not entail
"their agent crosses an organisational boundary", and every argument in this profile is a boundary
argument. That was tested on 2026-08-25 across 56 rows and refuted — 3 send / 6 re-angle / 47 drop,
53 of 56 carrying the same defect — and the vocabulary file says so in capitals. Use it to segment
*who ships agents at all*, then pair it: a row attesting **both** it and `cross-org-agents` is the
strongest candidate there is. **Prefer a boundary fact** — a named partner, an MCP/A2A/AP2 surface
other organisations call, an agent marketplace, a vendor ecosystem, agentic commerce with a named
counterparty — over an internal rollout or a raise. Those are what the arguments are written for.

Populate all six fields on every row that carries a `signal_clause` — they are real columns
(`gtm_core.signal_record`), carried through consolidation, and gated at load time:

| field | what goes in it |
|---|---|
| `signal_source_url` | the **https** page that carries the fact. One source. **Never a search-results URL** — that is where you went looking, and it returns something different next month, so the claim becomes uncheckable exactly when someone tries to check it. |
| `signal_observed` | ISO `YYYY-MM-DD` — when the source published or showed it. Freshness lives **here**, not in the clause, which resolves the old contradiction where a clause had to be dated and was forbidden from containing a date. Anything older than 210 days blocks at load. |
| `signal_evidence` | a **verbatim span** of that source — the sentence the clause is a reduction *of*. Not your summary of it. This is what the clause gets checked against. |
| `signal_subject` | the entity the fact is genuinely **about**. Usually the account. When it is the investor, the parent, the acquirer, or a same-named stranger, write that — the mismatch is the finding, and it can only fire if the truth is on the row. |
| `signal_agent_kind` | `ai` \| `human` \| `none` \| `unclear` — what the word "agent" denotes here. An insurance carrier's agents are people; a staffing firm's are recruiters. Both read as an AI-agent buying signal to a regex **and to a hurried human**. `none` is the correct, common answer for a funding round. |
| `signal_fit` | `0` \| `1` \| `2` \| `3` — wedge fit strength: `3` (wedge-direct / cross-org agent), `2` (wedge-adjacent / AI agent), `1` (sector-fit / enterprise scale), `0` (generic). Governs Touch 2 archetype routing and CxO gate admission. |
| `signal_virality` | `0` \| `1` \| `2` \| `3` — social/industry echo intensity (defaults to `1` in Phase 1). |
| `category_relation` | `prospect` \| `competitor` \| `regulator` \| `partner` \| `adjacent` \| `unclear` — what this account is to us. Decide it here, during research, against `profiles/<active>/knowledge/competitors.toml`. Deciding it at send time means deciding it never. **`regulator` is not a niche case**: a supervisory or standards body writes the rules a governance pitch appeals to, and on 2026-08-21 one was recorded `prospect` — the only value that fit — and staged on a clause describing the framework it had published itself. A fail-closed field cannot fail closed on a value it cannot say. |

`unclear` is a legitimate value and it **blocks**. That is the point: it routes the row back to
research instead of into a sequence. Leaving a field blank does the same thing, so there is no
version of this you can skip your way past.

**Check the record when you write it, not when the judge reads it.** "Gated at load time" means
`account_integrity` runs `signal_record.audit_records` on the list about to enroll — which is the
last possible moment, after research is closed and copy is written. On 2026-09-04 three rows
carried `signal_agent_kind: none` while their own `signal_evidence` said "agent", and one carried a
`signal_subject` left over from a different signal on the same account; all four had sat at
researcher `verdict: send` for weeks and were first caught as `grounding: research=1` inside the
judge, where the only remedy was a data fix plus a re-route. Run the same audit on the rows you
just wrote, before Step 8, and fix or drop what blocks:

```bash
uv run python -m gtm_core.account_integrity --csv <the rows you just recorded>.csv \
  --profile <active> --lane <the lane these rows were routed into>
```

`--lane` is **required**, here and everywhere else this command appears. It does not tune how
strict the run is — it selects *which rules apply*, so leaving it off would not produce a stricter
read, it would produce a read whose rules do not match the list. Name the one lane these rows were
routed into; a list carrying more than one is two runs, not one.

`agent-kind-contradiction` (clause says "agent", kind says `none`) and `signal-subject-mismatch`
(subject ≠ the row's `company` after normalisation) are the two that survived longest; both are
one field each, and both are yours to get right here. A subject that is only the company's shorter
form ("Quillon" for "Quillon Financial") is not the ERROR but the WARN `signal-subject-short-form`
— confirm it is the same company; write the full company name as the subject when you can.

**Also record which matrix SIGNAL this account's own why-now attests — this is the field that was
missing, not just hand-typed and thrown away.** Two more columns, neither gated at load (a list
without them still passes — this is new, not a migration), but both are what makes the message
axis checkable the way the persona axis already is:

| field | what goes in it |
|---|---|
| `signal_column` | the matrix's **signal column label**, written verbatim, for this account's own **segment** grid — e.g. `Compliance event (audit, breach)` or `Partner / third-party agents entering the estate`. This is the one non-derivable fact: the account's persona already comes from its title and its segment is already a column, so this is the only atom worth writing by hand. |
| `hook_cell` | the deterministic matrix cell coordinate (**segment\|signal**, e.g. `enterprise|security`), derived via `gtm_core.hook_cell.derive_hook_cell` from the row's `segment` and observed `signal_column`. If the signal is not found in the matrix for that segment, it gracefully falls back to `segment|generic`. If unresolvable or missing, the row routes to `hold` (`missing-hook-cell`). Recording this coordinate eliminates LLM hallucination and guesswork during drafting. |

Resolve the matrix through `python -m gtm_core.resolve_knowledge hook-matrix.md --profile <active>
[--product <slug>]` (the run's product's own file; a second product with none refuses rather than falling back) rather than reading
`knowledge/hook-matrix.md` directly, so the read stays product-aware.

**Why this exists rather than more copy review.** Three defect classes were invisible for months —
a clause naming a company renamed years earlier, a clause about the investor opening an email to the
portfolio company, and a number that drifted across three documents until it described a mechanism
its source never measured. Each survived two review rounds and was caught on the third by someone
reading carefully. None of them is a matter of taste; all three are contradictions between the clause
and its source, and none was detectable while the source was not written down. With the record they
are **type errors** — a token in the clause that does not appear in the quoted evidence, a number the
source does not contain, a subject that is not the recipient — checked deterministically at load.

> **Verify attribution before a feed event becomes a why-now.** Vibe's `fetch-businesses-events` is a cheap way to batch this sweep (`match-business` → `fetch-businesses-events`, ~1 credit/row, far cheaper than one web search per account) — but its events are attributed loosely, and on 2026-08-12 **more than half of the candidates it returned were wrong or unverifiable**. Three failure modes, all seen in one run: a **name collision** (a health system drew a release from a *credit union* that shares one word of its name; a hospital operator drew a *similarly-named automation vendor*; a company drew news from its own *separately-listed spin-off*), a **partner's or vendor's news** filed under the account (one account drew its AI vendor's own product announcement), and a **product that does not exist** (a "launch" no primary source corroborates). Checking whether the account's name appears in the event text is necessary but **never sufficient** — substring matching is precisely what lets a same-word stranger pass as the account. Open the source for every why-now that will reach copy, and record the outcome as `VERIFIED`, `VERIFIED-CORRECTED`, or killed-with-reason. An unverified event is not a why-now; leave it out rather than quoting it.

> **Interactive Chat Modals (`ask_question`) Restriction:** `ask_question` means your surface's structured question tool — see CLAUDE.md "Multi-Agent Tool Translation" (Claude Code: `AskUserQuestion`; unattended: never block, apply the step's stated unattended rule). The `ask_question` tool is strictly reserved for **global, binary pipeline states** (e.g., credit exhaustion, fallback provider activation, batch lane routing in Step 8, and batch dossier generation in Step 11). The one named exception is Step 0: choosing the run's product, asked once per run. It is explicitly forbidden for row-by-row or contact-level reviews. All row-level triage must be routed to the Review Sheet (`lanes-hold-sheet.csv` / `latest.json`).

**Step 8 — Gate & score.** Run `python -m gtm_core.run_state --profile <active> [--product <slug>] start-stage --stage gate_score` before this step and `... complete-stage --stage gate_score` after it.

**Name the rubric you scored against, in the run header, before anything else in this step.** Not
"the ICP rubric" — the file and the version, as the scorecard prints them. On 2026-09-21 a
1003-row pass scored every account against a rubric assembled from plan prose while the tenant's
maintained one sat unread in the profile: the ICP-fit axis was a description **length** check, a
negative research finding scored as a positive one, and 806 of 1000 rows came out Tier A with a
mean that tracked how many teams had listed a company. Every check was green. A rubric nobody
named is a rubric nobody can review. If `knowledge/icp-scoring.toml` is missing, say
`backlog not scored: add knowledge/icp-scoring.toml` in the run header and in the final report —
never skip silently. A backend pack run whose rubric (the product's, else the company's) cannot rank stops before it starts (`pack_not_ready`).

**If the profile ships `knowledge/scorecard.toml`, score through it rather than by hand.** The
engine refuses to emit a number when an input is missing — the row gets a **category naming the
unlock** instead, which is what keeps "we never researched this" distinguishable from "we
researched this and it is weak":

```bash
uv run python -m gtm_core.scorecard score --profile <active> [--product <slug>] --items <rows.json>
```

**Every row in `<rows.json>` carries its `signal_agent_kind` from the Step 7 record; do not type
`agent_evidence`.** The engine derives it from the kind (`ai` → present, `none`/`human` → absent,
blank/`unclear` → categorised as not assessed), refuses a supplied word that contradicts the kind,
and needs `agent_evidence` supplied only to refine `none`/`human` to `industry_only`.

Its JSON output carries an `event` object ready for the ledger — append it with the same
`ledger_cli append-history` call Step 10 already uses, so the run records **which rubric, at which
version**, scored how many rows into which tiers. That field is what lets `outcomes-sync`
attribute a reply-rate change to a rubric change rather than to noise; without it the loop cannot
be measured at all. The scorecard never writes the ledger itself — it computes, you record.

Add `--product <slug>` when the run is bound to one product and `--overlay <slug>` when an
experiment was admitted, exactly as every other knowledge read in this skill does. `explain`
prints the resolved card, its axes, the inputs it requires and the inputs it derives (and from
which record field), which is the fastest way to see what a row is missing. Each scored item comes back with `rubric_source` + `rubric_version` on it
— **carry those through to `finalize`, which refuses a scored row without them.** A profile with
no card falls back to the hand-applied rubric below; it does not silently score against a default,
because a default rubric is the undeclared rubric this whole step exists to prevent.

Then offload the math and ranking to `gtm_core.score_prospects` to prevent hallucinated arithmetic or manual sorting errors. **The scorer is profile-blind by design (it has no `--profile` flag): you apply the tenant's segment gates and rubric** (from `icp-personas.md` / its linked scoring file) **and supply each candidate's `fit_score` and `segment`**; the CLI owns heat, cap, tier and rank. Save candidate records with their `fit_score`, extracted signals and raw feed metrics into a JSON file, then run:

```bash
uv run python -m gtm_core.score_prospects --items <candidates.json> --out <scored.json> \
  --dropped-out <dropped.json>
```

`--out` holds **only published rows** (Tier A/B); rows below the threshold go to `--dropped-out` as `tier: drop` / `verdict: drop` — **never concatenate the dropped file into the items handed to `finalize`**. Paste the stderr line `scored N · published P (A: a, B: b) · below threshold D` into the run header; a stderr warning about an unknown `segment` means fix the item and re-run. Pass `--publish-threshold` / `--tier-a-threshold` / `--ceiling` when the profile's rubric differs from the defaults.

The CLI deterministically drops anything below the publish threshold (default ≥6), applies the **Heat axis** (+2 for topic-intent score ≥75 on any feed, +1 more for double-intent convergence across 2+ feeds; 60–74 flagged elevated with 0 pts, capped at ceiling), assigns `tier` (`A` vs `B`), and deterministically ranks finalists (Tier A → Heat → New-in-Role → Recency → Score). Aim ≥3 Tier-A; if short, note "broaden next run."

**Every finalist leaves research with a verdict — `send`, `re-angle`, or `drop` — plus a
`verdict_reason` for anything that is not `send`.** "Not sendable" has to be a representable output
of this step, or the shape of the failure is fixed in advance: a research run asked for 442 emails
produces 442, because nothing in the pipeline can say *no* about an individual row. It is not a
score threshold restated — a 9-scoring account whose only dated signal turns out to be about its
acquirer is a `re-angle`, and a competitor is a `drop` at any score.

**"Finalist" is not the only row that gets one.** A candidate the Step 6 sweep dropped never reaches
this step, so for months nothing assigned it a verdict and the negative result went into `why_now`
instead (545 rows, 541 of them with `verdict` blank). Any candidate that leaves research **for any
reason** carries a verdict: a Step-6 empty sweep is `re-angle` with the reason, exactly as if it had
been decided here. The row is still in `latest.json` either way — the only question is whether it
admits what it is.

- **`send`** — the account is right, the seat is right, and the clause survives its own record.
- **`re-angle`** — real account, wrong angle. The clause cannot carry this pitch (it is about the
  parent, it is a human-agent homonym, it is stale, the proof does not map). Goes back to research.
- **`drop`** — a competitor, a partner where cold outbound is the wrong motion, a dead account, an
  entity that no longer exists under that name. Write the reason; it is what stops the same row being
  re-sourced next month and re-decided from scratch.

A `drop` should also go to the durable suppression ledger with its reason, not just be left out of
one file — `.pool/suppression.csv` is the source of truth, and a row omitted from a build output
comes back on the next consolidate.

### The verdict is not the enrollment gate — the LANE is

`verdict` says what research concluded. **`lane` says which body the row can carry**, and they are
different questions. Enrollment reads the lane (`gtm_core.account_integrity --lane <lane>`), which
widens `--require-verdict` to that lane's admissible set:

| Lane | Admissible verdicts | The body it carries |
|---|---|---|
| `personalised` / `signal` | `send` | a clause grounded in this account's own recorded signal |
| `repair` | `send`, `re-angle` | a personalised body whose defect is fixable — re-research, re-draft |
| `generic` | `send`, `re-angle`, **blank** | a body that makes **no account-specific claim** |

**Read that middle column again: `re-angle` and blank are enrollable in the generic lane.** They
were not always — the gate hard-dropped every non-`send` row and stranded 461 of 598 pooled rows,
which is the defect `gtm_core.lanes` was built (2026-09-03) to fix. In the generic lane
`no-dossier`, `verdict-missing`, `relation-unresolved` and `why-now-not-a-signal` report as one
advisory line each rather than per-row errors, because a body referencing no research cannot be
wrong about research — only an **absent** record is advisory. Every other class — competitor (a listed name or alias, any
subdomain, or the contact's email domain), academic domain, stale artifact, and a
**wrong** record (`signal-stale`, future-dated, a search-page source, subject mismatch, human-agent)
— stays a hard ERROR in **every** lane. With `--lane`, a verdict the lane does not admit is a
`verdict-inadmissible` ERROR whether or not `--require-verdict` is passed. At enrollment, add
