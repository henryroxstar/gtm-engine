"""Where a hosted tenant run actually executes (PRD-108 ES-R3 / ES-R5).

Three modules, one question each:

* :mod:`agent.sandbox.backend` — *which* isolation this box uses, and the mappings every backend
  has to share so they cannot drift: pack egress scope → broker network scope, renderer URLs →
  sidecar routes, container exit → customer ``RunErrorCode``.
* :mod:`agent.sandbox.process_backend` — the ``process`` mode that runs a tenant CLI in the worker's
  own process under ``gtm-launch`` (PRD-106). The fallback, and the 14-day soak comparator
  ``ES-D4`` keeps alive before ``gtm-launch`` is deleted.
* :mod:`agent.sandbox.ephemeral_backend` — the ``ephemeral`` mode: one disposable container per run,
  launched through the non-root ``sandboxd`` broker over a Unix socket, so the worker never holds
  ``/var/run/docker.sock`` (PRD-108 ES-R1).
* :mod:`agent.sandbox.uds_bridge` — the wire between the two network namespaces. Host side: the
  second (``AF_UNIX``) listener both relays bind. Sandbox side: the fixed-port TCP↔UDS bridge that
  makes ``http://127.0.0.1:18080`` mean "the worker's model relay" inside every sandbox, so the
  URLs baked into ``mcp.json`` never carry a per-run port.

``local`` (also spelled ``none``) is a fourth value of the mode selector and deliberately has no
backend module: it means "this process is not a hosted worker" (a laptop, the API-only shape),
where nothing is launched and the run's own in-process path is the answer.
:func:`agent.sandbox.backend.select` returns ``None`` for it rather than inventing a no-op backend,
so a caller that expected isolation cannot be handed a silently unisolated one.
"""

from __future__ import annotations

from agent.sandbox.backend import (
    SANDBOX_MODE_ENV,
    SANDBOX_MODES,
    SandboxBackend,
    SandboxHandle,
    SandboxSpec,
    broker_egress_scope,
    mediated_renderer_env,
    sandbox_error_code,
    sandbox_error_copy,
    select,
)
from gtm_core.deploy_env import worker_only_refusal

__all__ = [
    "SANDBOX_MODES",
    "SANDBOX_MODE_ENV",
    "SandboxBackend",
    "SandboxHandle",
    "SandboxSpec",
    "broker_egress_scope",
    "mediated_renderer_env",
    "sandbox_error_code",
    "sandbox_error_copy",
    "select",
    "worker_only_refusal",
]
