"""What a stdio MCP child cannot inherit, stamped in one funnel (MM2 + PRD-107 SS-R2).

A stdio MCP server is a separate process the CLI starts with a safe environment allowlist plus the
``env`` dict its server config carries. It inherits neither this process's ``os.environ`` nor the
CLI's own. So everything a child needs to place its writes correctly has to be put there
explicitly — and putting it in one place, rather than in each of the sixteen server blocks in
``agent/mcp_config.py``, is what stops a server added next year from silently missing it.

Two things travel this way:

* **``GTM_RUN_ID`` (MM2)** — names the run to every worker that writes a cost ledger, so
  ``Ledgers.append_cost`` can stamp each spend row with it and the backend can debit the run's
  wallet by what its workers spent.
* **The single-store relay lease (PRD-107 SS-R2)** — ``GTM_STATE_RELAY_URL`` plus the *path* of the
  run's ``0400`` lease file, and the run's ``GTM_WORKSPACE_ID`` / ``GTM_HOSTED_SINGLE_STORE``. Never
  a ``DATABASE_URL``: the child holds a loopback capability instead of database credentials, and
  :mod:`agent.runtime_state_relay` derives the workspace from the validated lease alone.

Lives outside ``agent/mcp_config.py`` because that file is pinned at its 538-line ratchet ceiling
and this is the seam that let it shrink instead of grow.
"""

from __future__ import annotations


def stamp_stdio_children(servers: dict[str, dict], run_id: str | None) -> dict[str, dict]:
    """Stamp every stdio server in ``servers``, in place; return ``servers``.

    Non-stdio entries (an http connector) are skipped: there is no child process to hand an
    environment to. ``GTM_RUN_ID`` is only stamped on a server that was given ``GTM_CONTENT_ROOT``,
    which is how MM2 identified the workers that write a cost ledger — a server with no content
    root has nowhere to put a row, and stamping it would only imply otherwise.
    """
    import os

    from agent.state_relay_attach import apply_stdio_state_env

    apply_stdio_state_env(servers)
    ws_cap = (os.getenv("GTM_WORKSPACE_MONTHLY_CAP_USD") or "").strip()
    for server in servers.values():
        env = server.get("env")
        if server.get("type") == "stdio" and isinstance(env, dict) and "GTM_CONTENT_ROOT" in env:
            if run_id:
                env.setdefault("GTM_RUN_ID", run_id)
            if ws_cap:
                env.setdefault("GTM_WORKSPACE_MONTHLY_CAP_USD", ws_cap)
    return servers
