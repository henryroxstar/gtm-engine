"""Tenant CLI environment: secret scrub, workspace scoping, caps, and the session env helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

from gtm_core import keyed_hash
from gtm_core.secret_names import (
    _ALSO_SECRET,
    _CLI_OWN_DENY,
    _CLI_OWN_PREFIXES,
    _SECRET_NAME,
    _URL_WITH_PASSWORD,
)

from ..operator_env import operator_session_env

if TYPE_CHECKING:  # type hints only
    from ..config import Config

#: The CLI's own per-server startup timeout (``MCP_TIMEOUT``, ms) for a tenant run; its default is 30 s.
TENANT_MCP_STARTUP_TIMEOUT_MS = 75_000


def _tenant_env_scrub(environ) -> dict[str, str]:
    """``{name: ""}`` for every secret-shaped variable in ``environ`` a tenant run must not inherit.

    The SDK merges the run's ``env`` OVER ``os.environ`` for the CLI it starts, so an empty value is how a
    variable is removed from that process. By shape rather than by list — the name, or a password inside the
    value — so a secret added to the backend's environment tomorrow is blanked without anyone remembering to
    name it. The model credential stays (the CLI cannot run without it); OS-level layer closes it.

    The CLI-own exemption is a PREFIX, so it needs its own deny list: ``_CLI_OWN_DENY`` names the
    secret-shaped ``ANTHROPIC_*`` variables that belong to the relay rather than to the CLI
    (PRD-109 ``FS-R2``'s failover keys). Without it the exemption that keeps ``ANTHROPIC_API_KEY``
    usable would also carry the platform's spare keys into a tenant subprocess.
    """
    return {
        name: ""
        for name, value in environ.items()
        if (
            _SECRET_NAME.search(name)
            or name in _ALSO_SECRET
            or (isinstance(value, str) and _URL_WITH_PASSWORD.search(value))
        )
        and (name in _CLI_OWN_DENY or not name.startswith(_CLI_OWN_PREFIXES))
    }


def _tenant_env(environ, cfg: Config) -> dict[str, str]:
    """What a tenant run's CLI environment adds to, or blanks from, the backend's own."""
    env = _tenant_env_scrub(environ)
    # Name the workspace to what the run's tools start: gtm_core.preflight reads it to know it is in
    # workspace mode (client issue #337). The id is the tree's own name (data/workspaces/<id>/content).
    env["GTM_WORKSPACE_ID"] = Path(cfg.content_root).parent.name
    # PRD-107 SS-R2: a Bash CLI helper (ledger_cli, suppression) reaches the single store through
    # the same loopback relay a stdio MCP child does. This forwards the relay URL and the PATH of
    # the run's 0400 lease file — never the token, and never a DATABASE_URL. Empty on a laptop, so
    # a local run's environment is unchanged.
    from gtm_core.runtime_state import child_state_env

    env.update(child_state_env(environ))
    # PRD-081 081-OD-6 b: the scrub blanked the keyed-hash master; the run gets its own workspace's
    # derived key, so its gates match its kept rows (and no other workspace's). gtm_core.keyed_hash.
    if salt := keyed_hash.run_scope_key(env["GTM_WORKSPACE_ID"]):
        env[keyed_hash.RUN_SCOPE_ENV] = salt
    # PRD-086 HS-R3 item 3 & PRD-100 HC-R1.1: no user-site .pth or CWD sys.path[0] runs (shell may not unset).
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONSAFEPATH"] = "1"
    # Never inherit ambient Claude OAuth or custom headers into tenant subprocesses unless explicitly set per-run.
    if "CLAUDE_CODE_OAUTH_TOKEN" in environ:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = ""  # nosec B105 — explicit empty clear of ambient OAuth token
    if "ANTHROPIC_CUSTOM_HEADERS" in environ:
        env["ANTHROPIC_CUSTOM_HEADERS"] = ""
    # TI-R13 / T15's "interim CLI option": ask the CLI not to hand its own environment to the
    # subprocesses it starts. Every secret-shaped name is already blanked above (the PRD's nine
    # platform names among them), so what this reaches that `_tenant_env_scrub` does not is the
    # CLI's OWN environment — which still holds the model credential, deliberately (see the
    # assertion in tests/agent/test_tenant_cli_environment.py).
    #
    # It is an OPERATOR SWITCH, not a default, and the value is normalised to "1"/"0" here. On
    # Linux the CLI refuses to start at all when the option is on and bubblewrap is absent (CI
    # run 43608662291: "bubblewrap is required for subprocess env scrubbing and isolation"), and
    # whether bwrap can create its namespaces inside the worker container is a property of the
    # host's seccomp/AppArmor, not of this code. An unconditional "1" would have stopped every
    # hosted run on the next deploy; so the image ships bubblewrap (deploy/Dockerfile.backend),
    # the compose files forward the variable, and the operator turns it on per environment once
    # one hosted turn has passed with it (T15's interim staging leg; the plan lists the value as
    # an open item). Off is written as an explicit "0" rather than left absent, because the
    # compose forwarding hands the worker an empty string when the operator set nothing, and the
    # CLI's reading of an empty value is not this code's to guess.
    #
    # TWO LIMITS, both stated in the PRD rather than papered over here. The PRD records that "the
    # model credential stays reachable until the relay in TI-R13 ships", so this is a narrowing,
    # not the fix. And the variable's exact name is this code's choice: the PRD and test plan say
    # "the interim CLI option" without naming it, so the tests prove the name in three layers. The
    # unit test asserts the operator's value is CARRIED (and that nothing else is written); the
    # real-CLI test in the same file starts the SDK's bundled CLI with the option on and asserts a
    # hook subprocess records no model key (its positive control shows the single-tenant path does
    # record one), so a CLI that ignored this string would fail it — it is skipped when the bundled
    # CLI is not installed, or on Linux without bwrap (CI installs bubblewrap so the proof runs
    # there); and T15's staging leg proves the same on the deployed CLI with a real key.
    from gtm_core.settings import subprocess_env_scrub_flag

    env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = subprocess_env_scrub_flag(environ)
    # The CLI gives each MCP server 30 s to start, then marks it failed and runs the turn without its
    # tools (#337). Also disable optimistic ToolSearch deferral so MCP tools are visible on turn 1.
    if "MCP_TIMEOUT" not in environ:
        env["MCP_TIMEOUT"] = str(TENANT_MCP_STARTUP_TIMEOUT_MS)
    if "ENABLE_TOOL_SEARCH" not in environ:
        env["ENABLE_TOOL_SEARCH"] = "false"
    env["GTM_WORKSPACE_MONTHLY_CAP_USD"] = str(
        environ.get("GTM_WORKSPACE_MONTHLY_CAP_USD")
        or getattr(cfg, "workspace_monthly_cap_usd", None)
        or "250.0"
    )
    env["GTM_WORKSPACE_PER_RUN_CAP_USD"] = str(
        environ.get("GTM_WORKSPACE_PER_RUN_CAP_USD")
        or getattr(cfg, "workspace_per_run_cap_usd", None)
        or "45.0"
    )
    return env


def _keep_secrets_off_the_command_line(options_kw: dict, launch) -> None:
    """The SDK puts the MCP configuration (every provider key the run holds) and the system prompt on the CLI's
    command line, which every user in the container can read. Through the launcher they travel as private files."""
    servers = options_kw.get("mcp_servers")
    if servers:
        try:
            options_kw["mcp_servers"] = launch.private_file(
                "mcp.json", json.dumps({"mcpServers": servers})
            )
        except TypeError as exc:  # an in-process server object cannot be written to a file
            raise ValueError("a tenant run's MCP servers must all be plain configuration") from exc
    prompt = options_kw.get("system_prompt")
    if isinstance(prompt, dict) and "append" in prompt:
        text = prompt["append"]
        options_kw["system_prompt"] = {k: v for k, v in prompt.items() if k != "append"}
        extra = dict(options_kw.get("extra_args") or {})
        extra["append-system-prompt-file"] = launch.private_file("system-prompt.txt", text)
        options_kw["extra_args"] = extra


def _append_pretooluse_verdict_hooks(
    hooks_kw: dict,
    cfg: Config,
    profile: str,
    can_use_tool,
    hosted_verdict,
    caller_supplied_cb: bool,
) -> None:
    """Attach the verdict hook matching session posture (hosted vs operator OP-R1)."""
    hooks_kw["PreToolUse"] += hosted_verdict.matchers() if hosted_verdict is not None else []
    if caller_supplied_cb or callable(can_use_tool):
        from ..operator_verdict import operator_verdict_matchers

        hooks_kw["PreToolUse"] += operator_verdict_matchers(
            cfg, profile, can_use_tool, hosted_verdict
        )


def _apply_session_env_overrides(env_overrides: dict[str, str], cfg: Config) -> None:
    """Tenant env isolation, or the operator scrub: every secret-shaped name blanked bar a named keep-list."""
    if not getattr(cfg, "persist_sessions", True):
        env_overrides.update(_tenant_env(os.environ, cfg))
    else:  # a value this session already set on purpose (a worker model's key) wins over the scrub
        env_overrides.update(operator_session_env(os.environ, env_overrides))


def _resume_kw(cfg: Config, resume: str | None) -> dict:
    """Cockpit conversation resume (F1): the CLI re-reads its own transcript for this session id.

    Never on the backend path — ``persist_sessions=False`` writes no transcript, so there is nothing to
    resume (and resuming a stale id would only fail the run).
    """
    return {"resume": resume} if resume and getattr(cfg, "persist_sessions", True) else {}


def _attach_state_relay(
    env_overrides: dict[str, str],
    tree: Path,
    profile: str,
    run_id: str | None,
    launch,
    *,
    mcp_servers: dict[str, dict] | None = None,
) -> object | None:
    """Mint this run's runtime-state lease and name it in ``env_overrides`` (PRD-107 SS-R2).

    Under the tenant launcher, the lease lands in ``<ws>/.run/.lease`` (which inherits the tenant
    UID POSIX ACL so the child can open the ``0440`` file, unlike ``launch.launch_dir`` which is
    ``0700`` backend-only); without a launcher it lands in ``<ws>/.launch``. ``None`` when this
    process runs no relay — a laptop, or an API-only process.
    """
    from ..state_relay_attach import maybe_attach_state_relay

    return maybe_attach_state_relay(
        env_overrides,
        workspace_id=tree.name,
        profile=profile,
        lease_dir=tree / ".run" if launch is not None else tree / ".launch",
        run_id=run_id,
        mcp_servers=mcp_servers,
    )


def _attach_private_riders(opts, counter, launch, relay_lease, state_lease) -> None:
    """Attach the options' private riders, read back via ``getattr`` (``agent/session/stream.py``).

    Set through ``__dict__`` because the SDK dataclass declares none of them. One helper rather than
    four conditionals so ``build_agent_options`` — already at its statement ceiling — can carry a new
    capability without growing.
    """
    opts.__dict__["_subagent_counter"] = counter
    if launch is not None:
        opts.__dict__["_tenant_plan"] = launch
    if relay_lease is not None:
        opts.__dict__["_relay_lease"] = relay_lease
    if state_lease is not None:
        opts.__dict__["_state_relay_lease"] = state_lease


def _discard_run_capabilities(launch, relay_lease, state_lease) -> None:
    """Release everything a failed option build handed out, on the way to re-raising.

    A lease that outlived its run would let a replayed child keep writing ledger rows for a run that
    never started, so the state relay's revoke is on this path too, not only on the happy one.
    """
    if launch is not None:
        launch.discard()
    if relay_lease is not None:
        relay_lease.revoke()
    if state_lease is not None:
        from ..state_relay_attach import revoke_state_relay

        revoke_state_relay(state_lease)
