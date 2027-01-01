# Email Sequence — Provider Staging (PAUSED)

## Stage in the provider — PAUSED (never activate)

**The previous wave has to have been read first — this blocks:**

```bash
uv run python -m gtm_core.prospects wave-gate check --profile <active>
```

It exits non-zero until a wave's outcomes are on file with enough sends for a positive-reply rate
to mean anything, and prints the rate when they are. It also guards domain safety: an opt-out rate
exceeding 5.0% on 30+ sends (or >3 raw opt-outs on <30 sends) blocks the next wave unless acknowledged
with `--ack-high-optout`. Record the last wave with
`wave-gate ingest --profile <active> --json -`, piping the sequencer's own outcomes payload in (the
deterministic side makes no network call; the provider tool is yours to call). This is the PRD's
"require a `positive_reply_rate` reading from the previous wave before staging the next", and it
exists because the alternative already happened: 24 emails sent, 0 positive replies, and three
rounds of aesthetic review run instead of reading the one real signal in hand. The gate does not
judge the positive reply rate (only that somebody looked) but refuses unsafe opt-out surges.

Follow the active adapter's tool map. Read it for exact tool names, required parameters, and quirks;
the logical flow is:

1. **Preflight.** Confirm the provider MCP is connected. `list_email_accounts` → confirm the sending
   account exists and is active/healthy. If the run uses any metered provider step (enrichment,
   verification), run the **budget pre-check** (read `per_run_cap_usd` / monthly cap; estimate;
   trim or fall back rather than breach — never auto-buy). Building a Saleshandy sequence itself is
   not token-metered, but **enrolling leads pushes prospect PII to a third-party processor** — treat
   that as the consequential step.
2. **Create the sequence** (it starts inert — no email sends until it is both resumed *and* has an
   active sending account).
3. **Add one step per touch**, in day order (`absoluteDays` = the cadence offset). Add **variants**
   only where the spec has A/B copy.
4. **Create + attach the schedule** (days, time window, timezone) and **attach sending email
   account(s).** If the profile has a `sending-infrastructure.md` roster, attach **every mailbox
   currently marked `ready_for_sequence: yes`** (re-verified live, not just the file's stamped
   flag) via `add_email_accounts_to_sequence` — not only one. Saleshandy rotates sends across every
   account attached to a sequence, so even distribution comes from attaching the full ready set,
   not from picking a single default sender. Update the roster file's `ready_for_sequence` /
   `last_verified` fields with what you found before moving on.
5. **Configure sequence settings** (config only — never sends). Enable the **one-click unsubscribe
   header** (compliance + deliverability — this is the *Compliance preflight* item 2; assert it reads
   back as `"1"`, don't assume the write took), keep open/click **tracking off** unless asked, and apply any
   operator-requested **CC** (a copy to themselves — *visible to the recipient*) or **BCC** (hidden —
   e.g. a CRM logging address such as HubSpot). CC/BCC values are the operator's own PII — take them at
   runtime or from env; **never read them from committed config**, and never write them into the spec
   file or a ledger.
6. **Do NOT enroll any lead.** `add_leads_to_sequence` and `import_prospects_to_sequence` are denied
   to you outright — calling either fails closed, by design (`agent/permissions.py`). Enrollment is a
   PII egress and is no longer this skill's capability: it is dispatched by Python, after this node's
   `gate = true` pause is explicitly approved by the operator (`sequence-enroll`, the next node in the
   pack graph — `agent/email_dispatch.py`). Your job here stops at composing the plan: pick only
   prospects that pass the **Enrollment hygiene gate** above (verified email, not on DNC / a manual
   pack) **and only after the Compliance preflight has been run and confirmed** — address, opt-out,
   market — then write the plan to the enroll-draft file (Step 6a) and stop.

   When send-cards review is enabled (`send_cards_required` in `settings.json`, default true),
   enroll drafts come from `send-cards apply`:
   ```bash
   uv run python -m gtm_core.send_cards apply --export <file>
   ```
   which writes the approved sequence draft carrying `source: "send-cards"` and `card_ids`.

### 6a. Write the enrollment plan and stop

Write the approved-pending enrollment request to
`content/<active>/prospects/sequences/.pending/<run-id>.enroll-draft.json` as a single JSON object.
`<run-id>` is the **pack run id** given at the end of your prompt, exactly — the gate reads only the
draft named after its own run, so a draft under any other name is never shown and the run fails at
the pause.

```json
{
  "tool": "import_prospects_to_sequence",
  "sequence_id": "<the hashed sequence id from step 2>",
  "step_id": "<the hashed step id prospects enter at>",
  "steps": [
    {"step_id": "<hashed step id>",
     "variants": [{"subject": "<subject as staged>", "content": "<body as staged>", "preheader": ""}]}
  ],
  "prospect_list": [
    {"Email": "<address>", "First Name": "<first>", "Last Name": "<last>", "Company": "<company>",
     "Why Now": "<the row's signal_clause>"}
  ]
}
```

The operator approves **both halves together** — who is enrolled and what they will receive — and
one approval hash covers the whole file:

- **`steps`** is the copy: **every** step of the paused sequence, each with **all** of its variants,
  exactly as you staged them (the copy Step 7 compares against). Before anyone is enrolled, Python
  reads the sequence back from Saleshandy and **enrolls nobody** if a step or variant is missing,
  extra, or worded differently — so a step left out of `steps` blocks the enrollment, it does not
  slip through.
- **`prospect_list`** rows are keyed by the account's **field labels**, and each key is imported as
  that field: the built-in `Email` (required), `First Name`, `Last Name`, `Company`, plus **every
  custom field the copy merges** — e.g. `Why Now` from the row's `signal_clause`. A label the account
  has no field for refuses the whole import; leaving a merged field out enrolls people whose email
  renders with a blank where their personalised line should be.

Use `"tool": "add_leads_to_sequence"` with `"lead_ids": [...]` instead of `prospect_list` only when
enrolling Saleshandy Lead Finder lead IDs (other sequencers refuse it; never put both lists in one
draft — that is refused too). It still needs `steps`, plus a `"leads": [...]` list naming each one:
`{"Lead ID": "<id>", "Email": "<address>", "First Name": "<first>", "Last Name": "<last>",
"Company Domain": "<domain>"}`. Python checks every person against the suppression list at dispatch,
and a lead id is checked through its row: an id with no row, or with two, enrolls nobody. Every lead/prospect in the list must already
have passed the Enrollment hygiene gate and the Compliance preflight above — the draft is what gets
enrolled if approved, so nothing ineligible belongs in it. Do not write partial or speculative drafts:
only prospects you are actually recommending for enrollment right now. An operator's edit at the gate
replaces the whole draft and is checked the same way: people and field values can change, but copy
changed at the gate no longer matches Saleshandy, and nobody is enrolled.

**Present the draft to the operator and stop this node's turn here.** Do not call any Saleshandy tool
after writing it. The gate on this node is what turns your draft into a real API call — never you.

Keep the sequence **PAUSED** throughout. A freshly built sequence is already inert — so the invariant
is simply: **do not call the provider's resume / activate / status-change tool. Ever.** If the
operator says "and turn it on", your answer is to hand them the sequence link and confirm they will
activate it themselves — you decline to flip it.

### 7. Read-back gate — prove live == spec before you hand off (BLOCKING)

Staging is not done when the writes return success. Every `add_sequence_step` /
`update_step_variant` returns `200` with the payload it stored, and that echo is **not** proof the
right copy is in the right sequence — it only proves the provider stored what you sent, which is
exactly what a variant mix-up also looks like.

On 2026-08-17 the sequence titled *"…· Startup · 2026-08"* was staged with the **enterprise** bodies
in all three steps. Every write succeeded, the spec on disk was correct, both gates had passed, and
the ledger recorded a clean build. It sat staged and "ready to activate" for a day; 161 founders and
CEOs were one button-press from a CISO pitch. Nothing in the flow ever compared the *provider's*
copy to the *spec's* copy — the gates all read the spec, and the spec was right.

So, after staging and **before** the hand-off report:

1. `list_sequence_steps` on **each** sequence you just built — a fresh fetch, not the create
   response you already have.
2. Compare **subject and body, byte-for-byte, against the spec that governs that sequence.** Hash
   both sides; compute the expected hashes from the spec *before* you read the live values so you
   cannot rationalize a near-match. Do not eyeball it — the enterprise and startup step 3 above
   shared a subject and differed only mid-paragraph.
3. Confirm the **cadence** (`relativeDays` / `absoluteDays`) and the **step count** match the spec.
4. Confirm you compared against the **right** spec. A byte-match proves the copy is intact; it does
   not prove it is the copy this audience should get. State the sequence title and the spec filename
   side by side in the report so the mismatch is visible if there is one.

Any difference: fix it, then re-read and re-compare. **Do not report a sequence as staged, ready, or
loaded until this passes** — "the writes succeeded" is not the same claim and must not be reported as
if it were.

Also assert the send state is untouched: `active=false`, `emails.total=0`, `scheduled=0` — no lead
has been enrolled yet at this point in the flow (enrollment is a later, separately-gated step; see
Step 6a), so there is nothing to reconcile a count against here.

