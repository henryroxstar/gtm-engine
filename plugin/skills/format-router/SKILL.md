---
name: format-router
description: >-
  Route approved hooks and pillars across formats and platforms based on profile mix, budgets,
  and historical hook scores. Trigger when the user says "route this hook", "which formats
  should we produce", "cross-modal plan", or during campaign planning.
metadata:
  version: "0.1.0"
  phase: "3"
  capability_tier: core
  local_visibility: pack_stage
  latency_class: instant
---

# Format Router

Cross-modal format dispatcher. Given an approved hook and pillar, decide which `(format,
platform)` tuples to produce. This skill does **not** render anything and does **not** spend
credits — it emits a fan-out plan and, when video is selected, hands off to `video-router` to pick
the video lane.

> Resolve the **active profile** (the agent provides it). Do not write under `profiles/<active>/`.
> The only writable state is `content/<active>/plans/`.

## Step 0 — Read inputs

- The approved plan item or hook. Prefer the item's `hook_id`; if absent, resolve the hook from
  `profiles/<active>/knowledge/hooks.toml` via `python -m gtm_core.resolve_knowledge hooks.toml`.
- The hook row from `hooks.toml`: `angle`, `payoff_promise`, `formats`, `max_impressions`,
  `fatigue_window_days`, and the matching `opening_beat` for each declared format.
- `profiles/<active>/knowledge/content-priority.md` (via `resolve_knowledge`) — the target mix of
  text / image / video for this cycle.
- `profiles/<active>/PROFILE.md` — `monthly_tool_budget_usd` and spend so far.
- `content/<active>/ledgers/costs.jsonl` — recent spend by skill/tool.
- `plugin/skills/content-plan/references/retention-rubric.md` Part B for platform-objective fit.
- `content/<active>/models/hook_performance.json` (written by `content-outcomes-sync`), if it
  exists: under `by_hook.<hook_id>` the `funnel_diagnosis.bottleneck_stage` says which stage the hook
  is losing at (Views, then Saves, then Profile Visits, then Shares/Comments; a stage with no
  data is skipped, never read as zero). If the file is absent or the hook has no entry, skip the
  promotion check in Step 3 and say so. Background:
  [`docs/reference/vfx-content-strategies/viral-video-bootcamp-playbook.md`](../../../docs/reference/vfx-content-strategies/viral-video-bootcamp-playbook.md)
  section 8 (the Tournament Method).

Check fatigue before considering a hook:

```bash
uv run python -m gtm_core.hooks fatigued --profile <active> [--product <slug>] --content-root content/<active>
```

If the hook is listed as fatigued, stop and tell the operator it needs revival before re-use.

## Step 1 — Ask the one question (if not already decided)

If the request already names the desired formats/platforms, skip this step and route directly.
Otherwise ask exactly:

> **Given this approved hook and pillar, which formats should we produce?**

Accept explicit answers like "LinkedIn text + carousel" or "Instagram reel only" and map them to
the tuples below.

## Step 2 — Score each declared format

For every format declared in `hook.formats`, prepare the asset text from the matching
`opening_beat` (or a sensible draft for that format) and run the composite scorer:

```bash
uv run python -m gtm_core.hook_score --profile <active> \
  --hook <hook_id> --format <format> --platform <platform> \
  --text <path-to-draft-text> --retention-raw <part_a_score>
```

Record each result: `score`, `band`, `weakest_dim`, `fix`. Treat `band` values as:

| Band | Action |
|---|---|
| `high` | Select for render; preferred if budget allows. |
| `medium` | Select for render if it fits the content mix. |
| `uncertain` | Select only the cheapest format(s) as a test; avoid video unless budget is loose. |
| `low` | Do not select; note the weakest dimension for the operator. |

## Step 3 — Respect constraints and emit the fan-out plan

Map selected formats to platforms and skills:

| Format | Platform | Skill / hand-off | Cost |
|---|---|---|---|
| `linkedin-text` | `linkedin` | `content-studio` | lowest |
| `thread` | `x` | `content-studio` | lowest |
| `single` | `x` | `content-studio` | lowest |
| `carousel` | `linkedin` / `instagram` | `content-studio` → `carousel-visuals` / `carousel-pdf` | medium |
| `infographic` | `linkedin` | `content-studio` → `infographic-data` | medium |
| `infographic-handwritten` | `linkedin` | `content-studio` → `infographic-handwritten` | medium |
| `reel` / `short` | `instagram` / `linkedin` / `youtube` | `video-script` → `video-router` | highest |

Apply these rules in order:

1. **Hook formats affinity.** Never produce a format the hook does not declare.
2. **Fatigue.** A fatigued hook is excluded from auto-rotation.
3. **Content mix.** Bias toward the text/image/video ratio in `content-priority.md`; do not let a
   single hook dominate the cycle.
4. **Budget.** Video is selected only when the hook score is `high` and monthly budget remains;
   otherwise default to the cheapest high-scoring format.
5. **Platform fit.** Use Part B of the retention rubric to avoid pairing a format with a platform
   where the objective fit is poor (e.g. a dense carousel on X).
6. **Promote a resonant winner to a short VFX video (recommend only).** When a hook that is not
   fatigued has `funnel_diagnosis.bottleneck_stage == "resonant_winner"` in `hook_performance.json`
   from its cheaper text or carousel runs, and the monthly budget has room for a `reel` / `short`,
   recommend promoting it to a short-form VFX preset: `vfx-walkby-thesis-reveal` (the thesis line
   as the reveal) or `vfx-symbolic-object-appear` (one object that stands for the hook). List
   and inspect the presets with:

   ```bash
   uv run python -m gtm_core.video_presets list --profile <active>
   ```

   The VFX presets ship with the video tier. Where `gtm_core.video_presets` is not installed (the
   open-source edition), recommend the preset by name and skip the command.

   Keep the hook's Concept and Messaging (the angle and the exact words) and change only the
   Visual pillar, so any lift in the next cycle is attributable to the format. Any other
   `bottleneck_stage` is not a promotion signal: `hook_bottleneck`, `payoff_bottleneck` and
   `authority_bottleneck` point at fixing the hook, so list them under skipped formats instead.
   The promotion still obeys rule 1: if the hook does not declare `reel` or `short`, say that the
   hook needs the format added to `hooks.toml` rather than planning it.

For each selected tuple, write a `ContentItem` to the plan JSON with:

```json
{
  "id": "<uuid>",
  "hook_id": "<hook_id>",
  "format": "<format>",
  "platform": "<platform>",
  "modal_family": "<text|image|video>",
  "status": "planned",
  "brief": { "angle": "...", "hook_direction": "...", "key_points": [...], "tone": "...", "avoid": [...] },
  "hook_score_report": { "score": 72, "band": "medium", "weakest_dim": "...", "fix": "..." }
}
```

`modal_family` is derived from `format` (do not guess): `text` for `linkedin-text`/`thread`/`single`;
`image` for `carousel`/`infographic`/`infographic-handwritten`; `video` for `reel`/`short`/`clip`.

When video is selected, emit the hand-off directive:

> Hand off video item(s) to `video-router` to pick the lane (scripted short-form, repurpose clips,
> restyle, or demo-capture).

## Step 4 — Report

Show the operator:

- Hook id and angle.
- Selected tuples with `format`, `platform`, `modal_family`, and `band`.
- Skipped formats with reason (fatigue, low score, budget, mix).
- Any resonant-winner promotion recommendation: hook id, the preset, and the one pillar to upgrade.
- Total estimated cost if all selected items render.
- The path to the updated plan JSON.

## Guardrails

- **Never guess a format** not declared in `hook.formats`.
- **Never spend credits** from this skill; it plans only.
- **Respect fatigue.** A fatigued hook is not auto-rotated.
- **Default below-threshold** to the cheapest high-scoring format, not rejection, when a viable
  cheaper format exists.
- **Hand off video** to `video-router`; do not pick the video lane yourself.
- Only write under `content/<active>/plans/`. `profiles/<active>/` is read-only.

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
