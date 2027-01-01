# GTM Engine

<p align="center">
  <strong>Language:</strong>
  <strong>English</strong> |
  <a href="README.zh-CN.md">简体中文</a> |
  <a href="README.ja.md">日本語</a> |
  <a href="README.es.md">Español</a> |
  <a href="README.de.md">Deutsch</a> |
  <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/henryroxstar/gtm-engine/stargazers"><img src="https://img.shields.io/github/stars/henryroxstar/gtm-engine?style=flat&label=Stars" alt="Stars" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache 2.0" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.12+-3776AB.svg" alt="Python 3.12+" /></a>
  <a href="https://docs.anthropic.com/en/api/agent-sdk/overview"><img src="https://img.shields.io/badge/built%20with-Claude%20Agent%20SDK-d97757.svg" alt="Built with Claude Agent SDK" /></a>
  <a href="#why-its-built-this-way"><img src="https://img.shields.io/badge/human%20gates-non--bypassable-2ea44f.svg" alt="Human Gates" /></a>
</p>

![One Second Brain, five GTM workflow lanes, and non-bypassable amber human gates](docs/assets/gtm-hero-architecture.svg)

*The open-source Go-To-Market agent harness for B2B software startups. Built to 10x early-stage startups across their sales, pre-sales, and field-marketing activities.*

> **Operator & Integration Guides:**
> - **Founder / Seller (no terminal):** [`END-USER-ONBOARDING.md`](END-USER-ONBOARDING.md) + [`Sales FAQ`](docs/onboarding/SALES-FAQ.md)
> - **Running Outbound:** [`PROSPECTING.md`](PROSPECTING.md) — signal scoring, status words, reply handling, and which calls are yours
> - **Running Pre-Sales / SA:** [`PRESALES.md`](PRESALES.md) — technical discovery, architecture SADs, POCs, value cases, and security DDQs
> - **Self-Hosting:** [`docs/DEPLOY.md`](docs/DEPLOY.md) (24/7 Telegram agent)

<p align="center">
  <img src="docs/assets/hero-demo.gif" alt="GTM Engine Demo" width="750" />
</p>
<p align="center"><em>From your website to a first drafted output — you approve every reach</em></p>

### You're the founder. You're also the entire GTM team.

You close the deals, and you build the pipeline that feeds them. You carry the customer's voice back
to the product. You pitch a product whose docs went stale two sprints ago. And every week the market
moves, so you test new messaging and ship new content.

That's five jobs. You have a laptop, your AI workspace, and this week.

**GTM Engine runs those five jobs with you.** Prospecting, call prep, account plans, decks, market
scans, short-form video, and on-brand content — each started from one sentence, written in your voice,
from your real company knowledge.

**And it can't overreach.** Nothing sends or publishes until you approve the exact words. Each
company's data stays in its own profile. On the server and the API, send and publish tools are
denied in code; in the desktop app, every outside action asks you first and the shipped settings
deny the send tools outright. ([How and why](#why-its-built-this-way).)

### Why GTM Engine? (The Architectural Contrast)

| Capability | Black-Box "AI SDR" Platforms | Raw Prompts (ChatGPT / Claude) | Generic Agent Frameworks | **GTM Engine** |
|---|---|---|---|---|
| **Cost** | Per-seat / per-contact SaaS tax | Your AI plan (manual copy-paste) | Token spend + hosting fees | **Your existing AI plan** + optional metered providers capped *before* every call |
| **Outbound Safety** | Auto-sends cold emails (domain risk) | Manual copy-paste | Broad tool permissions | **Non-bypassable human gates** + repeat-safe dispatch intents (cannot auto-send) |
| **Company Context** | Rigid website scraping | Re-pasting context every chat | Custom vector DB plumbing | **Profile Second Brain** — onboard once (`"set me up"`), verified `claims.toml`/`proof.toml`, multi-product overlays |
| **Content & Video Craft** | Merge-field templates (`Hi {first_name}`) | Default model voice & AI tells | Whatever your prompt remembers | **Enforced by hard linters** — 10 hook archetypes, anti-AI prose gate, platform format gate, video clarity & Article 50 checks |
| **Workflow Breadth** | Cold email only | Plain text only | DIY graph coding | **13 packs (37 graphs, 90 skills)** across prospecting, content, video, decks, and pre-sales |
| **Visuals & Motion** | Diffusion slop (garbled text, off-brand colors) | None | Generic image APIs | **BrandKit + CVE + HTML Motion** — deterministic Playwright cards, SVG diagrams, and HyperFrames motion scenes |
| **Data Privacy** | Held in vendor's cloud | Pasted into chat history | Varies | **Local files, gitignored** (or workspace-isolated RLS in backend mode) |

Four architectural guarantees make that table hold in practice:

- **A Second Brain that never hallucinates a product claim:** Say `"set me up"` and point it at your website; it drafts your company profile, ICP, personas, voice, and competitors. Product claims in `claims.toml` and figures in `proof.toml` are marked *verified*, *conditional*, or *roadmap* so a draft cannot overstate. Multi-product companies isolate per-product positioning under `products/<slug>/`, and `"learn from this doc"` ([`learn`](plugin/skills/learn/SKILL.md)) stages diffs from new decks or transcripts for your approval before anything touches live knowledge.
- **Deterministic BrandKit across cards, diagrams, and video:** Your `BRAND.toml` `[design_system]` tokens (`gtm_core.brandkit check`) compile once across the **Composable Visual Engine** (`gtm_core.visuals` — offline Playwright rasterization for crisp battlecards, scorecards, and data infographics), publication-grade SVG schematics (`diagram-design`), and headless HTML/HyperFrames motion scenes (`screen_ui`).
- **Hard quality gates before human review:** Outbound leads pass **3D signal quality scoring** (recency, fit, virality) and a hard CxO triage gate (`account_integrity`); social copy passes an **anti-AI prose linter** and **per-platform format linter**; video scripts pass stranger-clarity, motion-share, and EU AI Act Article 50 disclosure gates([detail](#content-craft--what-makes-the-output-land)).

### Quickstart

```bash
# 1. Clone the repository
git clone https://github.com/henryroxstar/gtm-engine.git && cd gtm-engine

# 2. Open this folder in your AI workspace (Claude Desktop, Google Antigravity, Cursor, or Codex)

# 3. Type in chat:
"set me up — here's our site: yourcompany.com"
```
*No Docker, no background servers, and no API keys for your first output. The setup run takes about
two minutes; reviewing the profile it drafts is the longer part. Sendable outreach additionally
needs a data enrichment tool (RocketReach, Vibe Prospecting, or Apollo) — see [Tools & keys](#tools--keys).*

---

## See it work

No install command, no config file to fill out first. You open the folder and type one sentence.
Watch what a Monday-morning "I should really post something" turns into:

![Three workflows, one rule: a pack pauses only where something would leave the system](docs/assets/see-it-work-workflows.png)

Sixty seconds ago you had a blank feed and a nagging to-do. Now you have a post that sounds like you
wrote it on a good day, backed by real research, and you signed off on every word before it left your
machine.

Here's the part that compounds: these aren't isolated tricks. The dossier you generate becomes the
context for the email. Your industry and regulatory knowledge feed both. The signal that sparked a
post also times a prospect's outreach, and `outcomes-sync` feeds real reply and engagement results
back into the next batch.

**Five jobs. One person. A sentence at a time.**

---

## Start here

## Two ways to run and integrate

One shared core engine (`gtm_core`), two integration surfaces. **Pick the one that matches your role — do not mix them.** Most people want **Mode 1** and can skip the rest of this table.

| Mode | Who it's for | How you run it | Guide & time | What NOT to do |
|---|---|---|---|---|
| **1 · Chat mode** *(default, zero infrastructure)* | **Founders, sellers & marketers** driving from chat | Open this folder in **Claude Desktop**, **Google Antigravity**, **Cursor**, or **Codex** → say `"set me up"`. Every skill runs locally against your profile | **Non-technical:** [`END-USER-ONBOARDING.md`](END-USER-ONBOARDING.md) + [Sales FAQ](docs/onboarding/SALES-FAQ.md) *(30 min)*<br>**Technical:** [Getting started](#getting-started-chat-mode) *(10 min)* | **Do not** start Docker or deploy a VPS. Chat mode needs zero servers |
| **2 · Self-hosted agent** | **Teams wanting 24/7 unattended runs** on a schedule or signal | The **Claude Agent SDK** runtime on your VPS, executing active packs and pausing at human gates in Telegram | [`docs/DEPLOY.md`](docs/DEPLOY.md) *(20 min)* | **Do not** expect ad hoc IDE chat here; it runs unattended behind Telegram gates |

### Workspace & harness support

| Workspace / Harness | Support Level | How skills load | Notes |
|---|---|---|---|
| **Claude Desktop / Code** | Native | Plugin (`plugin/`) | Full support for every skill, MCP, and interactive gate |
| **Google Antigravity** | Native | Auto-discovered via `.agents/` | Multi-agent workflows, native `run_command` and file tools |
| **Cursor / Codex** | Supported | `.agents/AGENTS.md` + `.cursor/` rules | Interactive chat mode; skills invoke via prompt conventions |
| **Headless VPS (Agent SDK)** | Dedicated Runtime | Containerized agent loop | 24/7 autonomous graph execution behind Telegram human gates |

<details>
<summary><strong>The questions everyone asks first (cost, safety, infrastructure, data privacy)</strong></summary>

| Question | Answer |
|---|---|
| **What do I need?** | An active AI workspace (Claude Desktop, Google Antigravity, Cursor, or Codex). Every external tool is optional and falls back to keyless web search |
| **What will it cost me?** | Nothing beyond your existing workspace plan until *you* connect a metered data provider. You set a monthly and per-run cap during setup, and every paid call is checked against it **before** it runs |
| **Can it email or post without me?** | No — and not as a setting you could flip. On the server, send tools are denied in code. In the desktop app, every outside action asks you first and send tools are denied in settings; a human approves the exact bytes. [Why it's built this way](#why-its-built-this-way) |
| **Do I need Docker or background servers?** | No. In Chat mode (Mode 1), you need zero infrastructure — no Docker, no databases, no servers. Local services are only for developers building client apps against the REST API |
| **Do I re-explain my company every time?** | No. You onboard once (`"set me up"`, pointed at your website) and every skill reads that profile from then on |
| **What can it actually do?** | [What it does out of the box](#what-it-does-out-of-the-box) for the workflows, [`docs/SKILLS.md`](docs/SKILLS.md) for the generated, always-current list of every skill |
| **Where does my data live?** | On your machine, in your profile. Runtime state is gitignored and never leaves except through a gate you approve |

</details>

**Contents** — [See it work](#see-it-work) · [Start here](#start-here) ·
[Getting started](#getting-started-chat-mode) · [Workspace support](#workspace--harness-support) ·
[What it does out of the box](#what-it-does-out-of-the-box) ·
[GTM skill suite](#gtm-skill-suite-90-skills--all-profile-driven) ·
[Content craft](#content-craft--what-makes-the-output-land) ·
[Tools & keys](#tools--keys) ·
[Profiles](#profiles-multi-company) ·
[How it works](#how-it-works) · [Repo layout](#repo-layout) ·
[Self-hosting](#self-hosting--publishing-advanced-mode) · [Development](#development)

---

## Getting started (Chat mode)

**Prerequisites:** Python 3.12+ and [`uv`](https://docs.astral.sh/uv/). In Chat mode the agent installs
these for you in Step 1 — you don't run anything by hand.

**See onboarding work first** — the `"set me up"` run itself takes about two minutes, mostly the
engine doing the reading. Budget longer end to end: gathering the decks, case studies, and sample
posts you hand it afterwards is what makes the profile good, and that part is on you.

```
You:     "set me up" — here's our site: [yourcompany.com]

Engine:  reads your site and drafts your whole profile — company, ICP & personas,
         voice, competitors, content pillars, products, brand
      →  asks only the handful of things a website can't tell it (budget cap, which
         markets are in focus, sender identity for outreach)
      →  stages the full bundle for you to review — nothing goes live until you say
         so — then promotes it and proves it with a real first output.

From then on, every skill inherits that one profile — you never re-explain your company:
  · "find prospects"        already knows your ICP and scores against it
  · "draft my post"         writes in your voice, off your content pillars
  · "prep me for my call"   pulls your personas and matched proof stories
  · "run the VoC brief"     maps the field back to your Pain → Claim → Gain
```

You hand it your website once; brand, ICP, and voice flow from there into every run — so you're
never pasting your company into a fresh prompt again. The steps below are the same flow, in detail.

**Step 1 — Bootstrap the engine and your profile.**
Say `"set me up"`. The `setup` skill runs `bash scripts/bootstrap.sh` (installs `uv` if missing →
`uv sync` → environment self-check), then interviews you and scaffolds your company profile from the
`_template` bundle. *(Manual equivalent: `bash scripts/bootstrap.sh` — on Windows,
`powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1`, which additionally probes that a
real interpreter is reachable rather than the Store-alias stub that shadows it on PATH.)* Onboarding through a different
surface (self-hosted Telegram, or the API)? See
[`docs/onboarding-surfaces.md`](docs/onboarding-surfaces.md) for what's identical and what differs.

**Step 2 — Configure your tools and keys (required for sendable outbound; optional otherwise).**
`"set me up"` scaffolds your profile but it **does not add your API keys for you** — that's a manual
step, and it's where most of the value comes from. Every skill runs without keys; a data
enrichment tool is what turns a scored prospect list into one you can send to. Decide which tools your work needs (see
[Tools & keys](#tools--keys) for what each one powers and why), then connect them:

- **Metered data connectors** (Vibe Prospecting, RocketReach, Apollo) — connect the OAuth connector or
  set the key when `setup` prompts you. These unlock real ICP discovery and *verified* contact
  email/phone; without them, prospecting falls back to unverified public web search.
- **Environment-variable keys** (`FIRECRAWL_API_KEY`, `DEEPSEEK_API_KEY`, and `ANTHROPIC_API_KEY`
  *only* if you'll run the pipeline programmatically) — copy `.env.example` → `.env` and fill in the
  ones you want. The repo config references only placeholders; **no key is ever written into it.**
- **Set your budget caps.** `setup` records a monthly and per-run cap so a metered tool can never
  quietly overspend — every paid call is checked against the cap *before* it runs.

#### Check what is set up

Three read-only checks, each answering one question:

```bash
uv run python -m gtm_core.check_env                           # which keys are set, and what each unlocks
uv run python -m gtm_core.profile status                      # which profile is active
uv run python -m gtm_core.budget_status --profile <you>       # your monthly cap and what is spent
```

`check_env` reads environment variables only, grouped in three tiers: the brain (satisfied
automatically when you are signed in through the Claude app), the optional content and research
keys, and self-hosting. It does not probe OAuth connectors. For those, say *"check my prospecting
connectors before we spend anything"*, which tests each provider live before a run spends.

**Step 3 — Use the skills.**
`"run my prospecting"` · `"prep me for my call with [company]"` · `"run a market scan"` ·
`"build an account plan for [company]"` · `"run the content radar"` ·
`"draft my LinkedIn post about [topic]"`.

> **Running outbound?** [`PROSPECTING.md`](PROSPECTING.md) is the operator's guide to that motion —
> what the words mean, which decisions are yours, and the plain-English phrase for every command.
> It also lists the profile files prospecting reads, three of which ship deliberately inert.

> **What works with just your workspace plan:** every skill runs on your existing workspace subscription alone (Chat /
> workspace auth — no external API keys needed). Every external tool is *optional with a keyless fallback*,
> but Step 2 is what turns "runs" into "runs well" — connect the tools your skills actually depend on.

---

## What it does out of the box

**13 packs ship in-repo, spanning 39 workflow variants** — each a wired **workflow graph** on the
same unmodified engine. A pack is just which skills run, in what order, under which gates. All
skills are shared, so a pack composes existing skills rather than owning them.

![A pack is a graph, not a pipeline: sequential, batch, and fan-out-and-rejoin shapes on one engine](docs/assets/pack-shapes.png)

**A pack pauses only where your decision matters:** to commit a direction before work is spent
(approve the plan), to protect an expensive step (sign off frames before a video renders), or to
stop something leaving the system (a post, a reply, contacts loaded into your sender). One pause is
the norm and two the exception; a review that would only re-read finished work waits for the next
pause that guards something.

| Pack | For | Variants | External gate |
|---|---|---|---|
| **[Planning](#planning)** | Set your GTM direction before you execute | 4 | — documents only |
| **[Marketing](#marketing)** | Turn a real "why now" signal into on-brand written content | 3 | Gate 1 + Gate 2 |
| **[Video](#video)** | The same signal, as short-form **video** | 8 | Gate 1 + Gate 2 (+ storyboard / capture / test-section gate) |
| **[Prospecting](#prospecting)** | Reach the right prospect, at the right time, with the right message | 3 | staged paused — you activate (research variant docs only; `source-capture` is operator-only) |
| **[Solution architecture](#solution-architecture)** | Use case → technical solution (pre-sales / SA) | 1 | — documents only |
| **Engagement** | Show up where buyers already are: `call-prep`, LinkedIn + Reddit replies (gated), community listening | 4 | reply variants gated |
| **Inbound** | A reply landed — `inbound-triage` classifies it and drafts a response behind the same human gate. A second variant handles the other kind of reply: someone asking to be left alone | 2 | gated draft, never auto-sends |
| **Knowledge refresh** | Re-reads your corpus and flags stale topics | 1 | — stages diffs for approval |
| **Product intake** | Builds a new product's knowledge files from a page or pasted text — staged for you to approve, never made live by the run | 1 | — stages files only |
| **Profile deepen** | Deepens one product's starter profile with outside-in research | 1 | — stages candidates for approval |
| **Market intelligence** | Continuous competitor/regulatory signals and weekly internal positioning read | 1 | — documents only |
| **Outcomes loop** | Feeds real results (replies, engagement) back so the next run is scored against what actually worked | 2 | — reads and records only |
| **Headless content** | Autonomous end-to-end content production across scan, plan, studio, and publish behind async signal queues | 1 | Gate 2 publish |


<details>
<summary><strong>Per-pack detail — deliverables, flow, and every gate</strong></summary>

### Planning

| **Planning** | Set your GTM direction before you execute |
|---|---|
| **Deliverables** | **Quarterly GTM plan** (market focus, ICP weighting, targets) · **annual territory, capacity & quota plan** (`annual-territory-plan`, backed by `gtm_core.gtm_capacity`) · **strategic account plan** (buying-committee map, entry strategy, matched proof stories, a 5-step action plan with owners + dates) · **event planning** (weekly scan of conferences/meetups in your category, filtered by geography, per-event cost checked against your **travel policy**) · **product launch** (`launch-plan`) · **B2B offer design** (`offer`) |
| **Shape** | Batch — three independent nodes run side by side, no forced order between them |
| **Output & gates** | Documents / spreadsheets only. No external gate; nothing is published or sent. Travel policy is optional: event planning runs fine without one, it just skips the cost check |

### Marketing

| **Marketing** | Turn a real "why now" signal into on-brand content |
|---|---|
| **Channels** | LinkedIn post · long-form blog · X thread · podcast · builder-in-public update · customer case study · SEO & AI visibility audit · conversion web copy & CRO · competitor comparison page · B2B creator & newsletter partnerships |
| **Formats** | The studio step picks the asset per run: plain text, carousel, data infographic, or handwritten-style infographic. One workflow covers many formats |
| **Flow** | Content pipeline: radar → plan → research → studio → publish (sequential; the blog variant fans research out into evidence + competitive, then rejoins). Inbound & growth variants (document-only, `gate = false`): `seo-aeo-audit` (`crawl-seo` + `crawl-aeo` → `synthesize`), `web-copy-sprint` (`draft` → `cro-review`), `comparison-page` (`draft`), and `creator-partnerships` (`plan`) |
| **Output & gates** | The finished post or article. **Both gates apply**: you approve the plan (Gate 1), then the exact bytes before anything publishes (Gate 2) |

### Video

| **Video** | The same "why now" signal, rendered as short-form video |
|---|---|
| **Variants** | `short-form-video` (fully generated) · `presenter-video` (a disclosed synthetic presenter) · `live-action-video` (your own footage) · `repurpose-clips` and `restyle-shorts` (from existing video) · `demo-clips` (screen capture of your product) · `cross-modal-campaign` (one signal → text + image + video in a single fan-out) · `remix-video` (owned/licensed reference remix with exact beat cuts) |
| **Flow** | Generated lanes: radar → plan → **brief** → **script** → **storyboard** → render → finish → score → publish. Render fans out (vertical + feed cuts, or presenter + inserts) and rejoins at `finish` (where `screen_ui` beats can also build deterministic HTML/HyperFrames motion scenes directly from `BRAND.toml` tokens at zero diffusion cost, validated by `gtm_core.video_craft`). The **brief** settles the pre-spend decisions under the plan approval and adds no gate of its own: the cover, the structure, what stays constant across shots, whether a carousel would say it cheaper. Footage lanes skip the render half — `live-action-video` runs radar → plan → brief → script → **capture** → score → publish. `cross-modal-campaign` is the widest fan-out: radar → plan → **format-plan** → **text-studio** + **image-studio** + video-script in parallel → publish, so one signal becomes a post, an image and a video from a single approval rather than three runs. Remix lane (`remix-video`): **decompile** (exact cuts & beats) → plan → script → **cast-assets** → **test-section** (15s vertical slice gate) → render → finish → publish |
| **Extra gates** | Beyond the two permanent gates, a generated lane adds a **storyboard** approval — you sign off the frames before anything renders, because rendering is the expensive part, and the gate ships a free **animatic**, those same frames held for each shot's real duration with the voice-over over the top, so you judge pacing rather than pictures. A footage lane has no storyboard at all: its extra approval is the **capture** gate, where you approve the exact source file before anything is uploaded |
| **Disclosure** | Any render using a trained likeness or cloned voice must carry your configured disclosure line, checked at staging **and** re-checked independently at the publish gate. A tenant that never configured one fails closed — this is EU AI Act Article 50, not house style |
| **Output & gates** | A finished, captioned, scored cut. **Both gates apply**, plus the lane's extra gate — storyboard on a generated lane, capture on a footage lane |

### Prospecting

| **Prospecting** | Reach the right prospect, at the right time, with the right message |
|---|---|
| **Operator guide** | [`PROSPECTING.md`](PROSPECTING.md) — a sample email, what the status report says, which decisions are yours, and what is not live yet |
| **What it does** | Sources, enriches, and scores leads so your outreach lands where it should. Every account scored against **your** ideal customer profile, not a generic list — combining 3D signal quality scoring (`gtm_core.signal_quality`: authority × recency × specificity) with hard CxO gating (`gtm_core.prospecting.account_integrity`) so only verified decision-makers with deliverable emails and cited public URLs reach `kept.csv` |
| **Flow** | prospect → dossier → outreach → email-quality → **sequence (gated)** → **sequence-enroll** — one approval: you review the finished emails and the lead list together before anything reaches your sender. `sequence` drafts the enrolment plan and stops; `sequence-enroll` is the node that actually pushes the leads, and the agent never runs it — a Python-only dispatcher does, after you approve, because enrolling leads sends prospect details to a third-party processor. One more variant, `source-capture`, is operator-only: a single `capture` node that fetches the source pages a pre-written manifest lists and nothing else. It is absent from the pack catalog and refused by the backend, and is run with `python -m agent.source_capture` |
| **Data sources** | **Vibe Prospecting** — discovery, firmographics, company-level buyer-intent. **RocketReach** — verified contact email/phone, news & hiring triggers, job-change timing. **Apollo** — last-resort contact backstop (email only), company buying-intent, job-posting signals. Fused into a "why now" heat signal. Free web search is the fallback when none are connected |
| **Output** | Scored brief · contact-ready outreach packs · HubSpot-ready CSV. Email drafts follow best-practice sequence structure (a real signal as the hook, a matched case study, one clear ask) and cite only public signals — intent times the touch, it never appears in the copy |
| **After a reply lands** | The `inbound` pack reads it (read-only), classifies intent (P0–P3), and drafts a reply behind the same human gate. Nothing auto-sends |
| **If they ask to be left alone** | A clear typed "stop" is added to your sender's Do Not Contact list automatically, with no model involved; anything less clear goes through the `optout-suppress` variant, which waits for your approval. Both are **add-only** — no removal effect exists, and none may be added, because nothing here may un-suppress a person who asked to be left alone |
| **Scheduling** | Bring-your-own Calendly: paste your booking link and drafts propose a time, the prospect books themselves. Optional CRM sync is your own Calendly upgrade, not a credential this system holds |
| **Output & gates** | The sequence is staged **PAUSED** in your sender. There is no resume tool on the connector — a human activates it |

### Solution architecture

| **Solution architecture** | Use case → technical solution (for pre-sales / SA) |
|---|---|
| **What it does** | Turns a use case into a technical solution, either mapped onto your flagship product (product-led) or synthesised as a bespoke custom build |
| **Flow** | discovery question bank → a pre-design scope check → a fan-out into the demo narrative and the solution design, which itself fans out post-design into a second scope check, the setup runbook, and the deck |
| **Under the hood** | Profiles the account's stack, produces brand-token architecture diagrams and a design doc that is lint-gated before it is delivered, and hands off to the deck, the runbook, or the Word skills. Alongside the chain: a commercial proposal (the AE's step, priced only after scope is confirmed), a security questionnaire answered only from the evidence pack, a quantified value case, a time-boxed POC plan, and a competitor battlecard |
| **Output & gates** | Documents only. No external gate; nothing is published |

> **Running pre-sales?** [`PRESALES.md`](PRESALES.md) is the operator's guide to that motion — what the words mean, which decisions are yours, and what each refusal tells you.


</details>

---

## GTM skill suite (90 skills — all profile-driven)

Every skill is **company and product agnostic** — brand, voice, ICP, markets, and product all load
from the active profile bundle. Zero hardcoded company strings (CI-gated by `debrand_check.sh`).

### What are you doing today? (Quick start)

Start with your immediate task rather than memorizing the catalog:

| What you want to do | What to say in chat | Primary skills | Deliverable / Output |
|---|---|---|---|
| **Find ICP accounts & buyers** | `"find prospects in [market/vertical]"` | `prospect`, `draft-outreach` | Scored brief, HubSpot CSV, verified contact emails |
| **Prep for a high-stakes call** | `"prep me for my call with [company]"` | `call-prep`, `account-dossier` | 5-min briefing doc, SPIN discovery questions, matched case study |
| **Post something timely on LinkedIn** | `"draft my LinkedIn post about [news/topic]"` | `content-radar`, `content-studio` | 3 hook archetypes (Gate 1) → on-brand copy (Gate 2) |
| **Make a short-form video or product film** | `"make a video about [topic]"` / `"clip my video"` | `video-router`, `creator-brief`, `video-storyboard` | Routed video lane (generated, presenter, live-action, or clip) with storyboard preview gate |
| **Build a carousel or infographic** | `"make a carousel about [topic]"` / `"make a data infographic"` | `carousel-pdf`, `carousel-visuals`, `infographic-data`, `infographic-handwritten` | Portrait PDF/PNG slide deck or editorial infographic with captions (deterministic visual cards via CVE) |
| **Engage on Reddit or LinkedIn** | `"reply to this post: [URL]"` | `linkedin-reply`, `reddit-reply` | Value-first, non-promotional response staged for review |
| **Design an enterprise solution** | `"design the solution for [company]"` | `solution-discovery`, `solution-design` | Architecture SAD doc, problem → target diagrams, lint-gated before delivery |
| **Answer a security questionnaire** | `"answer this security questionnaire"` | `security-review` | Answers drawn only from your evidence pack — anything unbacked is refused with a named owner |
| **Quantify and prove the deal** | `"build the value case for [company]"` / `"plan a POC"` | `value-case`, `poc-plan`, `demo-narrative` | Baseline → modelled delta with an assumption register, a time-boxed POC with named verifiers, and a demo flow |
| **Compete honestly** | `"battlecard for [competitor]"` | `battlecard` | Where they win, where we win, the trap questions, and 1-page PDF/PNG visual cards via CVE |
| **Design architecture diagrams** | `"design an architecture diagram for [product]"` | `diagram-design` | Publication-ready SVG/Mermaid diagrams and companion specs |
| **Audit SEO & research keywords** | `"audit our SEO for [domain]"` | `seo-audit`, `seo-keyword-research` | Technical SEO audit, keyword clusters, competitor analysis |
| **Govern sales pipeline & hygiene** | `"check CRM hygiene"` / `"review team pipeline"` | `crm-hygiene-check`, `team-pipeline` | **Needs a CRM connector, which this repo does not ship** — the skills preflight the category and refuse by name rather than reporting over nothing (`python -m gtm_core.connector_categories crm`) |
| **Build a strategic account plan** | `"build an account plan for [company]"` | `account-plan` | Buying influence map, MEDDPICC scorecard, 5-step action plan |
| **Deepen & upgrade a starter profile** | `"deepen my profile"` | `profile-deepen`, `learn` | Readiness audit (`profile_readiness`), Wave 1–5 outside-in research, staged diffs (`promote --all`) |
| **Intake new company/product material** | `"learn from my new material"` | `learn` (`--product <slug>`) | Diff-gated knowledge updates + recompiled `claims.toml` / `proof.toml` / `angles.toml` |
| **Check status, capabilities & spend** | `"where do I stand"` · `"what can you help me with"` · `"what's my budget"` | `status`, `capabilities`, `budget`, `check_env` | Plain-English list status, connected tools, and current-month spend vs. cap |

> The full, always-current inventory is generated at [`docs/SKILLS.md`](docs/SKILLS.md) (one row per skill; CI fails if it drifts).

<details>
<summary><strong>Every skill, by category</strong></summary>

| Category | Skills |
|---|---|
| **Prospecting** ([operator guide](PROSPECTING.md)) | `prospect`, `market-scan`, `events-tracker`, `draft-outreach`, `email-sequence`, `email-quality`, `inbound-triage` |
| **Account & call prep** | `call-prep`, `account-plan`, `account-dossier`, `deck-research`, `build-deck` |
| **Proof & partners** | `case-study`, `consulting-partner-brief`, `product-partner-brief`, `commercial-proposal` |
| **Content pipeline** | `content-radar`, `content-plan`, `content-research`, `content-studio`, `content-publish`, `format-router` |
| **Short-form video** | `video-router`, `creator-brief`, `video-script`, `video-storyboard`, `video-render`, `video-avatar`, `video-finish`, `video-score`, `video-clip`, `video-restyle`, `video-remix`, `demo-capture` |
| **Engagement** | `linkedin-engagers`, `linkedin-reply`, `reddit-reply`, `community-signal-analysis` |
| **Carousels & infographics** | `carousel-pdf`, `carousel-visuals`, `carousel-auto`, `infographic-data`, `infographic-handwritten` |
| **GTM planning & solution design** | `gtm-planning`, `campaign-plan`, `solution-discovery`, `solution-design`, `solution-scope-check`, `implementation-runbook`, `diagram-design` |
| **Pre-sales: prove, price, compete** | `security-review`, `value-case`, `poc-plan`, `demo-narrative`, `battlecard` |
| **SEO & organic growth** | `seo-audit`, `seo-competitor-analysis`, `seo-keyword-clustering`, `seo-keyword-research` |
| **Pipeline governance & CRO** | `crm-hygiene-check`, `deal-slip-scenario`, `metrics-review`, `team-pipeline` |
| **Market intelligence & research** | `market-harvest`, `market-intelligence`, `synthesize-research` |
| **Risk assessment** | `airq-scan` |
| **Founder journey** | `builder-radar`, `builder-evidence`, `builder-studio` |
| **Operations** | `setup`, `profile-onboard`, `profile-deepen`, `learn`, `capabilities`, `status`, `budget`, `identity-kit`, `knowledge-refresh`, `outcomes-sync`, `content-outcomes-sync` |

</details>

Switch profiles to run any skill for a different company: `"switch to <profile>"` → all skills now
target that profile's brand, ICP, and product.

---

## Content craft — what makes the output land

An AI that writes "on-brand" text is table stakes. What decides whether content gets opened, read
and shared is a set of specific techniques — and, more importantly, **which of them are enforced
rather than merely prompted for**.

![What a draft passes through before you see it: hook archetype, trigger stack, then two hard lint gates](docs/assets/content-craft-pipeline.png)

Two of those steps are **hard gates**. A draft that fails the format linter never reaches you at
all — that is not a style suggestion the model might follow, it is a check a malformed draft fails
before you see it. So "looks fine" is a floor, not a hope.

<details>
<summary><strong>The nine techniques — what each enforces, and why most tools skip it</strong></summary>

| Technique | What it enforces | Why most tools skip it |
|---|---|---|
| **Virality engineering** | Six emotional triggers (identity, status, tribal belonging, productive discomfort, curiosity, aspiration), **stacked not checklisted** — one fires mild, two or three compound. Every draft passes a *felt test*; "useful but not felt" gets rewritten. B2B-recalibrated: tribal lines drawn on how well you do the work, never against a named competitor | Most tools optimise for *informative*, which is exactly why it scrolls past. Engineering the feeling on a B2B buyer without sounding like a hype-merchant is the hard part |
| **Hook optimization** | Every opening drawn from **10 named archetypes** — a shipped artifact, a counterintuitive decision, a named number, a status-quo fault-line. Must be zero-context self-contained and traceable to a real fact in that run's research. At the plan gate you get **3 candidates from 3 different archetypes**, so you choose the angle | A generic prompt produces a generic opening, and the hook is what earns the first three seconds |
| **Anti-AI prose craft** | **A hard gate.** A linter hunts the tells that make readers discount AI copy: borrowed model vocabulary (*delve, leverage, tapestry, seamless*), em-dash pause addiction, empty intensifiers, antithetical parallelism (*"It's not X, it's Y"*). Output must ground in a decision and its cost, a real number, an honest concession | Style is usually a prompt instruction, so the model complies on average and drifts under pressure |
| **Format & structure** | **A hard gate.** Exact per-format rules checked *before you see the draft*: LinkedIn needs a ≤140-char hook and a 1,300–2,500-char body; an X thread needs 5–9 tweets with the first standing alone, no link; a carousel needs 8–12 slides at ≤50 words with a re-hook partway | A malformed draft that reaches a human has already wasted the review |
| **Platform optimization** | Each platform gets its own *shape* from one shared research pack — you never re-research per channel, only re-shape. LinkedIn runs long with the link in the first comment; X opens stand-alone; Facebook caps near 480 characters before the fold; a reel scripts its hook for the first 1–2 seconds | Shrinking one draft to fit every channel is among the most common GTM content mistakes — what earns reach on LinkedIn actively hurts it on X |
| **News hijacking, safely** | The radar scores every item, then layers two judgment calls that never distort the base score: a **fault-line** check (is there a genuine arguable angle — never naming a competitor, skipped outright where it can't be taken safely, e.g. a tragedy) and a **velocity** check (is attention still rising, or already peaked) | Reacting to news is where brands look either tone-deaf or three days late |
| **True storytelling** | A theory-derived **9-beat story graph** for founder/builder narratives: a core value paired against its seductive counterfeit, a first decision that was wrong for sound reasons, conflict escalating inward (room → face → hands). Automated checks catch story-washing and unearned bragging | Generic accomplishment formulas read as bragging, which is the opposite of the intended effect |
| **Performance lexicon** | A prompt grammar for human expression in generated video: active facial regions capped at 1–2, micro-magnitude qualifiers mandated (*a fraction, a beat too long, barely*), positive stillness prescribed, expression kept distinct from body motion and vocal delivery | AI video fails in both directions at once — under-directed faces look numb, over-directed ones grimace in stock-photo melodrama |
| **Direct-response frameworks** | When the goal is conversion rather than brand affinity, drafts follow 5 B2B-calibrated desire frameworks that diagnose structural bottlenecks | The consumer-influencer version of this is comment-bait, which reads as cheap to a B2B buyer |

</details>


---

## Tools & keys

Every external tool is optional and falls back to keyless web search — so you can start at **Rung 0** with zero API keys and connect Rung 1/2 providers only when a motion needs them. Setup handles the connection; nothing is hardcoded.

### Rung 0 — Included out of the box (\$0 external spend, zero API keys)

| Capability | Powers | What it needs |
|---|---|---|
| **Workspace AI plan** (Claude, Antigravity, Cursor, Codex) | the brain — orchestration, judgement, review, and all 90 skills | your existing workspace subscription (Mode 1 Chat auth) |
| **Composable Visual Engine (CVE) + HTML Motion Scenes** | deterministic, brand-locked visual cards, battlecards, scorecards, data infographics (`gtm_core.visuals`, `battlecard`, `infographic-data`), and `screen_ui` HTML/HyperFrames video beats (`video-finish`) | built-in offline Playwright rasterizer + `BRAND.toml` tokens — zero external API keys or diffusion model credits needed |
| **Zero-cost ATS job sweeps** | target hiring intent directly via cached ATS queries (`boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`), stacking openings into `cluster_expansion` Tier 1 signals in `events-YYYY-MM.jsonl` (`python -m gtm_core.signal_events.cli`) | built-in keyless HTTP sweep |
| **Keyless web research & strategy docs** | account dossiers, call prep, battlecards, solution architecture SADs, POC plans, value cases, content radar & drafts | built-in workspace web search |

### Rung 1 — Sendable outbound, community listening & rich media (connect what you use)

| Tool | Powers | What it needs | If you skip it |
|---|---|---|---|
| **Vibe Prospecting** | cold ICP company discovery, firmographics, company-level buyer-intent + events (`prospect`, `market-scan`, `events-tracker`) | OAuth connector (credit packs) — no key stored | web search discovers instead |
| **RocketReach** | verified contact email/phone, news & hiring triggers, job-change timing, company intent (`prospect`, `call-prep`, `draft-outreach`) | `ROCKETREACH_API_KEY` (Doppler-injected; never in a file) | Vibe enrichment → Apollo → public web (unverified; held back from `kept.csv`) |
| **Apollo** | last-resort contact backstop (verified email, never phone), company buying-intent, job-posting signals (`prospect`) | OAuth connector (or `APOLLO_API_KEY`). **Needs a PAID Apollo plan** — free tier returns `API_INACCESSIBLE` for data endpoints (verified 2026-07-27) | falls back to public web (unverified) |
| **Email Sequencer** (Saleshandy · Instantly · Smartlead · lemlist) | the email sequencer (your profile's `email_tool` picks via `python -m agent.onboard_cli set-email-tool`) — where `email-sequence` stages a multi-step sequence **paused**, and where `sequence-enroll` pushes leads after you approve. Also mirrors opt-outs to Do-Not-Contact | `SALESHANDY_API_KEY` (or `INSTANTLY_API_KEY`, `SMARTLEAD_API_KEY`, `LEMLIST_API_KEY`). Saleshandy admitted today; new vendors admitted after live-contract verification | sequences are drafted as files; nothing is staged in a sender |
| **Firecrawl** | structured, JS-rendered web scraping (`content-radar`, `deck-research`, `events-tracker`) | `FIRECRAWL_API_KEY` | built-in web tools |
| **Syften** | community and social listening (`community-signal-analysis`, the Engagement pack, inbound signals) | `SYFTEN_API_KEY` | keyless web search covers far less of the long tail |
| **TheirStack** *(optional)* | enterprise job posting and hiring intent acceleration (`prospect`, `gtm_core.signal_events`) | `THEIRSTACK_API_KEY` (Doppler-injected) | gracefully defaults to Rung 0 zero-cost ATS search across Greenhouse, Lever, and Ashby |
| **Media connectors** (Higgsfield · HeyGen) | AI carousel/infographic visuals, short-form video b-roll renders, and the synthetic presenter (`carousel-visuals`, `video-render`, `video-avatar`) | OAuth connector in Claude — no key stored (**HeyGen is connector-only**, Mode 1) | routes to CVE/HTML motion scenes or the live-action lane (phone shoot list) |

<details>
<summary><strong>Rung 2 — Self-hosted / Headless VPS runtime & custom renderers (Mode 2 only)</strong></summary>

| Tool | Powers | What it needs | If you skip it |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | the self-hosted agent's headless pipeline runs, the key-first email judge, and the vision worker | API key in `.env` | not needed for Chat mode (workspace auth runs instead) |
| **DeepSeek** | cheap bulk first drafts in headless mode (Claude always reviews) | `DEEPSEEK_API_KEY` | a Claude worker drafts instead |
| **Media API keys** (Gemini · Higgsfield · ElevenLabs) | headless video/image renders plus podcast/voice TTS | keys in `.env` | Mode 1 uses the OAuth connectors above instead |
| **Telegram** | **where you approve the gates in Mode 2.** Effectively required for the self-hosted agent — an unattended run with nowhere to ask simply stops at its gate | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_ID` | not needed for Chat mode — you are the gate |
| **Google Workspace** | reading and writing Docs/Drive deliverables in headless runs | `GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` / `_REFRESH_TOKEN` | files stay on local disk |
| **Your own deck renderer** *(optional)* | automatic PDF/PNG export for `build-deck` / `carousel-pdf` / `carousel-auto`. Skills always write **[Slidev](https://sli.dev) markdown** first | `DECK_RENDERER_URL` → a small HTTP service on the SSRF allowlist accepting `POST /export` | **you still get the whole deck** — export locally with `npx slidev export` |

</details>

**Two notes on the Claude key.** `ANTHROPIC_API_KEY` also powers the **email judge**, which scores
every staged outreach row before enrollment. It is **key-first with an OAuth fallback**, chosen
automatically: with a key it calls the Messages API once per row; without one it runs through the
Agent SDK on your workspace auth and batches rows. Both stay on Claude — the judge reads rendered
bodies carrying prospect names and companies, so that binding is a privacy rule, not a cost one —
but the two paths are **not interchangeable for measurement**. The same key powers the **vision
worker**, a cheap image→text step so the brain never spends vision tokens.

**Budget caps** (`PER_RUN_CAP_USD`, `GTM_ONBOARDING_CAP_USD`, plus the monthly cap `setup` records
in your profile) are what Step 2 means by "set your budget caps" — every paid call is checked
against them *before* it runs. Metered skills **estimate cost and check your cap before every paid call** — see
[`plugin/skills/prospect/references/discovery-and-budget.md`](plugin/skills/prospect/references/discovery-and-budget.md)
for the prospecting budget model.

---

## Profiles (multi-company)

Each company is a **profile bundle** under `profiles/<slug>/` — the *tenant* layer, pure data:

```
profiles/
  _template/       starting point — copied to create a new company
  <your-company>/  your bundle:
    PROFILE.md     settings — markets, budget caps, cadence, voice toggle, output
    BRAND.toml     palette, typography, and [design_system] policy (verified by gtm_core.brandkit)
    knowledge/     the "second brain" corpus — company · product · icp-personas · voice · case-studies
    products/      per-product knowledge overrides + MESSAGING-INTAKE.md (resolved product-first)
```

The active profile is whatever the agent resolves at runtime. Switch with `"switch to <profile>"` /
`"use my <company> profile"`. Every skill reads brand, product, markets, and voice from the active
profile — never from `plugin/`. Create your own with `"set me up"`.

Outbound messaging, capability claims, and hooks are authored via a human-facing `knowledge/MESSAGING-INTAKE.md` (or per-product `products/<slug>/MESSAGING-INTAKE.md`) template and compiled into machine-checked fact registries (`claims.toml`, `proof.toml`, `angles.toml`, `role-vocabulary.toml`) with automated backup snapshots and diff-gated review. Multi-product companies can intake and check readiness per product (`uv run python -m gtm_core.messaging_intake readiness --profile <you> --product <slug>` or `"learn from this doc for <product>"`).

To confirm which tenant is currently active and validate its design-system contract:

```
uv run python -m gtm_core.profile status                 # active profile + resolved content root
uv run python -m gtm_core.profile list                   # every profile bundle found, active one marked
uv run python -m gtm_core.brandkit check --profile <you> # verify BRAND.toml tokens + WCAG AA contrast
```

This is a read-only status check — it never switches a profile itself; that stays the operator's
call.

---

## How it works

GTM Engine runs GTM work as a **workflow graph**: the *engine* executes it, a *pack* defines it, and
your *profile* feeds it. That three-layer split is the whole design — a shared, domain-agnostic
engine, declarative domain workflows on top, and your company data underneath.

> **Reading the code?** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) is the technical companion to
> this README — the layering, the two runtimes, the data contracts, and the invariants the system
> is built to hold.

Every pack variant is its own graph with its own starting point — a news signal, an ICP query, an
account, a reply that landed, a clock. See [Three workflows, one rule](#see-it-work) above for three
of them side by side, and note what that picture is really arguing: **a gate appears exactly where
something would otherwise leave the system, and nowhere else.** Six of the twelve packs produce
documents only and have no external gate at all.

**A run can also be started by a signal, not only by a clock or a person.** A recorded opt-out or
reply is dispatched as a run of the one-node `inbound` pack, which ends at a gate. That changes what
*starts* a run and nothing about what a run may *do*: a dispatch target is a `(pack, variant)` pair
with **no destination field**, so a signal — untrusted data — informs what is drafted and never
where anything goes. Because run count is then signal-driven rather than calendar-bounded, the
budget guard runs before **every** dispatch batch and a per-day ceiling bounds the lane; over either
limit a signal defers and is retried, never dropped.

```
   HOW EACH NODE RUNS

      your profile ──▶ [ AI model — the brain ] ──▶ [ MCP servers — the hands ]
     (brand·ICP·voice)   plans · reviews              the ONLY path outside
                         every node                   (web · scrape · render · publish)
```

![The three layers: a tenant configures a pack, a pack runs on the engine, and all governance lives in the engine](docs/assets/three-layers.png)

Two
consequences worth spelling out, because they are what the picture is for:

- **A pack references skills; it never owns them**, so `build-deck` can appear in several packs at
  once and every pack runs on the *same* unmodified engine.
- **A gate that guards an external effect may name only one of three**: publish, enroll leads, or
  add to Do Not Contact. That set is closed, each member pairs with its own Python-only dispatcher
  the agent never calls, and the loader rejects anything else *before* a run starts.

### Why it's built this way

![Why the worst case is a draft you reject: publish and send sit outside the model's tool schema](docs/assets/capability-boundary.png)

| Property | What it means | Why it exists |
|---|---|---|
| **Human gates are non-bypassable** | Nothing publishes, sends, or enrolls itself. `autopublish` is `false` everywhere, the destination is pinned server-side where the agent cannot reach it, and a pack that *declares* a gate pauses structurally — not because the skill cooperated | GTM output carries your name and your customers' data. A human approves the exact bytes |
| **Tenant state is isolated by construction** | Each company is its own profile with its own state, ledgers and customer data; the path-resolution spine binds every automated read and write to the active tenant. The hosted backend adds row-level security at the database | One engine serves many companies without their data silently mixing. The highest-risk error in GTM automation is *right content, wrong company* |
| **The model is the brain; MCP is the only hands** | No raw HTTP from the agent — every scrape, lookup, render and publish goes through an MCP tool | Least privilege by construction. Credentials live with the tools, not in the model's context, so a bad instruction in a scraped page cannot exfiltrate a key or reach an endpoint the tool surface does not expose |
| **Everything is profile-driven** | Brand, ICP, personas, voice, markets and budget all load from the active profile at runtime. Zero hardcoded company strings, CI-gated | One engine, many companies — and the wrong-company error becomes structurally hard to make silently |
| **New workflows are data, not code** | Adding a workflow means writing a pack — a graph of nodes wiring existing skills — which the engine validates and runs unchanged. No engine edits, no deploy | The domain logic you change most often stays in reviewable versioned config, while the governance you must never break stays fixed in the engine |

**Onboarding your knowledge is a first-class step**, not a property. Say `"set me up"` and the
engine ingests your materials — docs, URLs, notes — condensing them into a structured "second
brain" (company, ICP, voice, case studies) that every skill retrieves from, with a readiness check
that flags what is missing or stale before a run leans on it. That includes `market-scan`: it
auto-discovers a GTM plan, email sequence or account plan you have already built and focuses its
weekly sweep on the industries, use cases and buyer personas where you are actually selling,
instead of whatever is loudest in the news that week.

**In advanced mode** (the self-hosted agent), a cheap worker model (DeepSeek) handles bulk first
drafts to keep costs down, but **Claude always reviews** anything before it is shown or shipped,
and every gate-critical or PII-handling node stays on Claude by construction. Model choice resolves
through a committed registry (`gtm_core/models.toml`). Chat mode talks directly to your workspace's
native model — this tiering only applies when a self-hosted agent runs the workflow
unattended.

### For a technical evaluator

*Skip this if you're here to use it rather than to assess it.*

> GTM Engine is an **outer agent harness**. The
> [Claude Agent SDK](https://docs.anthropic.com/en/api/agent-sdk/overview) runs the inner loop — one
> session, model plus tools. GTM Engine owns the loop *around* it: what the model can see, what it can
> call, what runs next, and what can reach an external system.

Control flow lives in code, not in the model's context. The engine is a DAG scheduler: it advances a
frontier of runnable nodes, persists a run manifest at every transition, resumes a crashed run from
the first incomplete node, and dispatches fan-out concurrently under a single per-tenant lock. Spend
is capped by two independent mechanisms — a ledger check before every dispatch batch, and a hard
per-run ceiling at the SDK layer. The model runs inside a node and does not choose the next one, so a
bad generation produces a bad draft, not a bad run state.

Every tool call is adjudicated by a policy callback before it executes — fail-closed, with a
declarative deny floor beneath it. Publish and send are not in the model's tool schema at all. To
publish, the model emits bytes into a gate block; a human approves those exact bytes and Python makes
the call, to a destination pinned server-side. Outbound side-effects write a durable **dispatch intent** (`gtm_core/dispatch_intents.py`) before the wire call and refuse any repeat if the prior outcome is unknown until a human settles the doubt. Email sequences are staged paused, and the sequencer
connector exposes no resume tool. A prompt injection cannot reach a capability the schema does not contain.

The worst case for a bad model turn is a draft you reject. Every path to an external effect ends at a
human approving exact bytes, with one deliberate exception that no model is on: a clear typed
"stop" reply is added to the sender's Do Not Contact list by Python, for that reply's own sender
only. It can only suppress, never send, and nothing here can remove a Do Not Contact entry.

Not done yet:
output-side DLP/PII moderation is a tracked gap, not a shipped control; and in advanced mode the
mechanical, no-PII nodes route to a non-US/EU inference endpoint.

---

## Repo layout

```
plugin/        gtm-engine plugin — the GTM skills, loaded by the Agent SDK
  skills/      one folder per skill; each has SKILL.md + references/
  .claude-plugin/plugin.json
.agents/       multi-agent configuration (AGENTS.md, mcp_config.json, hooks.json for Antigravity & Codex)
profiles/      per-company bundles (the tenant layer — data only)
packs/         declarative workflow graphs — one folder per pack, graphs/<variant>.toml inside
gtm_core/      shared engine library (skills, graph runner, packs, profiles, ledgers, check_env)
agent/         Agent SDK app — brain, graph runner, session store, ledgers, publish, radar
cockpit/       Telegram bot + human-gate handlers (self-hosting only)
scripts/       ops + dashboard scripts (incl. bootstrap.sh / bootstrap.ps1)
schemas/       JSON Schemas for the data contracts
tests/         content linter + contract tests + fixtures
docs/          design docs + DEPLOY guide + enforced rules (RULES.md) + platform playbooks
.env.example   every variable the system reads, grouped by tier (real .env is gitignored)
```

Runtime state (`content/<profile>/…`, ledgers) is **gitignored** and lives wherever the agent runs.


---

## Self-hosting & publishing (advanced mode)

Everything in this section is **Mode 2 / advanced mode** — not needed for Chat mode. The
autonomous pipeline, Docker Compose stack, secret management, Telegram cockpit, and the LinkedIn
publish gate (Gate 2) are documented in **[`docs/DEPLOY.md`](docs/DEPLOY.md)**.

Security posture (least-privilege tool surface, permanent gates, tenant boundary, publish-gate
design): [`CLAUDE.md`](CLAUDE.md).

How data is stored, scoped per tenant, and retired — files vs. database, the knowledge
lifecycle, ledgers, and the staging→promotion pattern: [`docs/gtm-data-infra.md`](docs/gtm-data-infra.md).

---

## Development

Working in the repo — dev setup, the CI gates your change must pass, and the invariants you must
not break: **[`CONTRIBUTING.md`](CONTRIBUTING.md)**. The enforced Python rules (§R1–§R21, most
CI-gated) live in [`docs/RULES.md`](docs/RULES.md).

CI runs the shell lint gates and `pytest tests/` on pull requests; use `uv run …` for everything
(`uv run pytest tests/ -q`, `uv run ruff check .`) — never bare `python`. Contributions are accepted
under the project's Apache-2.0 license (below).


---

## License

Licensed under the **Apache License 2.0** — see [`LICENSE`](LICENSE). Permissive use with an express
patent grant; you may use, modify, and distribute this software provided you retain the copyright
and license notices.
