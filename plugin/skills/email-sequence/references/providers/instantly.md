# Provider adapter — Instantly

Maps the skill's logical staging flow to Instantly through the shared sequencer MCP server. **Read this before staging.**

## Tool namespace

Instantly is reached ONLY through the in-repo `mcp__sequencer__*` server (one shared server for Instantly, Smartlead and lemlist). Instantly's own hosted MCP is never wired: it exposes activate, reply and block-list removal.

- **Headless (VPS agent / app):** `mcp__sequencer__create_sequence` — the server is started for the profile's `email_tool` with exactly that vendor's key, and only when the vendor is admitted on this deployment.
- The bare function names below are the same on every sequencer. If no sequencer server is connected, fall back to the skill's manual path.

## The one rule

**Never activate. Instantly's `POST /campaigns/{id}/activate` is the send trigger — it is on the adapter's never-send list and there is no tool for it. A person activates in Instantly's own UI.**

A campaign built here is **inert**: its status must be Draft (0) or Paused (2) for the dispatcher to enroll anyone, and it is read back again immediately before and after the enrol request. Staging is safe by construction: build, hand the plan to the gate, stop.

## Capability map

| Logical step | Tool | Key params | Notes |
|---|---|---|---|
| Find a sending account | `list_email_accounts` | `search`, `status` | `status:1` is Active. Use the returned `id` (the mailbox address). |
| Create the campaign | `create_sequence` | `title`, optional `email_account_ids`, `schedule_id` | Created in a non-sending state, then read back; anything but Draft or Paused is an error. |
| Create a schedule | `create_schedule` | `name`, `timezone` (IANA), `time_slots` | Makes no request: the returned id is applied when you pass it to `create_sequence`. Use a timezone from Instantly's own list (`America/New_York`, `UTC` and a few others are NOT in it). |
| Add one step per touch | `add_sequence_step` | `sequence_id`, `step_type` (`Email`), `absolute_days`, `variants:[{payload:{subject, content}}]` | Steps live inside the campaign, so this edits the campaign (refused unless it is Draft or Paused). The adapter adds `{{accountSignature}}` to every email that lacks it. A step's id is its 1-based position. **Email steps only; no preheader.** |
| Add an A/B variant | `add_step_variant` | `sequence_id`, `step_id`, `payload` | |
| Attach sending accounts | `add_email_accounts_to_sequence` | `sequence_id`, `email_account_ids` | |
| Enroll leads | *(none — Python only)* | | The `sequence` gate drafts the plan; `agent/enroll_adapter.py` enrolls after approval, with Instantly's blocklist check left on and the skip-if-already-present flags pinned. |
| Read config / stats | `get_sequence_settings`, `get_sequence_stats`, `get_consolidated_stats`, `list_sequences` | | Read-only. |

## Compliance preflight — where the address and the opt-out actually live

The adapter returns its settings as one normalised read; `None` means *not readable* and never counts as on.

```bash interactive-only
uv run python -m agent.sequencer_settings_cli --profile <active> --campaign <campaign-id> > settings.json
uv run python -m gtm_core.email_compliance preflight --profile <active> --provider instantly \
    --normalised-json settings.json --sequence-id <campaign-id>
```

The CLI read above is an **operator-run step**: a hosted shell never holds the sequencer key, and
`agent.sequencer_settings_cli` is refused there (`agent/script_exec.py`, TI-R12). **In a hosted run**, call
`get_sequence_settings` instead, save its whole result unedited to a file under the content root, and pass that
file as `--normalised-json`; the preflight reads its `normalised` part. When `normalised` is null the read
failed: the preflight refuses, and the fix is to read again, never to fill the values in.

**The postal address is the mailbox signature** (Instantly → Email Accounts → the mailbox → Signature; a person sets it). Instantly sends it only where the email carries `{{accountSignature}}`, spelled exactly like that. The adapter reports a mailbox's address only if Instantly returned its signature and every switched-on variant carries the tag; otherwise the check fails and the `why:` line names the step. Enrolment checks the tag again on the live copy and refuses if it is gone. That Instantly really puts the address in a sent email is confirmed in live-contract step L11.

The preflight checks the postal address on every sending mailbox, a visible opt-out, and the capabilities below. `--attest <capability>` is accepted **only** for a capability the registry records as unreadable, and only for that run; it renders as `ATTESTED`, never `PASS`. On the Gate-2 card each such setting is named with its Instantly UI path, and approving the card is the attestation.

## Quirks & limits

- **The default status after create is undocumented** — the adapter reads it back and the dispatcher refuses to enroll unless the campaign is Draft (0) or Paused (2), compared by exact type.
- **`GET /emails` is limited to 20 calls a minute** and backs both inbox listing and thread reads; the adapter spends its own tighter bucket on it.
- **A plan decides what works.** The free trial has no API. Growth covers staging, enrolment and the block list; webhooks need Hypergrowth.
- **Instantly cannot pause one lead.** Stopping a single person is a block-list add or a person in the UI.
- **Unsubscribe**: the merge tag is set by the adapter; confirm a sent email renders a working link (live-contract step L2/L4).
- **Enrollment is the PII step.** It pushes prospect identity and email to Instantly's servers.

## Capability contract — what the PRODUCT does, and what this workspace switched on

Two different facts: a **capability** is a property of Instantly's product (same for every tenant, dated, in [`gtm_core/sequencers.toml`](../../../../../gtm_core/sequencers.toml)); a **configuration** is a toggle someone can flip in the vendor's UI at any moment and is read live at every preflight. This adapter does not restate the registry's values. A vendor with no dated row refuses every capability, so Instantly cannot pass preflight until its live-contract run (`scripts/sequencer_live_contract.sh instantly --profile <test-profile>`) dates its rows; a row also expires (`max_age_days`) and then falls back to attestation.

```bash
uv run python -m gtm_core.sequencers instantly
```

The registry records ten capabilities for every sequencer. The preflight governs four; the other six are
recorded so a future session does not "discover" one and read its absence as an oversight:

| Capability | Status here |
|---|---|
| `stop_on_reply` | Governed (blocking). Read back by ``agent.sequencer_settings_cli`` (operator run) or the ``normalised`` part of ``get_sequence_settings`` (hosted run). |
| `ooo_auto_pause` | Governed (blocking). Instantly's out-of-office pause needs two UI settings and cannot be read back, so this run rests on the Gate-2 approval card naming it (an attestation, never a PASS). |
| `reply_categories` | Governed (advisory). The vendor's own reply label — a SECOND witness that may only make routing more conservative; never a suppression trigger (§R5). |
| `reply_text_unsubscribe` | Governed (advisory). Our own matcher (`gtm_core.optout_watch`) carries the load. |
| `dnc_read` | Used. `list_dnc_lists` → `get_dnc_items` back the suppression mirror. |
| `dnc_write_add` | Used, behind a gate, **add only** — written by `agent/dnc_dispatch.py` after approval. |
| `webhooks` | Phase 2. Unsigned: the receiver authenticates with a per-workspace secret only. Needs Hypergrowth; polling covers Growth. |
| `reply_send` | **The vendor has it; this system must not.** No send tool exists; `reply_to_email` and its relatives are denied on every connector. |
| `prospect_pause` | **The vendor has no per-lead pause verb.** Recorded so nobody discovers a workaround later. |
| `behaviour_branching` | Not used. |
