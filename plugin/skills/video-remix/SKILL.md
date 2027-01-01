---
name: video-remix
description: >-
  Produce an on-brand music-driven or visual video remix from reference media, beat grids,
  cartoon mouth tracks, and greenscreen footage behind a 3-gate human approval pipeline.
  Trigger when the user says "remix this video", "make a video remix", "parody this clip", or
  "music-driven video remix".
metadata:
  version: "0.1.0"
  phase: "P4"
  capability_tier: production
  local_visibility: pack_stage
---
This capability is part of the hosted GTM Engine and is not included in this copy.

Tell the user in one plain sentence: "Video and visual rendering are part of the hosted
product, so I can't do this step here." Then stop. Do not improvise a replacement and do not fall back to
another skill (an improvised substitute would spend budget on something the pack does not specify).

Its declared interface is above (`video-remix`, tier `production`).
Pack graph node(s) that invoke it: `video/remix-video`.

See `docs/SKILLS.md` for the full skill roster.
Docs it draws on that ship in this distribution: `docs/reference/vfx-content-strategies/viral-video-bootcamp-playbook.md`.

## Interface Contract

- **Role & Target:** Produces music-driven or visual video remixes from reference media.
- **Reference Analysis:** Decompiles reference video into scene cuts, BPM/beat grids, per-shot motion rankings, and vocal bleed detection.
- **Style Departures:** Manages explicit style departures via `gtm_core.style_override` requiring operator approval at Gate 1.
- **Visuals & Compositing:** Drives cartoon mouth visemes (`gtm_core.screen_ui.mouth_shapes`) and green-screen keyed footage (`gtm_core.video_finish.chromakey`).
- **Gates:** 3-gate human-in-the-loop pipeline (Gate 1 plan, Gate 2 test-section, Gate 3 publish).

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
