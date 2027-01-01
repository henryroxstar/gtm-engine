# Diagram style — the README's visual language

Every `.excalidraw` in this folder is authored against this file, and
[`tests/lint/test_diagram_assets.py`](../../tests/lint/test_diagram_assets.py) enforces the two
rules that are mechanically checkable. These are **product** diagrams (the engine itself), so
they deliberately do **not** read a tenant `BRAND.toml` — a tenant palette belongs on tenant
output, never on the repo's own front door.

## The failure this file exists to prevent

Excalidraw stores a text element's `width` as data. `exportToSvg` **centres bound text on its
container and does not re-wrap it**, so a width narrower than the real glyph run spills out of
the shape permanently — and it only shows up in the rendered PNG, never in the JSON.

On 2026-09-22 nine of the twelve labels in `see-it-work-workflows` overflowed this way. Every
width in the file was a hand-typed round number (100, 120, 220) rather than a measured one.

**Size a container from its text. Never type a text width.**

## Rules

| # | Rule | Enforced |
|---|---|---|
| 1 | `fontFamily: 2` (Nunito, sans) for all prose. `fontFamily: 3` is the **code** font and is reserved for code snippets inside a diagram | yes — test fails on family 3 |
| 2 | A bound text's rendered width must fit inside its container | yes — test recomputes it |
| 3 | Three colour roles, listed below. No fourth | review |
| 4 | Render and **look at the PNG** before committing | review |

### Measured metrics

Calibrated in the same headless Chromium the renderer uses:

| Family | Font | Advance |
|---|---|---|
| 2 | Nunito (sans) | ~0.50 em/char mean, 0.833 em/char worst case (`M`) |
| 3 | Comic Shanns (mono) | exactly 0.600 em/char |

The guard test uses **0.60 em/char** for both — a conservative upper bound for family 2, so a
box that passes the test is always at least as wide as the real render.

### Palette — three roles, not nine

| Role | Fill | Stroke | Used for |
|---|---|---|---|
| Structure | `#f8fafc` | `#475569` | every ordinary node |
| Emphasis | `#e2e8f0` | `#0f172a` | the one thing the diagram is arguing about |
| Human gate | `#fef3c7` | `#b45309` | gates — and nothing else |

Text: `#0f172a` titles, `#475569` annotations, `#1e293b` inside a light fill. Frames `#cbd5e1`
dashed, arrows `#94a3b8`.

Amber is the only accent in the system, and it is spent entirely on human gates. That is the
product's whole argument, so it is the one thing a reader's eye should land on. A diagram that
puts amber anywhere else has spent the only emphasis it has.

**Planned, not built:** a node describing something that does not exist yet keeps its normal role
colours, takes `strokeStyle: "dashed"`, and carries a small `planned` annotation in `#475569`. No
fourth colour. A diagram that uses this says so in its legend, because group frames are dashed too.

## Rendering

```bash
cd ~/.claude/skills/excalidraw-diagram/references
uv run python render_excalidraw.py <file>.excalidraw --output <file>.png --scale 2
```

The skill ships this Playwright loop precisely so the author can see the output. The 2026-09-22
overflow shipped because it was not run. Running it is rule 4.

## Current inventory

| File | Argues |
|---|---|
| `gtm-hero-architecture` | one Profile Second Brain fans out across five GTM workflow lanes, and every external effect pauses at an amber human gate (**hand-authored animated SVG**) |
| `gtm-pipeline-flow` | the shape of a run — profile in, gates on the way out |
| `see-it-work-workflows` | three packs; the gate appears only where something leaves |
| `pack-shapes` | a pack is a graph — sequential, batch, and fan-out-and-rejoin on one engine |
| `content-craft-pipeline` | what a draft passes through before a human sees it |
| `three-layers` | tenant configures pack, pack runs on engine, governance stays in the engine |
| `capability-boundary` | publish/send sit outside the model's tool schema |
| `presales-deal-arc` | the pre-sales chain is a graph that forks twice (pre- and post-design), and the commercial proposal sits outside the pack entirely — priced only once scope is confirmed |
| `presales-lint-tiers` | three severities, and only one of them stops the document |
| `presales-best-practice` | the twelve dimensions a design is graded on, and the methods under the rest of it |
| `presales-context` | the tenant corpus converging through a most-specific-wins ladder into one of two modes |
| `presales-control` | what the chain cannot represent, and the decisions that stay the operator's |
| `prospecting-lifecycle` | the machine runs the loop; a person acts at exactly two points before anything leaves. **Hand-authored animated SVG** (SMIL, hidden under reduced motion) — Excalidraw cannot animate, so it has no `.excalidraw` and `test_diagram_assets.py` does not see it; rule 4 is the only check |
| `prospecting-replies` | every kind of reply has one destination, and only a person sends anything back |
| `prospecting-email-anatomy` | facts about them are researched fresh; everything said about you comes from a fact sheet research never writes to |
| `prospecting-learning-loop` | nothing scales until a batch is measured; thin data waits, and the opt-out tripwire refuses the next batch |
| `videogen-lifecycle` | `video-router` routes both idea-first and footage-first requests through explicit amber gates before any credit spend, file egress, or publish (**hand-authored animated SVG**) |
| `videogen-getting-started` | the 3-rung tool and identity setup ladder — Rung 0 runs locally at `$0` external spend, Rung 1 adds one provider per job, and Rung 2 gates likeness cloning behind recorded consent (**hand-authored SVG**) |
| `videogen-lane-types` | side-by-side visual wireframes of the five video output shapes governed by one brand contract (**hand-authored SVG**) |
| `videogen-artefacts` | the three pre-spend and pre-publish artefacts inspected on disk at Gates 1, 1.5, and 2 (**hand-authored SVG**) |

Each one makes a claim the surrounding prose only asserts. A diagram that merely re-labels the
paragraph beside it is noise — the test is whether removing all its text would still leave the
structure meaningful.
