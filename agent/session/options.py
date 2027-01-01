"""build_agent_options — the ClaudeAgentOptions shared by sessions and one-shot runs."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from gtm_core.models import resolve_model

from .. import mcp_config, permissions, profiles
from ..hosted_verdict import disallowed_tools, session_callback
from ..subagent_limit import SubagentCounter, resolve_max
from .env import (
    _append_pretooluse_verdict_hooks,
    _apply_session_env_overrides,
    _attach_private_riders,
    _attach_state_relay,
    _discard_run_capabilities,
    _keep_secrets_off_the_command_line,
    _resume_kw,
)

if TYPE_CHECKING:  # type hints only
    from claude_agent_sdk import HookCallback

    from ..config import Config


def _effective_node_budget(
    cfg_cap: float,
    node_budget_usd: float | None,
    role: str,
) -> float:
    cap = cfg_cap if node_budget_usd is None else min(cfg_cap, node_budget_usd)
    return min(cap, 1.50) if role == "brain_deep" else cap


def build_agent_options(  # noqa: C901
    cfg: Config,
    profile: str,
    *,
    can_use_tool=None,
    role: str = "brain_plan",
    effort: str | None = None,
    allowed_skills: frozenset[str] | None = None,
    language: str | None = None,
    capture_gate=None,
    run_id: str | None = None,
    resume: str | None = None,
    subagent_counter=None,
    allowed_mcp_servers: frozenset[str] | None = None,
    cwd: Path | None = None,
    stage_only: tuple[str, str | None, str | None] | None = None,
    hosted_workspace: bool = False,
    node_budget_usd: float | None = None,
    hosted_verdict=None,
):
    """Construct the ``ClaudeAgentOptions`` shared by sessions and one-shot runs.

    ``node_budget_usd`` (PRD-080 BL-R6) narrows the SDK's ``max_budget_usd`` for ONE node to
    what the run still has under its ceiling; it can only lower the session cap, never raise it.

    Centralised so the persistent :class:`AgentSession` and the headless
    ``python -m agent`` path build IDENTICAL options — same plugin, same MCP
    servers, same system prompt, same permission posture.

    Permission posture (least privilege; see :mod:`agent.permissions`). Phase 0
    used ``bypassPermissions`` (every tool auto-approved, including
    ``Bash``/``Write`` on the VPS) because
    the SDK runs HEADLESS — a ``default``-mode prompt with no TTY would hang. We
    now keep ``default`` mode but supply a ``can_use_tool`` callback that returns
    a decision immediately (so nothing hangs) while enforcing least privilege:

      - ``can_use_tool`` — the run path's policy callback. Defaults to the
        fail-closed *headless* callback (allow known-safe, otherwise deny), so
        even a one-shot built without an explicit callback is not wide open.
      - ``disallowed_tools`` — a declarative deny floor for dangerous
        shell/process-exec vectors (ASI05), enforced even before the callback.

    ``setting_sources=["project"]`` loads the repo's ``CLAUDE.md`` (architecture
    invariants, injected into the conversation) and ``.claude/settings.json``
    (the declarative deny/allow rules) in addition to the plugin's settings —
    when the run works in the checkout. The "project" source is read relative to
    ``cwd``, and a tenant run's ``cwd`` is its own workspace tree, so there it is
    ``[]`` (PRD-078 TI-R22): nothing a tenant writes into its tree — instructions,
    permission ``allow`` rules, an ``.mcp.json`` — becomes its next run's project
    settings. The deny floor and the policy callback are not project settings.

    ``role`` selects the model via :func:`gtm_core.models.resolve_model` — the
    registry is the single source of truth. ``effort`` and ``thinking`` are only
    included when the resolved spec declares support, preventing 400s on Haiku or
    DeepSeek (P4 stage-routing will pass ``brain_radar`` here).
    """
    # Imported here (not at module top) so importing agent.session does not
    # require claude-agent-sdk to be installed.
    from claude_agent_sdk import ClaudeAgentOptions

    # PRD-086 HS-R9 item 1 (a tenant session is confined) and HS-R5 (both halves from one verdict)
    caller_supplied_cb = can_use_tool is not None
    can_use_tool = session_callback(cfg, hosted_workspace, cwd, hosted_verdict, can_use_tool)
    # Fail closed: a caller that forgot to pass a policy still gets least privilege,
    # never the old blanket bypass. When a pack-reachability scope is supplied, the
    # default callback carries it too. Denials land in the profile's denials.jsonl
    # (P0-1) so a blocked call on any default-built path is a queryable record.
    if capture_gate is not None and can_use_tool is not None:
        # The gate lives in the default callback. A caller-supplied one would drop it silently,
        # and a capture run with no allowlist is exactly what the gate exists to prevent.
        raise ValueError("capture_gate cannot be combined with a caller-supplied can_use_tool")
    if can_use_tool is None:
        if not getattr(cfg, "persist_sessions", True):
            raise ValueError(
                "a tenant run needs an explicit can_use_tool carrying its workspace confine"
            )
        from ..denial_log import make_denial_sink

        can_use_tool = permissions.make_headless_can_use_tool(
            on_deny=make_denial_sink(cfg, profile, "headless-default"),
            allowed_skills=allowed_skills,
            capture_gate=capture_gate,
        )

    spec = resolve_model(role)

    # A tenant run works INSIDE its workspace tree (agent/path_confinement.py
    # ``prepare_workspace_cwd``), so a skill's repo-relative path lands where the
    # confinement allows it (client issue #415). Unset ⇒ the repo root, as before.
    run_cwd = Path(cwd or cfg.repo_root)
    # Only the checkout's own CLAUDE.md / .claude/settings.json are the project's settings; a
    # workspace tree is the tenant's (PRD-078 TI-R22). Compared resolved, so a differently
    # spelled checkout path is still the checkout.
    in_checkout = run_cwd.resolve() == Path(cfg.repo_root).resolve()
    # Build core options, then conditionally add capability-gated params.
    effective_budget = _effective_node_budget(cfg.per_run_cap_usd, node_budget_usd, spec.role)
    options_kw: dict = {
        "cwd": str(run_cwd),
        # claude_code preset with exclude_dynamic_sections=True makes the ~50K-token
        # plugin payload cache-eligible across sessions (cross-session cache hits).
        # Dynamic sections (cwd, git state, memory) reinjected into first user message.
        "system_prompt": {
            "type": "preset",
            "preset": "claude_code",
            "append": profiles.system_prompt_for(profile, cfg),
            "exclude_dynamic_sections": True,
        },
        # Load the de-branded plugin from the git checkout (local plugin).
        "plugins": [{"type": "local", "path": str(cfg.plugin_path)}],
        # Infra MCP servers, each gated on its env (news / google / worker).
        "mcp_servers": (
            mcp_config.build_mcp_servers(
                cfg, profile, run_id=run_id, allowed_mcp_servers=allowed_mcp_servers
            )
            if allowed_mcp_servers is not None
            else mcp_config.build_mcp_servers(cfg, profile, run_id=run_id)
        ),
        # Honour the project's settings: CLAUDE.md + .claude/settings.json + plugin settings.
        # A tenant run gets ``[]``, the SDK's "no filesystem settings" (``None`` would load ALL
        # sources): on the hosted stack nothing of the checkout is in its tree, so the only project
        # settings it could find there are files the tenant wrote itself.
        "setting_sources": ["project"] if in_checkout else [],
        # Least privilege: deny the dangerous-shell floor, route the rest through the policy.
        "permission_mode": "default",
        "disallowed_tools": disallowed_tools(cfg, hosted_workspace),  # PRD-086 HS-R5 item 5
        "can_use_tool": can_use_tool,
        # Model resolved from registry; HERMES_MODEL break-glass handled inside resolve_model.
        "model": spec.model,
        # Hard SDK-level budget stop — enforces the PROFILE per_run_cap_usd so the
        # cap is honoured even if the model would otherwise continue. A pack node passes
        # what the run has left under its ceiling, and gets the smaller of the two (F-31).
        "max_budget_usd": effective_budget,
    }
    # Gate capability-dependent params on the registry flags — prevents 400s when
    # the role resolves to a model that does not support these fields (e.g. Haiku,
    # DeepSeek). brain_plan (Sonnet) includes both; cheap/radar roles omit them.
    if spec.supports_adaptive_thinking:
        options_kw["thinking"] = {"type": "adaptive"}
    if spec.supports_effort:
        options_kw["effort"] = effort or spec.default_effort or "medium"

    # Pack reachability, primary lever (A1): unlisted skills are hidden from the
    # model's skill listing and rejected by the Skill tool at the SDK layer. The
    # can_use_tool branch above is the defence-in-depth twin — the SDK option is a
    # context filter, not a sandbox (skill FILES remain readable), which is why both
    # levers exist. None ⇒ no scoping (VPS/cockpit paths unchanged).
    if allowed_skills is not None:
        options_kw["skills"] = sorted(allowed_skills)

    # Cross-provider brain routing (P4). When a role resolves to a non-Anthropic
    # provider (e.g. brain_radar → DeepSeek, which speaks the Anthropic Messages
    # format natively), point THIS subprocess's SDK at that provider's base_url +
    # key via options.env. The SDK merges this over os.environ for the spawned CLI
    # ONLY (subprocess_cli.py) — the parent process and the separately-spawned MCP
    # workers keep the real ANTHROPIC_* env untouched. Boundary: only the
    # mechanical, no-PII stages (radar/research) ever pass a DeepSeek role here;
    # plan/studio/publish stay on Claude by construction (see CLAUDE.md "Model
    # discipline").
    # Scope the spawned CLI's skills to THIS run's content + profiles roots. The SDK
    # merges options.env over os.environ for the CLI subprocess ONLY (not the parent
    # process or the separately-spawned MCP workers), so a workspace-scoped Config
    # (the backend, P3) confines skill file I/O to that workspace's tree with no
    # shared-os.environ race between concurrent runs. On the VPS these equal the
    # ambient values, so behaviour is preserved.
    env_overrides: dict[str, str] = {
        "GTM_CONTENT_ROOT": str(cfg.content_root),
        "GTM_PROFILES_ROOT": str(cfg.profiles_root),
        "GTM_RUNTIME": "headless",
        # The Firecrawl capture hook files a page under THIS run's profile (R0.1); with no
        # desktop marker on a headless host it would otherwise capture nothing.
        "GTM_ACTIVE_PROFILE": profile,
        # A tenant run's helpers that fall back to PathConfig.default_profile (gtm_core/paths.py)
        # read the HOST's ACTIVE_PROFILE otherwise — the outreach log counted packs in the wrong
        # profile's folder (client issue #415).
        "ACTIVE_PROFILE": profile,
        "GTM_PROFILE": profile,
    }
    # A7 per-request output language: skills read GTM_RUN_LANGUAGE, pinned in subprocess env.
    if language:
        env_overrides["GTM_RUN_LANGUAGE"] = language
    # The step's own servers, so gtm_core.preflight says "later step", not "absent" (#415).
    stage = None if allowed_mcp_servers is None else ",".join(sorted(allowed_mcp_servers))
    env_overrides.update({} if stage is None else {"GTM_STAGE_MCP_SERVERS": stage})
    if spec.provider != "anthropic":
        key = spec.api_key() or ""
        env_overrides.update(
            {
                "ANTHROPIC_BASE_URL": spec.base_url,
                "ANTHROPIC_API_KEY": key,
                "ANTHROPIC_AUTH_TOKEN": key,
            }
        )
    _apply_session_env_overrides(env_overrides, cfg)
    options_kw["env"] = env_overrides
    options_kw.update(_resume_kw(cfg, resume))
    launch = relay_lease = state_lease = None
    try:
        if not getattr(cfg, "persist_sessions", True):
            options_kw["extra_args"] = {"no-session-persistence": None}
            options_kw["strict_mcp_config"] = True
            tree = Path(cfg.content_root).parent
            from ..model_relay_attach import maybe_attach_tenant_relay
            from ..tenant_identity import check_workspace_tree_size, ensure_provisioned, plan_for

            check_workspace_tree_size(tree)  # TI-R16
            relay_lease = maybe_attach_tenant_relay(
                env_overrides,
                provider=spec.provider,
                default_base_url=spec.base_url,
                mcp_servers=options_kw.get("mcp_servers"),
                # FS-R2: what the AI Gateway metadata header names. `tree.name` is the workspace id —
                # the same derivation _tenant_env uses for GTM_WORKSPACE_ID — so the gateway's own
                # dashboard and this engine's logs agree on which tenant a turn belonged to.
                workspace_id=tree.name,
                run_id=run_id or "",
            )
            ensure_provisioned(tree.name, tree.parent)
            launch = plan_for(tree.name, tree.parent, run_dir=tree / ".run")
            # PRD-107 SS-R2: this run's capability to write ledgers through the loopback relay. The
            # token is 0400/0440 and its PATH — never its contents — is what the child's env carries.
            # Attach BEFORE _keep_secrets_off_the_command_line so stdio MCP servers written into the
            # launcher's mcp-config.json receive GTM_STATE_RELAY_URL / GTM_STATE_RELAY_LEASE_FILE.
            state_lease = _attach_state_relay(
                env_overrides,
                tree,
                profile,
                run_id,
                launch,
                mcp_servers=options_kw.get("mcp_servers"),
            )
            if launch is not None:
                options_kw["cli_path"] = launch.cli_path
                env_overrides.update(launch.env)
                _keep_secrets_off_the_command_line(options_kw, launch)

        # W5: every run carries a counted limit on helper launches. A hook, not the permission callback: the
        # launch never reaches ``can_use_tool`` (see agent/subagent_limit.py). On by default so a new caller
        # cannot forget it; a caller that owns a window (a pack node, a warm session) passes its counter.
        from claude_agent_sdk import HookMatcher

        from ..denial_log import make_denial_sink
        from ..subagent_limit import HOOK_MATCHER, denial_sink, make_subagent_hook

        counter = subagent_counter or SubagentCounter(resolve_max(cfg, profile))
        hooks_kw: dict = {
            "PreToolUse": [
                HookMatcher(
                    matcher=HOOK_MATCHER,
                    hooks=[
                        # The factory's hook is duck-typed on purpose (dict or object inputs across
                        # SDK versions); it follows the SDK's hook calling convention.
                        cast(
                            "HookCallback",
                            make_subagent_hook(
                                counter,
                                on_deny=denial_sink(
                                    make_denial_sink(cfg, profile, "subagent-limit")
                                ),
                            ),
                        )
                    ],
                )
            ]
        }
        # the stage-only rule cannot rest on ``can_use_tool`` alone: an allow rule in the project settings skips it
        from ..stage_only_hook import hosted_promote_matchers, stage_only_matchers

        hooks_kw["PreToolUse"] += stage_only_matchers(cfg, profile, stage_only)
        # a hosted tenant run never makes judgment content live (A1-R21): same decision, same reason
        hooks_kw["PreToolUse"] += hosted_promote_matchers(cfg, profile, hosted_workspace)
        _append_pretooluse_verdict_hooks(
            hooks_kw, cfg, profile, can_use_tool, hosted_verdict, caller_supplied_cb
        )
        if (
            capture_gate is not None
            or hosted_workspace
            or not getattr(cfg, "persist_sessions", True)
        ):
            from ..capture_hook import SCRAPE_MATCHER, make_capture_hook

            hooks_kw["PostToolUse"] = [
                HookMatcher(
                    matcher=SCRAPE_MATCHER,
                    hooks=[cast("HookCallback", make_capture_hook(cfg, profile))],
                )
            ]
        options_kw["hooks"] = hooks_kw

        opts = ClaudeAgentOptions(**options_kw)
        # Private riders read back via getattr (agent/session/stream.py); attached through __dict__,
        # since the SDK dataclass does not declare them. One helper, not four conditionals: this
        # function is at its statement ceiling (PLR0915).
        _attach_private_riders(opts, counter, launch, relay_lease, state_lease)
        return opts
    except BaseException:
        _discard_run_capabilities(launch, relay_lease, state_lease)
        raise
