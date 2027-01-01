# `packs/` — Declarative Workflow Graphs

Versioned, in-repo workflow DAGs (`packs/<pack>/graphs/<variant>.toml` + `packs/<pack>/inputs.toml`) executed by `agent/pipeline.py::PipelineRunner` and loaded fail-closed by `gtm_core/packs/loader.py`.

## Design Rules

- **Data, never code; never tenant-uploaded.** A pack names *which* skills run, in *what* order (`depends_on`), under *which* model role (`brain_plan` vs `brain_radar`), and *which* nodes pause at a human gate (`gate = true`).
- **No destination or credential vocabulary.** Packs cannot specify an outbound URL, account ID, or secret — destinations are pinned server-side.
- **Closed `external_effect` set:** Only `{"publish", "email_enroll", "dnc_add"}` are accepted on gated dispatch nodes. Any unknown skill, cycle, invalid model role on a gate/PII stage, or unknown effect is rejected at load time before any run starts.
- **Monotone-stricter tenant overrides:** Tenants activate packs in `profiles/<tenant>/packs.toml` and may only add nodes or enable gates — never remove nodes, drop prerequisites, or disable gates (`gtm_core/packs/tenant.py`).

## Pack Directory (13 Packs, 39 Variants)

| Pack | Graph Variants (`graphs/*.toml`) | Focus |
|---|---|---|
| `engagement` | `call-prep`, `community-watch`, `forum-reply`, `social-reply` | Call briefs, social & community replies |
| `headless-content` | `content_pipeline`, `weekly_radar` | Unattended scheduled content pipeline; the operator's weekly radar-to-publish pipeline (two gates) |
| `inbound` | `inbound-reply`, `optout-suppress` | Reply triage & add-only provider DNC opt-out mirroring |
| `knowledge-refresh` | `knowledge-refresh` | Stale knowledge topic refresh (stages diffs for approval) |
| `market-intelligence` | `growth-teardown`, `market-watch` | Competitive/field synthesis & market signals |
| `marketing` | `case-study`, `comparison-page`, `creator-partnerships`, `linkedin-post`, `long-form-blog`, `seo-aeo-audit`, `web-copy-sprint` | Multi-channel content, SEO/AEO, and conversion copy |
| `outcomes-loop` | `content-outcomes-loop`, `outcomes-loop` | Learning-loop outcomes & metric ingestion |
| `planning` | `annual-territory-plan`, `offer-design`, `planning`, `product-launch` | Quarterly & annual territory/capacity planning, offer design, and launch fan-out |
| `product-intake` | `from-source` | New material / multi-product knowledge extraction |
| `profile-deepen` | `profile-deepen` | Outside-in profile deepening for one ready product (stages candidates for approval) |
| `prospecting` | `prospect-list`, `prospect-outreach`, `prospect-research`, `source-capture` | Public-source scored prospect list (free), account discovery, dossiers, outreach, judge & paused staging |
| `solution-architecture` | `solution-architecture` | Discovery, SAD, scope check, and security review |
| `video` | `cross-modal-campaign`, `demo-clips`, `live-action-video`, `presenter-video`, `remix-video`, `repurpose-clips`, `restyle-shorts`, `short-form-video` | Multi-lane video production behind Gates 1 / 1.5 / 2 |

## Running a Pack Locally

```bash
uv run python -m agent --pack prospecting --variant prospect-outreach --profile <profile>
# Re-enter an existing run from a specific node (resets that node + downstream cone):
uv run python -m agent --pack prospecting --variant prospect-outreach --profile <profile> \
  --run-id <run-id> --from-node outreach
```
