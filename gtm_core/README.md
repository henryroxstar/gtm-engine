# `gtm_core/` — Pure-Python GTM Engine Foundation

Domain-agnostic, runtime-agnostic core library shared across all runtimes (`plugin/`, `agent/`, `cockpit/`, and server runtimes).

**Hard import boundary (CI-enforced):** `gtm_core/` has **zero** imports from `agent/`, `cockpit/`, `plugin/`, or any network-facing runtime — including `TYPE_CHECKING` imports. Runtimes import `gtm_core/`; never the reverse.

## Subpackage Map

| Subpackage / Module Family | Responsibility |
|---|---|
| `paths.py`, `resolve_knowledge.py`, `account_folder.py`, `slugify.py`, `vfs/` | Single source of truth for profile/content path resolution, overlay→product→profile knowledge lookup, canonical account slugs, and VFS abstraction. |
| `ledgers.py`, `append_only.py`, `ledger_lock.py`, `ledger_verify.py`, `dispatch_intents.py`, `keyed_hash.py` | Tamper-evident hash-chained `history.jsonl`/`costs.jsonl`, single locked append chokepoint, repeat-safe dispatch intents, and keyed PII hashing. |
| `models.py` + `models.toml`, `capabilities.py`, `tiers.py`, `settings.py`, `deploy_env.py` | Provider-agnostic model registry, capability tiers (0/1/2), runtime settings validation, and unified env flag parsing (`flag_truthy`). |
| `packs/` | Fail-closed TOML pack graph loader (`loader.py`) and monotone-stricter tenant override merger (`tenant.py`). |
| `skills/` | Typed skill manifests (`GTMSkill`), codegen (`codegen.py`), and bundle resolution (`plugin/skills/*/SKILL.md`). |
| `knowledge_staging/`, `profile_readiness.py`, `knowledge_meta.py`, `knowledge_index.py`, `knowledge_dupcheck.py`, `knowledge_usage.py`, `profile_keys.py`, `profile_delete.py`, `product_declare.py`, `product_summary.py`, `experiments.py` | Knowledge lifecycle (stage → diff → atomic batch promote), 18-topic profile readiness & stub detection, frontmatter/`.toml` freshness, key-scoped profile writers, and experiment overlays. |
| `prospects/`, `prospects_consolidate/`, `icp_gates.py`, `scorecard/`, `icp_check/`, `hook_coverage/`, `role_vocabulary/`, `lanes/`, `adjudication/`, `suppression.py`, `erasure.py`, `email_compliance.py` | Outbound prospecting pipeline: consolidation, AE-legible `[exclude]` & scoped `[intent].topics` gating, declarative refusal-capable scorecard, ICP/hook coverage, email adjudication, compliance preflight, suppression, and GDPR erasure. |
| `gtm_capacity.py`, `gtm_capacity_render.py` | Deterministic annual territory, capacity, pod bottleneck, Month-6 reality check, and P&L quota math (progressive 3-input founder mode through full CRO model). |
| `email_campaign_dashboard/`, `prospects_dashboard.py`, `campaigns_dashboard.py`, `page_inputs.py`, `sequencer_snapshot.py` | Unified campaign status model, HTML renderer, content-digest freshness tracking, and sequencer snapshot normalization. |
| `messaging/`, `voc/`, `hooks.py`, `content_quality/`, `tweet_patterns.py`, `community_signal/`, `signal_events/`, `signal_obs/`, `journey/` | Messaging angle lifecycle, voice-of-customer registry, hook bank, anti-slop content quality, signal event ledgers, and founder journey scanning. |
| `brandkit.py`, `brand_intake.py`, `visuals/`, `diagrams/`, `screen_ui/`, `deck_lint/`, `design_lint/`, `design_render.py` | Design-system authority (`BRAND.toml`), Composable Visual Engine (Playwright cards), SVG schematics, HTML/HyperFrames motion scenes, Slidev deck & solution-design linters/renderers. |
| `video_craft/`, `video_finish/`, `video_lint/`, `film/`, `shots_lint/`, `brief_lint/`, `elements/` | Video preflight, shot-list linting, asset/motion craft gates, reusable brand elements, and finished-asset verification. |
| `refusal_copy.py`, `minischema.py`, `person_token.py`, `fictionalize.py`, `ssrf_guard.py` | Plain-language operator refusals, strict JSON-schema validation for LLM outputs, person-held CLI tokens, §R9 test fictionalizer, and SSRF-hardened web extraction. |
