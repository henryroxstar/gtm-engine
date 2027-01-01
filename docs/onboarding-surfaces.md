# Onboarding surfaces — parity and interaction fidelity

**This file owns the surface-comparison fact.** Any doc that mentions "why does Telegram feel
different from Claude Code onboarding?" should link here instead of restating this table. (Design
rationale for the underlying engine lives in an internal planning doc, not shipped here.)

## One engine, thin adapters

There is exactly one onboarding engine — [`agent/onboard/`](../agent/onboard/) — and one
contract, [`schemas/profile-draft.schema.json`](../schemas/profile-draft.schema.json)
(`ProfileDraft`). Every surface below calls the same `ingest → extract → render → stage → promote`
functions and produces the same staged bundle under `profiles/.staging/<slug>/`. What differs
between surfaces is **interaction fidelity** — how the interview and review gate are presented to a
human — never the output contract. That difference is by design, not a bug to fix.

## Available surfaces

| Surface | Adapter | Interview | Review gate | Notes |
|---|---|---|---|---|
| **Claude Code** (default) | `plugin/skills/setup/` + [`agent/onboard_cli.py`](../agent/onboard_cli.py) | `AskUserQuestion` (interactive, gap-only) | voice sample + open staged files in chat | richest surface — this is where a founder should be sent by default |
| VPS / Telegram | [`cockpit/onboarding.py`](../cockpit/onboarding.py) (`/onboard`, `/onboard_confirm`, `/onboard_cancel`) | text prompts, single-shot (no gap-by-gap interview) | text confirm (`/onboard_confirm <draft_id> <name>`) | inherits every render/placeholder/collision fix for free — same engine, no separate maintenance |

- **Claude Code** is the only surface with a real gap-interview (`AskUserQuestion`) and inline
  low-confidence flagging at the review gate — see "Step 3 — A few quick questions" and
  "Step 4 — Review together (the gate)" in
  [`plugin/skills/setup/body_template.md`](../plugin/skills/setup/body_template.md).
- **Telegram** collects a URL or pasted text, stages a draft, and asks for a one-line
  `/onboard_confirm` — there is no per-gap interview loop. A founder onboarding over Telegram will
  see more unresolved `gaps[]` in the staged files than one who went through Claude Code.

## Cross-surface resume

A resume point is just a staged-but-unpromoted draft with a timestamped
`.onboard-meta.json` (see `agent/onboard/staging.py:stage()`). **Resume only works within one
deployment**, because staging lives on a filesystem, not a shared service:

- A draft staged via the VPS Telegram bot is resumable from the VPS Telegram bot (`python -m
  agent.onboard_cli status` / the "Step 1 — Resume check" step in `body_template.md` both read the
  same disk).
- A draft staged in a laptop Claude Code session is **not** resumable from Telegram, and vice versa
  — a laptop and the VPS are different disks. There is no cross-deployment handoff today.

## Which surface to pick

- **Onboarding a new founder/company, and a human is available to answer a few questions** — use
  Claude Code (`setup` skill). It has the richest interview and the only inline
  confidence-flagging, which matters most for the tenant-boundary risk (wrong-company facts
  landing in a real profile).
- **A quick draft from the VPS, no laptop session open** — use Telegram `/onboard <url|text>`,
  then review the staged files yourself before `/onboard_confirm`. Expect more `gaps[]` to remain
  unresolved than the Claude Code path.

## `/wizard` vs. `/onboard` (Telegram naming overlap)

`/wizard` was **permanently removed** as a profile writer (`PRD-075` A1-R19; see [`RULES.md`](RULES.md) "The Telegram `/wizard` no longer writes `profiles/`"). Typing `/wizard` in Telegram refuses immediately and directs operators to the Claude Code `setup` skill on a laptop; on the operator VPS, `./profiles` is mounted read-only into `gtm-agent`.

Use `/onboard <url|text>` (followed by `/onboard_confirm`) when staging a draft from Telegram, the Claude Code `setup` skill for interactive gap-filled onboarding, or the hosted API (`POST /v1/onboard` + `PATCH /v1/profiles/{slug}/structured`) for app-driven onboarding and profile updates.
