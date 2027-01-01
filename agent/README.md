# `agent/` — Orchestration Brain, Permissions & Gate Dispatchers

Headless Claude Agent SDK runtime, deterministic DAG pipeline runner, fail-closed tool/shell permission policy, path confinement, and Python-only external-effect dispatchers.

**Import boundary (CI-enforced):** `agent/` imports `gtm_core/` and must **never** import `cockpit/` (cockpit consumes `agent/`, never the reverse).

## Subsystem Map

| Area | Key Modules | Role |
|---|---|---|
| **CLI & Sessions** | `__main__.py`, `config.py`, `session.py`, `profiles.py`, `readiness.py`, `node_time_limit.py` | Headless CLI (`python -m agent`), `Config.from_env()`, `build_agent_options()` (`permission_mode="default"` + `can_use_tool`), per-session profile binding. |
| **DAG Pipeline & Packs** | `graph.py`, `pipeline.py`, `pipeline_executor.py`, `packs.py`, `signal_dispatch.py`, `locks.py`, `run_ids.py`, `inflight.py` | Frontier-based concurrent DAG scheduler (`PipelineRunner`), pack executor, structural `gate=true` pausing, per-profile run locks, signal dispatch. A profile carrying the `MOVED_TO_BACKEND` marker (`gtm_core/freeze_marker.py`) is refused by the host CLI (`agent/main_cli/cli.py`) and the cron gate-1 runner (`cockpit/cron_gate1.py`) for its weekly run (PRD-104). |
| **Permissions & Shell Hardening** | `permissions.py`, `hosted_shell.py`, `shell_normalise.py`, `shell_programs.py`, `shell_egress.py`, `shell_git.py`, `shell_ledger.py`, `shell_paths.py`, `protected_state.py`, `path_confinement.py`, `operator_allowlist.py`, `hosted_verdict.py`, `operator_verdict.py`, `denial_log.py` | Fail-closed tool/Bash classifier, shell normalizer, `DESTRUCTIVE_COMMANDS` / `PROMOTING_COMMANDS` denial, protected ledger `PreToolUse` hook, workspace path confinement, strike-based retry guard. |
| **Tenant Process Isolation** | `tenant_identity.py`, `model_key_relay.py`, `model_relay_attach.py` | Deterministic workspace UID/GID (`20000–29999`) provisioning and ephemeral loopback `ModelKeyRelay` (withholds `ANTHROPIC_API_KEY` from tenant CLI subprocesses). |
| **External-Effect Dispatchers (Python-only)** | `publish.py`, `publish_dispatch.py`, `reply.py`, `email_dispatch.py`, `enroll_adapter.py`, `enroll_intents.py`, `enroll_provider.py`, `enroll_suppression.py`, `dnc_dispatch.py`, `dnc_adapter.py`, `dnc_sync.py`, `optout_sweep.py`, `optout_auto_add.py`, `sequencer_cfg.py`, `sequencer_tools.py` | Gate parsers (`⟦GATE:publish⟧`, `⟦GATE:reply⟧`, `⟦SCHEDULE⟧`, `⟦IDENTITY⟧`), Article 50 disclosure checks, repeat-safe dispatch intents, and Python-only publish / lead enrollment / add-only DNC dispatchers. |
| **Ledgers & Budget** | `ledgers.py`, `ledger_cli.py`, `ledger_guard.py`, `budget.py` | Append-only `history.jsonl` / `costs.jsonl` / `denials.jsonl`, run manifests, pre-call monthly cap enforcement (`§R2`). |
| **MCP Wiring & In-Repo Workers** | `mcp_config.py`, `mcp/` (`judge/`, `vision/`, etc.) | Env-gated stdio MCP server assembly and in-repo FastMCP workers (email judge, vision OCR, DeepSeek draft worker). |
| **Onboarding & Cockpit State** | `onboard/` (`staging.py`, `card_save.py`, ...), `onboard_cli.py`, `cockpit_state.py`, `cockpit_pending.py`, `cockpit_io.py`, `gate1_buttons.py`, `gate_actions.py`, `gate_notify.py` | Staged profile onboarding, card-save key-scoped updates, and restart-safe cockpit state persistence. |
| **Test Seams & Replay** | `fake_brain.py`, `cassette.py`, `capture_hook.py` | Deterministic zero-spend fake brain and boundary-trace cassette replay for tests. |

## Running Headless

```bash
uv run python -m agent --list-profiles
uv run python -m agent --profile <profile> "<prompt>"
uv run python -m agent --pack marketing --variant linkedin-post --profile <profile>
```
