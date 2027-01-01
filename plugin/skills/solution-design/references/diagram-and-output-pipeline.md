# Solution Design — Diagrams, HTML Companion & Output Export

## Step 4 — Produce the diagrams

### Mode A — product-led

Generate Mermaid from the templates in `profiles/<active>/products/<product>/references/diagram-library.md`,
tailored to the account. Always produce diagrams 1–3; add 4–5 when the use case warrants (a policy
gate the customer cares about; a self-hosted/federated deployment). Lead with whichever fits the audience:

1. **Context / current-state** — their existing stack today, and the gap (no agent identity, no
   runtime policy, no cross-boundary trust). Shows what's broken.
2. **Target-state architecture** — the product dropped in as the intercepting proxy, showing the
   product's processing flow and the components wired to their real targets.
3. **Request sequence** — a representative request walked through the processing steps end to end
   (caller → product → target → response), so engineers see exactly what happens per call.
4. **Policy decision** — the allow/deny fork the design turns on (e.g. Analytics-agent **read, scoped**
   vs Author-agent **denied** on the same tool). The single diagram that makes the governance concrete.
5. **Deployment topology** (optional) — where the product runs (managed vs self-hosted), networking,
   and federation hops if the federation pattern applies.

The product's **per-request control steps** (caller-context → identity → policy → injection → proxy)
are **not** a Mermaid diagram — render them as the **check pipeline** (`.gate-pipe`) HTML component
(Step 5), which is more scannable than a linear flowchart and avoids duplicating the
request-sequence diagram.

Keep each diagram readable — one idea per diagram, not everything on one canvas. **Every diagram ships
with a walkthrough:** a one-line "how to read this," then a per-node/per-component line in plain
language. The big target-state diagram especially must not stand alone. In the customer overview,
diagram 1 anchors §2 (The problem — for a simple channel, the `.cstate` component), diagram 2 anchors
§5 (Architecture), and diagram 3 anchors §6 (How it works — as the `.lanes` swimlane when more than
two parties act). Diagram 4 (policy decision) and diagram 5 (deployment) go in the appendix unless
the reader's risk turns on them. Apply the **Mermaid gotchas**
checklist in `profiles/<active>/products/<product>/references/diagram-library.md` before saving (no `;`
in sequence text, quote all flowchart labels). The doc can later go to `build-deck` for polished slides.

### Mode B — bespoke

Produce two Mermaid diagrams:

1. **Context / current-state** — the prospect's manual workflow today, step by step. Highlight where
   time is lost and where the human acts as the connector between systems.
2. **Target-state layer diagram** — the proposed architecture using the bespoke layers, with real
   component names and grounding data sources annotated for each layer box.

Skip gateway-specific diagram types (request sequence through a multi-step processing flow, federation
topology). Every diagram ships with a walkthrough. One idea per diagram.

### Visual rules (both modes)

- **One visual per section** (a short Further reading is exempt; the Exec summary's outcome headline
  is typography, not a visual). A second visual in a section is a sign the section is two sections.
- **Animate only to reveal what the static version cannot** — an order that matters, a state that
  changes. Motion that only fades, dims or rises in is decoration: make it static.
- **Multi-party flows (more than two parties) are a swimlane** (`.lanes`): one column per party, a
  numbered dot per step, one connector through the dots in step order using only horizontal and
  vertical segments, an arrowhead into each next dot, and light alternating lane shading instead of
  per-lane guide lines (guide lines read as piercing the dots).
- **Coverage/traceability tables name the role** (`table.cov`): each cell is a 2–4 word label of
  what that part does for the requirement, never a bare dot. Mark a part only if the requirement
  fails without it — a part that merely *logs* a requirement it does not *meet* is not marked as
  meeting it. Group the columns under separate "technology" and "parties" headers. One amber
  "partial" state, reserved for where a real gap lies, with a note in the row saying what it is.
- **Images fit the column** (`max-width:100%`), and no text inside an exported image is smaller
  than the page's body text at that width. For simple flows prefer the native HTML components,
  sized to the page's type scale, over an exported diagram image; keep exported diagrams for true
  architecture.

### Render them — `diagram-design`, not a client-side script

Once the Mermaid is right, render it. The Mermaid stays the source of truth (keep it beside the
design); the `.md` references the rendered SVG by a relative path (`![…](diagrams/<name>.svg)`) and
`design_render` (Step 6) inlines it into the HTML companion, so the diagram draws in a plain
Markdown viewer, in an email client, and in a PDF — none of which run `mermaid.js` — and in a
companion opened offline or on a network that blocks the Mermaid host.

```
uv run python -m gtm_core.diagrams render \
    --input <diagram.mmd> --out <diagram.svg> --format svg \
    --profile <active> [--product <slug>] \
    --title "<the one-line 'how to read this'>" \
    --desc "<the walkthrough, in one sentence>"
```

Three things this buys that a client-side render does not:

- **Brand tokens, resolved.** Colours and type come from the active profile's `BRAND.toml`
  through `gtm_core.brandkit`, product-over-company per key. Never hardcode a hex in a diagram.
- **`--title` / `--desc` are the accessibility layer, and they are not optional.** They become the
  SVG's `<title>` and `<desc>`. You have already written both — they are the walkthrough this step
  requires — so the diagram carries its own reading instructions even when the surrounding prose
  is lost to a copy-paste.
- **Parsing is decoupled from generation.** The extractor reads the Mermaid; the renderer draws
  from the IR. A label is escaped on the way out, which is what keeps an SVG pasted into an HTML
  report from carrying a payload with it (§R5 — a diagram source can be untrusted input too).

`uv run python -m gtm_core.diagrams extract <file> --json` prints the IR when a diagram renders
in an unexpected shape — read that before editing the Mermaid by guesswork. The diagram-type
references (`type-architecture.md`, `type-sequence.md`, `type-deployment.md`, `type-data-flow.md`)
live in the `diagram-design` skill; invoke it with the Skill tool for anything beyond these five.

---


## Step 6 — Output

Save as **`solution-design-[company]-[YYYY-MM-DD].md`** in the account folder
`content/<active>/accounts/<account-slug>/` (see CLAUDE.md "Per-account outputs"; Mermaid embedded).

**Always also emit a self-contained HTML companion** (`solution-design-[company]-[YYYY-MM-DD].html`)
using `references/html-companion.md` — it draws the components and image diagrams in any browser,
as a polished, readable document. **The `.md` is the single source.** Create the `.html` once from
the template, then after **every** `.md` edit re-render it:

```bash
uv run python -m gtm_core.design_render content/<active>/accounts/<slug>/solution-design-[company]-[YYYY-MM-DD].md
```

It renders the `.md` to HTML inside the companion and inlines relative `.svg`/`.png` images, so the
page opens with **no network access** — on a customer network that blocks public script hosts, or as
an emailed attachment. The one exception is a ```mermaid``` block: it draws only where the page can
reach the Mermaid host and otherwise shows as code, which is why diagrams are rendered to SVG
(Step 4). Markup the page does not allow (scripts, inline `<svg>`, event-handler attributes) is left
out and named in the render's output. Never hand-edit the rendered HTML in the `.html` — the next
render overwrites it, and until then the two disagree. A companion made from the earlier template
(it loads `marked` from a CDN) is refused: re-create it once from the template, then render.

**Three audiences, three files — not one scroll.** One document serving an exec, an architect and
our own deal notes serves none of them. Emit the split by default; do not offer it as an extra:

| File | Audience | Contains |
|---|---|---|
| `solution-design-[company]-[date].md` | the customer's decision-makers (and their regulator) | Exec summary + §1–9, the sibling pointer to the appendix |
| `solution-design-[company]-[date]-appendix.md` | the customer's architects | A1…An, and every caveat the overview leaves out |
| `solution-design-[company]-[date]-internal.md` | **us only — never sent** | the "omit from customer copy" material (A11 in Mode A, A9 in Mode B) |

Each gets its own HTML companion the same way. Two hard rules:

- **A section whose own heading says "omit from customer copy" must not be in the customer file.**
  Writing that phrase means you are writing the internal file — put it there.
- **Never ship a version log.** Solution designs revise **silently**: no changelog, no "v2.3 —
  what changed" section, no revision table. A customer never saw v1, so narrating the path to v2.5
  is pure scroll cost. Version history lives in git.

A reusable, de-branded blank of this structure lives at `references/solution-overview-template.md`
for an SA who wants to draft one by hand.

Tell the colleague both files are saved (note the `.html` is the one to open for diagrams) and **paste
the target-state diagram source inline**. Then offer the relevant hand-offs:

After all prose, only when running under the Telegram cockpit, append `⟦FILE:…⟧` sentinels so the cockpit delivers both files automatically:

```
⟦FILE:/absolute/path/to/content/<active>/accounts/<account-slug>/solution-design-[company]-[YYYY-MM-DD].md⟧
⟦FILE:/absolute/path/to/content/<active>/accounts/<account-slug>/solution-design-[company]-[YYYY-MM-DD].html⟧
```

Use the real resolved absolute paths.
- **Both modes** — `solution-scope-check` for a 2-page buyer worksheet that simplifies this design and
  asks the questions to validate or reshape its scope before build.
- **Mode A** — `build-deck` for slides, the docx skill for a formal Word SAD, `implementation-runbook` for
  setup steps.
- **Mode B** — `build-deck` for a customer-facing deck.

### Step 6b — Definition of Done (two gates; neither of them is "it reads well")

A design is not done because it saved. Run both, in order, and report the results.

**1 · Lint — deterministic, runs everywhere, including headless.**

```
uv run python -m gtm_core.design_lint \
    content/<active>/accounts/<slug>/solution-design-[company]-[YYYY-MM-DD].md \
    content/<active>/accounts/<slug>/solution-design-[company]-[YYYY-MM-DD]-appendix.md \
    content/<active>/accounts/<slug>/solution-design-[company]-[YYYY-MM-DD]-internal.md
```

Pass all three cuts — the linter knows the split and holds each file to what that file is for
(an appendix is not missing the executive summary it never had; the sibling pointer tells it
where the overview's appendix-resident coverage lives). Then confirm each HTML companion matches
its `.md`:

```bash
uv run python -m gtm_core.design_render content/<active>/accounts/<slug>/solution-design-[company]-[YYYY-MM-DD].md --check
```

What each tier asks: **SD1** the three-tier read is present and in order · **SD2** every coverage
dimension has a section that answers it · **SD4** a glossary
exists · **SD12** a stated count matches the list it
introduces · **SD13** every diagram ships with a walkthrough.

**Three severities, and the third one is not for you to clear.** Errors block delivery. Warnings do
not, but they are graded — read them, then either fix or say why not; a rule that is genuinely wrong
about one document can be suppressed with `<!-- lint-ok SD4: reason -->` in the section it fires on
(a document-level finding may be suppressed from anywhere in the file), and naming the tier **and
the reason** is the price of the exemption — a bare suppression is not one.

Judgement calls, printed under their own heading and marked `~`, are the claim checks: **SD6** a
capability matrix row that leaves its own Status column blank · **SD7** a design-target written in
the present tense while the matrix labels it ahead of the build · **SD8** a claim that writes to
something the design's own Constraints section froze · **SD9** one action attributed both to the
operator and to the principal (Step 2's "#1 review finding", made executable).

Do not suppress these and do not try: there is no `lint-ok SD6`, `--strict` does not promote them,
and they never block. **Report them to the operator verbatim, as their own list, and let them
decide.** All four reason about what the design claims rather than how it is shaped, and on a claim
the operator is the more current source — a capability that was Design-target when these patterns
were written may have shipped since, and a beta constraint may have lifted. A linter comment inside
a document the customer reads, recording that our tooling is out of date, is the wrong artefact;
the report is where that disagreement belongs.

The run also prints a **coverage line** — how many of the eleven dimensions the document answers,
and which it does not. Nothing there is necessarily wrong. It is printed every time because
coverage is the one thing a reader cannot see by scrolling: a design reads complete right up until
the architect asks the question it never answered. `--dimensions` prints the whole taxonomy with
the question each one asks.

**2 · The reader pass, the sweep and the SA-review self-check** — below. Judgement, not
mechanism; the linter cannot ask any of them.

### Before delivering — reader pass, sweep, SA-review self-check

This runs on every draft, first cut and revision alike. On a revision, deliver the current design and
nothing else — the version-log rule in Step 6 above is the whole of the policy.

**Reader pass.** Read the customer overview once as each reader type from intake question 1 (e.g.
regulator, business owner, compliance, IT & security) and list the questions each would ask. Answer
each in the overview from the requirements or the design, or route it to the appendix / internal
file — never leave it for the meeting.

**Sweep after any change of design position.** A routing, ownership or scope decision appears in
several places at once. When one changes, grep the `.md`, the diagrams' source text (Mermaid and
SVG labels), the swimlane, the coverage table and the FAQ for every place the old claim appears,
update all of them, then re-render. A change applied in one place is a contradiction the reader
finds before you do.

**Before delivering, run the SA-review self-check** — the questions a demanding solution architect will
ask. Fix anything that fails *before* the doc goes out:
- **Attribution:** for each action (issue / verify / disclose / call), *whose identity* is on the record
  — the operator's or the named principal's? Is that consistent everywhere?
- **Issuer/verifier identity:** whose DID signs each VC? whose DID does the holder see on the consent
  screen? Are both grounded, not assumed?
- **Reachability:** for every agent→agent or cross-tenant hop, is the transport named and consistent with
  one-gateway-per-project (app-mediated vs federation)?
- **System of record:** does every disclosure/output name the system that holds it and who owns it?
- **Enforced vs Design-target:** is every capability tagged in the appendix, and is nothing
  Design-target shown as live on the customer page?
- **Internal consistency:** does any body claim contradict a beta constraint or assumption you documented?
- **Open vs decided:** is every genuinely-open item in the appendix (A2) or the internal file, not
  silently designed around and not on the customer page?

