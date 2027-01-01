"""Per-run runtime-state lease plumbing for a tenant session (PRD-107 SS-R2).

The twin of :mod:`agent.model_relay_attach`: that one keeps the model credential out of a tenant
subprocess, this one keeps ``DATABASE_URL`` out of it while still letting it write ledgers. Both
work the same way — the parent mints a narrow loopback capability and the child holds only that.

Two entry points, matching the two kinds of child a run starts:

* :func:`maybe_attach_state_relay` — for the CLI itself, called from
  ``agent/session/options.py``. Mints the lease, writes its ``0400`` file and names both in the
  session's ``env`` overrides, which is also what ``Bash`` CLI helpers (``ledger_cli``,
  ``suppression``) inherit.
* :func:`apply_stdio_state_env` — for the stdio MCP children, called from
  ``agent/mcp_config.py``. A stdio child inherits neither this process's environment nor the CLI's,
  so the same variables are stamped into every server's ``env`` dict, in one funnel rather than in
  sixteen server blocks that could each forget it.

What a child's environment gains: ``GTM_STATE_RELAY_URL`` (the loopback relay),
``GTM_STATE_RELAY_LEASE_FILE`` (the **path** of the lease file, never its contents),
``GTM_WORKSPACE_ID`` and ``GTM_HOSTED_SINGLE_STORE``. The lease-file variable name matches none of
``gtm_core.secret_names._SECRET_NAME``'s shapes, so ``CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`` cannot
blank it, and ``/proc/<pid>/environ`` never carries the token (PRD-107 EA-10 / QA-9).

Never ``DATABASE_URL``. The relay derives the workspace from the *validated lease*, so the child
could not write another tenant's rows even if it tried to name one.

These functions live here rather than in ``agent/mcp_config.py`` because that file is pinned at its
538-line ratchet ceiling and may not grow (``tests/lint/complexity_allowlist.txt``).
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.runtime_state import (
    HOSTED_SINGLE_STORE_ENV,
    STATE_RELAY_LEASE_FILE_ENV,
    STATE_RELAY_URL_ENV,
    WORKSPACE_ID_ENV,
    child_state_env,
    current_lease_epoch,
    current_node_id,
)

from .runtime_state_lease import StateRelayLease


def _relay():
    """The process-wide relay, imported lazily so this module stays a leaf."""
    from .runtime_state_relay import get_runtime_state_relay

    return get_runtime_state_relay()


def maybe_attach_state_relay(
    env_overrides: dict[str, str],
    *,
    workspace_id: str,
    profile: str,
    lease_dir: Path | str,
    run_id: str | None = None,
    lease_epoch: int | None = None,
    mcp_servers: dict[str, dict] | None = None,
) -> StateRelayLease | None:
    """Mint this run's lease, write its ``0400`` file, and name both in ``env_overrides``.

    Returns the lease (so the caller can revoke it in a ``finally``) or ``None`` when this process
    runs no relay — the laptop case, and an API-only process. ``None`` leaves ``env_overrides``
    untouched, so a run without the single store gets exactly the environment it got before. When
    ``mcp_servers`` is supplied, the same four relay variables are stamped into every ``stdio``
    server's ``env`` dict so child MCP processes spawned by the CLI can reach the relay too.
    """
    relay = _relay()
    if relay is None or not workspace_id or not profile:
        return None
    effective_epoch = lease_epoch if lease_epoch is not None else current_lease_epoch()
    lease = relay.issue_lease(
        workspace_id, profile, run_id=run_id, lease_epoch=effective_epoch, node_id=current_node_id()
    )
    try:
        path = relay.write_lease_file(lease, lease_dir)
    except OSError:
        # Fail closed: a lease with no file is a child that silently writes nowhere, which is the
        # exact split-brain this relay exists to remove. Revoke and build the run without it.
        relay.revoke(lease)
        return None
    relay_env = {
        STATE_RELAY_URL_ENV: relay.base_url,
        STATE_RELAY_LEASE_FILE_ENV: str(path),
        WORKSPACE_ID_ENV: workspace_id,
        HOSTED_SINGLE_STORE_ENV: "1",
    }
    env_overrides.update(relay_env)
    if mcp_servers:
        for server in mcp_servers.values():
            if not isinstance(server, dict) or server.get("type") != "stdio":
                continue
            existing = server.get("env")
            server["env"] = {**(existing if isinstance(existing, dict) else {}), **relay_env}
    return lease


def revoke_state_relay(lease: StateRelayLease | None) -> None:
    """Revoke a run's lease and unlink its file. Safe with ``None``, and safe twice."""
    if lease is None:
        return
    relay = _relay()
    if relay is not None:
        relay.revoke(lease)
    else:
        lease.revoke()


def apply_stdio_state_env(servers: dict[str, dict]) -> dict[str, dict]:
    """Stamp the single-store env into every stdio server's ``env``, in place.

    A no-op when this process runs no relay, which is the point: a laptop run's child environment
    is byte-identical to what it was before PRD-107, so nothing about zero-Docker operation
    changes. Returns ``servers`` so the call site stays one line — ``agent/mcp_config.py`` is at its
    length ceiling and cannot afford a second one. Non-stdio entries (an http connector) are left
    alone: they have no child process to hand an environment to.
    """
    extra = child_state_env()
    if not extra:
        return servers
    for server in servers.values():
        if not isinstance(server, dict) or server.get("type") != "stdio":
            continue
        existing = server.get("env")
        server["env"] = {**(existing if isinstance(existing, dict) else {}), **extra}
    return servers
