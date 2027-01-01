# Email Sequence — Merge-Render, Signal-Split, Staleness, List-Fit & Reading Pass

## Merge-render gate (a sequence is templates × a CSV — lint the combination)

The pack linter above judges *finished text*. A sequence is not finished text: it is 2–4 templates
rendered against N prospect rows at send time, and the pack linter never sees the result. That gap
is not theoretical — on 2026-07-28 a spec passed the copy gate with **zero errors across 1,002
renders** while 9 rows in `ready-to-load.csv` would have sent `Hi 🍦,` or *"agents at Canopy GBS |
SAP Consulting | AI & Automation | move…"*, and 60 more read as an obvious mail-merge
(*"Once agents at Northwind, Inc. move…"*). Merge-field values are invisible to a copy linter.

**Run this before staging copy and again before enrolling any batch. Zero errors, or do not load:**

```bash
uv run python -m gtm_core.outreach_lint render <spec.md> \
  --csv content/<active>/prospects/sequences/ready-to-load.csv \
  --signoff "<the sending colleague's real first name>" \
  --daily-cap <mailboxes x their daily limit> \
  --ban-file profiles/<active>/knowledge/voice-bans.txt \
  --case-study-file profiles/<active>/knowledge/outreach-case-studies.txt \
  --stem-file profiles/<active>/knowledge/outreach-banned-stems.txt \
  --profile <active> \
  [--product <slug>] \
  --sequence-id <sequence-id> \
  --json content/<active>/prospects/evals/qa/<sequence-id>-<YYYY-MM-DD>.json
```

**`--json` is not optional bookkeeping — it is the only reason any rule can ever be retired.**
Every gate in this repo prints and exits, so the strongest evidence the pipeline produces was
invisible ten seconds later, and `gtm_core.eval_calibration rules` — which decides keep /
recalibrate / delete per rule from fire rate crossed with human evidence — had **zero records to
read**. A rule with no persisted QA record is reported `no-control`: not "fine", *unknown*. Two
records is the minimum before that report says anything. Drop this flag and the rule fleet is
frozen forever, with no way to tell a working rule from an inert one.

**Never quote a rule count from memory or from this file — ask the linter.** Several different
totals were written down here at various times, and by 2026-08-27 every one of them was wrong —
including the one the previous sentence used to print. A restated number goes stale silently and
then gets cited as evidence, which is why §R14 says a number in prose is derived, never typed.
Cite the command, not its output:
```bash
uv run python -m gtm_core.outreach_lint --list-rules content/<active>/prospects/evals/rules.txt
```

**Pass `--profile` — the premise AND derivation checks are off without it.** An opt-in check nobody
opts into is an inert check, which is how a rule can sit dead for months. It loads
`knowledge/premise-vocab.toml` plus the fact registry (`claims.toml` / `proof.toml` /
`angles.toml`), turning on `premise-unsupported`, `claim-status`, `proof-status` and
`slot-attribution` in one flag.
`premise-unsupported` asks: does *this row's own recorded evidence* establish what the body claims?
That is the class six of twelve operator rejections named on 2026-08-21 — *"single internal tool
(Navigator) — doesn't establish the multi-framework credential pain"* — and it fired on none of the
every rule in the fleet, because the fact was true, on-topic, about the right company and specific. The body claims
plurality and the evidence attests one thing. **Past half the list it reports one SATURATED
aggregate rather than a wall**, because at that point it is not a defect in each row: the argument
is asking a list to establish something it was never selected for. Fix by re-aiming the argument or
re-cutting the list — never by softening the body.

**There is no `--hook-matrix` flag to pass any more.** The hook-cell rules retired on 2026-09-24:
the cell a spec implements is DERIVED from its declared `angle:` rather than declared beside it, so
the two can no longer disagree. The flag is still accepted and ignored with a printed notice — do
not pass it. The campaign-wide question — are these arguments distinguishable, and does every
populated seat have one — is `gtm_core.hook_coverage`, run once per campaign.

It parses the touches straight out of the spec's `**Step N — Day D**` blocks (no second artifact to
maintain), renders every touch against every row, and runs the real copy rules on each render plus
`gtm_core.merge_hygiene` on each row. Beyond the per-row field checks it catches four things a
single-email view cannot:

- **`unknown-merge-tag`** — a `{{tag}}` that is not a real provider field label. This is the check
  that would have caught `{{Company Domain Name}}` (Saleshandy's label is `Company Domain`) before
  the import 400'd.
- **`possessive-sibilant`** and **`article-collision`** — the two ways a merge tag collides with the
  words around it: `{{Company}}'s` against a name ending in s/x/z ("Gears & Vectors's stack"), and
  `the {{Company}}` against a name carrying its own article ("the The Meridian Group stack"). Both
  are reported once per touch with a count, because the fix is one line of copy, not N row edits.
  **`the stack at {{Company}}` is the phrasing safe for both** — reach for it by default; fixing one
  collision with the other's phrasing just trades the bug.
- **`empty-merge-tag`** (ERROR) — a tag the copy renders that is **blank for some rows**. The
  sequencer substitutes an empty string, so `Saw the news out of {{Company}}: {{Why Now}}.` ships
  as *"Saw the news out of Acme: ."*. Nothing else catches this: the copy linter sees a
  grammatical sentence with a word missing. The fix is to split the list, never to add a fallback
  value — a fallback just sends filler.
- **`unused-signal-column`** — rows whose `why_now` **reduces to a sendable clause** that no touch
  renders. The prospecting run paid to find a dated trigger and the copy is throwing it away. It
  counts only *usable* signal, not merely populated cells, so the number is the work you can act on.
- **`signal-off-topic`** (ERROR) — a rendered `{{Why Now}}` clause that never mentions the subject
  the body then makes a claim about. Found 2026-08-19 on the Run-500 send: 101 of 453 live rows
  opened on a clause with no AI/agent content under a body whose next paragraph claimed something
  about the recipient's agents. Those two paragraphs visibly do not connect, and that seam is the
  most reliable "this is generated" tell in a merge send. Fix by re-researching or suppressing the
  row, never by softening the body — a body vague enough to fit any clause fits none of them.
  Companion **`signal-not-an-event`** (WARN) counts clauses that are standing descriptions rather
  than dated triggers; true and specific, just a weaker opener.
- **`touch-not-personalised`** (ERROR) — a touch whose rendered copy is under 10% recipient-derived,
  i.e. it varies only by the company name. On the 08-18 specs touch 1 was 19-20% and touches 2 and 3
  were 3-4%, so 453 people received a byte-identical step 2; one forward between two recipients ends
  the campaign. Silent when no row carries usable signal (a generic sequence has nothing to carry).
- **`thread-sentence-repeat`** (ERROR) — the same substantive sentence in two touches that land in
  ONE thread, where the reader has the earlier message directly above. The stem-level version of
  this (one scripted hedge construction framing every touch) retired on 2026-09-24 with no
  replacement gate; §3 above is where that cap now lives, and it is yours to hold.

### One spec file = one variant = one CSV (the gate is not additive)

The linter renders **every** `**Step N — Day D**` block it finds in the file against **every** row of
the `--csv`. A spec holding two variants therefore renders both against each list — so a two-variant
spec × two lists lints each variant against the wrong audience as well as the right one. That is not
a stricter gate, it is a **blind** one:

- The error count stops being attributable. On 2026-08-18 a combined enterprise+startup spec reported
  `236 errors` against the enterprise CSV and `288` against the startup CSV; the real numbers were
  236 for the enterprise copy and **0** for the startup copy — the 288 were the enterprise copy
  scored against startup seats. Two very different situations produced two similar-looking numbers.
- Warnings roughly double (836 vs 315 here), which trains everyone to ignore them.
- Worst: a variant that is genuinely clean can be buried under a sibling's errors, and a variant with
  a real defect can be waved through as "that's just the cross-render."

**So: one variant per spec file, named for its audience, linted against only its own list.** If a
campaign has three segments, that is three spec files, three CSVs, three linter runs, each 0 errors.
Never sum them and never lint a multi-variant file — if you inherit one, split it first.

### The CSV column that feeds `{{Why Now}}` is `signal_clause`, not `why_now`

`why_now` holds the **research notes** — multi-fact, pipe-separated, dated, often 300+ characters.
`signal_clause` holds the **contract-conforming sendable clause** (12–110 chars, capitalized start,
standalone sentence) that the provider field actually takes. They are different columns with
confusable names, and `why_now` is the one that reads like the answer.

On 2026-08-18 an import payload built from `why_now` was caught only by diffing it against the
previous run's payload: 280 of 292 rows differed, and every one would have shipped a paragraph of
research notes into the first line of a cold email. **Before any import, diff the payload you are
about to send against the last accepted `import-*.json` for the same people** — same email → same
`Why Now`, or explain every difference. A field-by-field diff against the last known-good payload
costs one script and catches wrong-column, wrong-encoding, and silently-truncated values at once.


## Signal-led vs generic — split the pool, don't force one sequence

A "why now" cannot open a merge sequence unless **every enrolled row has one**. Run:

```bash
uv run python -m gtm_core.prospects_consolidate split-by-signal --profile <active>
```

It writes `ready-to-load-signal.csv` and `ready-to-load-generic.csv` under `sequences/.pool/`
(PS17 — neither is something a human loads directly; a merge sequence is built *from* one of them
by a later, explicit step, so they sit beside `master-list.csv` in the hidden pool rather than in
the visible `sequences/` folder): the signal file carries rows whose `why_now` reduces to a safe
clause, in a `signal_clause` column for a `{{Why Now}}` custom field; the generic file is the rest,
for the generic arc. Then lint and stage each spec against **its own** CSV.

`gtm_core.merge_hygiene.signal_clause` is deliberately **fail-closed** — a row it cannot reduce
goes generic rather than sending a mangled opener. It rejects, by construction:

- **intent-topic scores** (`machine learning & artificial intelligence (intent score 81)`) — a
  targeting input, not an event; quoting it back reads as surveillance and says nothing dated;
- **research recording the ABSENCE of a signal** (*"No dated funding round confirmed"*) — a note to
  ourselves that would open the email by telling the prospect we found nothing about them;
- **unverified markers** (*"to confirm at outreach"*), truncated sources, and anything that will
  not fit an opening clause.

The clause is a **verbatim span of our own research, never a paraphrase** — reduction may drop
trailing facts, but rewording invents a claim about a real company that nobody verified. Expect a
low yield (22 of 94 populated values on 2026-07-29); that is the gate working, not a bug.

> **The reducer guarantees formatting, not truth.** A human reads every clause before staging —
> it asserts something about a real company in the first line of a cold email.

### Split by PREMISE and SEAT, not only by signal — before you write the spec

Three axes, in this order: **signal → premise → seat.** Signal decides whether a row *can* take a
dated opener. **Premise decides whether this argument may be made to it at all**, and it is the one
that actually gates — `premise-unsupported` is a hard ERROR, and past half the list it stops
itemising and reports one **SATURATED** aggregate, because at that point it is not a defect in each
row: the spec is asking a list to establish something it was never selected for. Seat then decides
what the body may lead on.

Routing by seat alone looks reasonable and fails loudly: measured 2026-08-29, a seat-only split of
a clean, address-verified list returned **78% SATURATED** on the first lint, because seat says
nothing about whether the row's evidence supports the claim. Bucket by premise first — attest each
row against `premise-vocab.toml` via `gtm_core.hook_coverage.premise_unsupported` — then split
those buckets by seat. A `(premise × seat)` cell with rows and no spec is a gap worth a new spec;
a spec with no cell is an argument with no audience.

**Seat** decides what the body may lead on,
and it is an independent axis. The mapping is a **lookup, not a judgement call**, and it has one
home: each `[[seat]]` in `knowledge/role-vocabulary.toml` carries its `lead_pain`, its `gain`, its
`forbidden_pains` and its `register`. A CISO's attribution pain fired at a founder is a defect,
because a founder loses sleep over the stalled deal, not over which agent acted — and that is now a
`forbidden_pains` entry rather than a paragraph someone has to remember.

Bucket the list before drafting, using the linter's own classifier so the split and the gate agree:

```python
from gtm_core.linters.outreach import persona_of, seat_of
# persona_of -> the fine-grained matrix persona: "ciso" | "cto" | "ceo" | "cloud-architect" |
#               "ai-platform" | "cpo" | "data-compliance" | "compliance" | "finops" |
#               "partnership" | None
# seat_of    -> the copy bucket that persona belongs to: "security" | "cto" | "ceo" |
#               "architect" | "ai-platform" | "product" | None
```

Two views of one vocabulary. `persona_of()` is what a `hook_cell` is chosen against; `seat_of()`
is the coarser bucket the `persona-lead-mismatch` rule reasons about. **`finops` and `partnership`
resolve as personas but have no seat** — measured across the whole pool they hold 0 and 1
recipients, so no copy is owed to them; they are recognised only so they can never be invisible if
one is sourced.

Both return `None` for a title they do not recognise, and `persona-lead-mismatch` stays **silent**
on those rows by design (silence is the safe default). Silence is not a pass. The tail was 79 of
292 rows on 2026-08-18 and is **12 of 397** after the H3 widening — the remainder is genuinely
ambiguous (a bare `CRO` is Chief Revenue or Chief Risk; `Chief Transformation Officer` maps to no
seat this product sells to). **Resolve what is left by hand into an explicit, written title→persona
map committed alongside the list**, and assert 0 unrouted before drafting. A row the classifier
cannot place is a row whose copy nobody checked.

Then write **one spec per declared `hook_cell`** — in practice one per persona cohort large enough
to be worth its own argument, which is usually but not always one per seat. The seat is what the
copy is *linted* against; the cell is what it *argues*. Lint
each against only its own bucket (see *One spec file = one variant = one CSV*).

**Do not "fix" a persona-lead-mismatch by adding the other seats' vocabulary to one shared body.**
That clears the rule — the rule only fires when a body carries security-seat stakes and *none* of the
recipient's own — while leaving the actual defect in place, and it produces the single-theme monotone
that the 2026-07-17 v3 review already convicted once. Silencing a fail-closed check without removing
the cause is the pattern that `afdd1b4` was written to stop; do not reintroduce it here.
- **`same-company-identical-copy`** — two contacts at one company receiving byte-identical copy.
  Colleagues compare notes; a normalization pass can also merge two spellings of one company into a
  cluster that wasn't there before.
- **Severity that follows the copy** — `last`/`title` defects are advisory until a template actually
  uses `{{Last Name}}` or `{{Job Title}}`, at which point the same defect ships and becomes an error.

`--daily-cap` prints how long the list takes to work through (334 rows × 3 touches at 30/day is ~7
weeks) — informational, never a gate, but it often changes whether the sequence is the right shape.

**Reading the output:** a finding that fires on *every* render is collapsed to one `touchN (all N
renders)` line — that is a template problem, fix the touch. Anything still itemized per row is
genuinely data-dependent. Nothing is hidden: a rule firing on a subset always stays itemized.

Most merge defects are repaired automatically at consolidation (`gtm_core.merge_hygiene` runs inside
`prospects_consolidate`), so a clean run is the norm. **An error here means a row needs a human, not
a retry** — the module refuses to guess a person's name from an email address, and neither should
you. Fix the source row or drop it; never hand-edit `ready-to-load.csv` to silence the gate, since
the next sweep regenerates it.

## Staleness gate (check EVERY body before it can send)

Copy goes stale when the rules improve after it was drafted. The linter's `RULES_VERSION`
(`gtm_core/linters/outreach/roles.py`) is the source of truth:

- **Stamp at draft time.** The sequence spec and any pack of per-prospect bodies carry
  `Rules-Version: <RULES_VERSION current at drafting>`.
- **Re-check at every consequential step** — before enrolling prospects, before updating step copy,
  and **before advising the operator that a sequence is ready to Activate**: if the stamped version
  is older than the linter's current `RULES_VERSION` (or missing), the bodies are **STALE** — re-lint
  and regenerate them first. Stale bodies are never enrolled and never declared activation-ready.
- **Enrolled ≠ exempt.** Bodies already sitting in the provider (e.g. per-prospect merge-field
  copy enrolled while PAUSED) were stamped at enrollment time; when rules move, flag the staged
  sequence as stale in its spec's activation checklist and re-import regenerated bodies before the
  operator activates.

## List-fit gate (run BEFORE any research spend, not before the send)

Every other gate here answers *"is this row well-formed and legal to mail?"*. This one answers the
prior question: **could this person act on the offer, and is the research good enough to open on?**
It runs first because research is the most expensive input in the pipeline, and researching a
mis-aimed list converts budget into nothing at maximum cost. Industry data puts the ordering the
same way — signal-triggered sends reply at roughly 5–18% against 1–3% for generic role-and-size
targeting, and the gap between average and elite senders is a targeting problem before it is a
copy problem.

```bash
python -m gtm_core.list_fit --csv content/<active>/prospects/sequences/ready-to-load.csv --skip-suppressed
```

Exit 1 means do not commission research yet. The findings it raises, and what each means:

- **`role-fit: N clearly wrong seat`** — flag them for a human decision and record the reason.
  **Never auto-delete**: a regex must not unilaterally disqualify a real person.
- **`role-fit: N unclear`** — a human reads these before enrolment. Unclear is not a soft pass.
- **`tier-inverted` / `tier-meaningless`** — the A/B/C column does not predict role fit, so it
  must not drive research spend. **Verify what a tier actually encodes before trusting it.** On
  2026-08-11 the tiers ran backwards: Tier A was 26% on-target and the *untiered* rows were 100%,
  because the tiering scored seniority and company size rather than whether the seat could buy.
- **`source-quality`** — one sourcing method is yielding far worse seats than another. This is the
  cheapest lever in the whole program and it needs zero sends: on the same list, one bulk run
  contributed 71% of the rows at a 35% hit rate while a targeted enrichment run hit 100%. **Source
  the next batch the way the good run did.**
- **`signal-intent-only`** — an intent topic and score (`"machine learning & AI (intent score 93)"`)
  ranks *who to contact*. It is not a fact, it cannot be merged into a sentence, and shipping it as
  an opener renders a non-sequitur.
- **`signal-stale`** — a dated signal past the freshness window. Opening on it is **worse than
  generic**: "saw the news out of X" about a 13-month-old round tells the reader you are working
  from an old list.

**Prefer a structural hook over a news hook.** A dated event decays; a structural fact about what
the prospect's systems actually do does not. Any list that takes more than a few weeks to send will
outlive its news, so `signal_grade()` treats a durable structural claim as first-class rather than
as a fallback. Do **not** let a stale signal silently demote a row to a generic template — that is
how a personalised campaign quietly becomes an untargeted one.

## The reading pass (a ranker, never a gate)

Every deterministic rule in this pipeline encodes a defect
class that a human originally found by **reading the emails**. The rules then made those classes
non-recurring. None of them has ever found a *new* class, and none can: a regex knows only the shapes
it was given.

Which means the arrangement in force through August 2026 was backwards — generation by a model that
can read, verification by patterns that cannot. Three review rounds each surfaced novel classes the
gates had no opinion about (proof mapped to a mechanism its source never measured; an offer whose
tone read as cocky; a seat problem the recipient does not actually have), and each round ended by
encoding those classes as more regex — which guaranteed the next round would find different ones.

**Hold the two tiers apart and give each the job it is good at.**

| tier | job | can it discover? | may it block? |
|---|---|---|---|
| the rule fleet | prevent recurrence of a known class | no | **yes** — deterministic, unarguable |
| the reading pass | find what recurs | **yes** | **no** — rank and record only |

The reading pass must not become a gate. A blocking check whose author is a language model is a
check that can be argued with, and the entire value of the deterministic tier is that it cannot.

**Run it after the gates pass, before enrollment.**

**The whole pass is now one skill: `email-quality judge`.** It scores **every** row (not a sample)
through a cheap pinned model, writes a verdict per row, and asserts that the record count equals the
row count before anything downstream trusts it. Invoke it rather than re-deriving the steps here —
the commands, the completeness check, and the capped repair loop all live in that skill, and a
second copy of them here would drift.

**When no judge is available** (no `ANTHROPIC_API_KEY`, so no `judge` MCP server), the same pass
runs by hand through `gtm_core.prospects adjudication` — `sample` to cover the list, then
`coverage`, `rank` and `novel`. `email-quality` documents that path too; run
`uv run python -m gtm_core.prospects adjudication --help` for the verbs. It is a degradation in
throughput, not in authority: the human labels, never the judge, are the ground truth this whole
program is built on.

Two findings from that pass mean opposite things and are worth naming here, because the second is
the one people misread. **Candidate rules** are classes the read named that no rule covers — wait
for a class to recur across two reads before encoding it, or you are encoding one reader's Tuesday.
**Inert gates** are classes a rule already covers that the read found anyway, and that is the more
urgent finding: a rule that exists and did not fire is worse than a missing rule, because the
pipeline is reporting a check it is not performing. On 2026-08-19 a `--signoff` default silently
disabled four CTA rules at once; they had been green for weeks. Before writing another rule, prove
the existing one runs.

**5. Close the loop — the labels have to change the next run.** A read that ends in a ranked list
changes nothing durable. `email-quality apply` turns the operator's labels into a disqualified
account and a suppression-ledger row; `email-quality report` turns fire rate crossed with human
evidence into a keep / recalibrate / delete verdict per rule. Without that step this pass is the
fourth review round, and the fourth review round is what this design exists to stop.

**6. Ship the top 30 and measure.** As of 2026-08-19: **24 emails ever sent, 0 positive replies, 1
reply (negative), 3 opt-outs — 12.5%**, against an industry-acceptable complaint rate under 0.1%.
Against that, three review rounds and 3,888 lines of gate code have no outcome attached to them at
all. An aesthetic review loop has no fixed point: "would I reply?" is unfalsifiable without replies,
so two careful readers generate correct novel objections indefinitely and the loop cannot terminate.

**A fourth review round is worth less than 30 sends with outcomes attached.** Ship the ranked top 30,
wait the reply window, then run `## After a send window closes` below. The opt-out rate is the one
real signal already in hand — treat it as the headline, not a footnote.

