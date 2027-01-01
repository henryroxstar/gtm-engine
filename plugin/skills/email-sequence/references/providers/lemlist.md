# Provider adapter — lemlist

Maps the skill's logical staging flow to lemlist through the shared sequencer MCP server. **Read this before staging.**

## Tool namespace

lemlist is reached ONLY through the in-repo `mcp__sequencer__*` server. Its hosted MCP is never wired — it includes a generic `call_api` that could reach every route below. **Email steps only**: LinkedIn, call, SMS and WhatsApp steps are refused.

- **Headless (VPS agent / app):** `mcp__sequencer__create_sequence` — the server is started for the profile's `email_tool` with exactly that vendor's key, and only when the vendor is admitted on this deployment.
- The bare function names below are the same on every sequencer. If no sequencer server is connected, fall back to the skill's manual path.

## The one rule

**Never launch. lemlist has no draft-only create, so a campaign is created with `autoReview=false` pinned, then kept paused; the campaign start, the lead review queue start, resume and re-subscribe routes are on the never-send list, and there is no tool for any of them. A person activates in lemlist's UI and reviews each lead there.**

A campaign built here is **inert**: its status must be `"draft"` or `"paused"`, **and** `autoReview` is the boolean `false` for the dispatcher to enroll anyone, and it is read back again immediately before and after the enrol request. Staging is safe by construction: build, hand the plan to the gate, stop.

## Capability map

| Logical step | Tool | Key params | Notes |
|---|---|---|---|
| Find a sending account | `list_email_accounts` | `search` | |
| Create the campaign | `create_sequence` | `title`, optional `email_account_ids`, `schedule_id` | `autoReview=false` is pinned; the adapter reads the state back and refuses unless it is `draft` or `paused` with auto-review off. |
| Create a schedule | `create_schedule` | `name`, `timezone`, `time_slots` | |
| Add one step per touch | `add_sequence_step` | `sequence_id`, `step_type` (`Email` only), `absolute_days`, `variants` | The adapter appends lemlist's signature tag and then its unsubscribe placeholder to every email step (lemlist adds neither). |
| Attach sending accounts | `add_email_accounts_to_sequence` | `sequence_id`, `email_account_ids` | |
| Enroll leads | *(none — Python only)* | | One request per lead, never retried, under one claim. HTTP 400 means already in this campaign and 409 means in another campaign — **neither is enrolled here**. A timeout on a lead stops the loop and marks it unknown. |
| Read config / stats | `get_sequence_settings`, `get_sequence_stats`, `get_consolidated_stats`, `list_sequences`, `get_inbox_threads` | | Read-only. The settings read needs lemlist's **Email Pro** plan or above; on a lower plan every staging step refuses, because auto-review cannot be shown to be off. |

## Compliance preflight — where the address and the opt-out actually live

The adapter returns its settings as one normalised read; `None` means *not readable* and never counts as on.

```bash interactive-only
uv run python -m agent.sequencer_settings_cli --profile <active> --campaign <campaign-id> > settings.json
uv run python -m gtm_core.email_compliance preflight --profile <active> --provider lemlist \
    --normalised-json settings.json --sequence-id <campaign-id>
```

The CLI read above is an **operator-run step**: a hosted shell never holds the sequencer key, and
`agent.sequencer_settings_cli` is refused there (`agent/script_exec.py`, TI-R12). **In a hosted run**, call
`get_sequence_settings` instead, save its whole result unedited to a file under the content root, and pass that
file as `--normalised-json`; the preflight reads its `normalised` part. When `normalised` is null the read
failed: the preflight refuses, and the fix is to read again, never to fill the values in.

**The postal address is the signature of the lemlist user who owns the mailbox** (a person sets it in lemlist; the adapter can read it and is denied changing it). lemlist sends it only where the email carries `{{signature}}`. The adapter reports a mailbox's address only if that user has a signature and every email carries the tag; otherwise the check fails and the `why:` line names the step. Enrolment checks the signature tag and the unsubscribe placeholder again on the live copy and refuses if either is gone. `{{signature}}` is documented for HTML emails; a plain-text email needs `{{plainTextSignature}}`, and lemlist's documented campaign settings do not say which kind a campaign sends, so live-contract step L12 has a person confirm the address in a sent email.

The preflight checks the postal address on every sending mailbox, a visible opt-out, and the capabilities below. `--attest <capability>` is accepted **only** for a capability the registry records as unreadable, and only for that run; it renders as `ATTESTED`, never `PASS`. On the Gate-2 card each such setting is named with its lemlist UI path, and approving the card is the attestation.

## Quirks & limits

- **Rate limit: 20 requests per 2 seconds.** A big list is a long sequence of single requests; the dispatcher reports enrolled / unknown / not tried.
- **The AI interest mark is irreversible**, so no tool writes it.
- **The legacy `/unsubscribes` routes sunset on 2026-11-01**: the adapter uses `/v2/unsubscribes/*` only.
- **lemlist reschedules out-of-office replies instead of pausing**, so `ooo_auto_pause` is a policy decision (PRD D1), not a toggle.
- **The unsubscribe link is manual per step** — the adapter inserts it and the preflight reads it back.
- **Enrollment is the PII step.** It pushes prospect identity and email to lemlist's servers.

## Capability contract — what the PRODUCT does, and what this workspace switched on

Two different facts: a **capability** is a property of lemlist's product (same for every tenant, dated, in [`gtm_core/sequencers.toml`](../../../../../gtm_core/sequencers.toml)); a **configuration** is a toggle someone can flip in the vendor's UI at any moment and is read live at every preflight. This adapter does not restate the registry's values. A vendor with no dated row refuses every capability, so lemlist cannot pass preflight until its live-contract run (`scripts/sequencer_live_contract.sh lemlist --profile <test-profile>`) dates its rows; a row also expires (`max_age_days`) and then falls back to attestation.

```bash
uv run python -m gtm_core.sequencers lemlist
```

The registry records ten capabilities for every sequencer. The preflight governs four; the other six are
recorded so a future session does not "discover" one and read its absence as an oversight:

| Capability | Status here |
|---|---|
| `stop_on_reply` | Governed (blocking). Read back by ``agent.sequencer_settings_cli`` (operator run) or the ``normalised`` part of ``get_sequence_settings`` (hosted run). |
| `ooo_auto_pause` | Governed (blocking). lemlist reschedules out-of-office replies rather than pausing; whether that satisfies the duty is the PRD's D1 decision, taken with this vendor's phase. |
| `reply_categories` | Governed (advisory). The vendor's own reply label — a SECOND witness that may only make routing more conservative; never a suppression trigger (§R5). |
| `reply_text_unsubscribe` | Governed (advisory). Our own matcher (`gtm_core.optout_watch`) carries the load. |
| `dnc_read` | Used. `list_dnc_lists` → `get_dnc_items` back the suppression mirror. |
| `dnc_write_add` | Used, behind a gate, **add only** — written by `agent/dnc_dispatch.py` after approval. |
| `webhooks` | Phase 2. Unsigned: the shared secret rides in the body and is stripped before storage. |
| `reply_send` | **The vendor has it; this system must not.** No send tool exists; `reply_to_email` and its relatives are denied on every connector. |
| `prospect_pause` | The vendor can pause a lead; deliberately out of scope here. |
| `behaviour_branching` | Not used. |
