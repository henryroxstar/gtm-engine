"""The sandbox mode selector and the three mappings every backend has to share (PRD-108 ES-R5).

``GTM_SANDBOX_MODE`` answers one question — *where does a hosted tenant run execute*. The parse
lives in :mod:`gtm_core.sandbox_mode` so the worker, the readiness route and the admission guard
cannot disagree about it; this module turns the answer into a backend and holds the mappings that
cross a boundary. The three values are:

``ephemeral``
    One disposable container per run, launched through the non-root ``sandboxd`` broker
    (:mod:`agent.sandbox.ephemeral_backend`). :func:`gtm_core.deploy_env.isolation_mode` reports
    ``"ephemeral"`` for it, which is what lets a hosted run be admitted WITHOUT
    ``GTM_TENANT_LAUNCHER=1``: the container, not a setuid launcher, is the boundary.
``process``
    The PRD-106 shape: the tenant CLI runs in the worker's own process tree under ``gtm-launch``
    (:mod:`agent.sandbox.process_backend`). Still the default, and ``ES-D4`` keeps it in code for a
    14-day production soak before ``gtm-launch`` is deleted.
``local`` (also spelled ``none``)
    Not a hosted worker at all — a laptop, or the API-only process that never executes a run. There
    is deliberately no backend module for it: :func:`select` returns ``None`` rather than a no-op
    object, so a caller that asked for isolation is told it has none instead of being handed
    something that looks like a backend and silently runs in-process. A hardened environment may not
    select it at all (:func:`gtm_core.sandbox_mode.check_sandbox_mode`).

WHY THE MAPPINGS LIVE HERE AND NOT IN THE BACKENDS. Three translations cross a boundary that a
single backend cannot see, and each has a fail-closed direction that must be identical whichever
mode is active:

* **pack egress scope → broker network scope.** ``gtm_core.packs.loader`` admits ``capture_manifest``
  — the name of an egress *gate* the runner applies to every node. ``deploy/sandboxd`` admits
  ``none`` / ``sandbox_egress`` — the name of a *network*. They are different axes, so forwarding a
  pack scope verbatim is a ``422`` from the broker, and widening the loader's closed set to paper
  over that would turn a gate name into a network attachment. :func:`broker_egress_scope` maps
  instead, and an unrecognised scope maps to ``none``: a pack this code has never been told about
  gets NO network interface rather than the permissive one.
* **renderer URLs → sidecar routes.** A sandbox on ``sandbox_egress`` cannot reach
  ``deck-renderer:3000`` or the motion sidecar: both are RFC1918, and ``ES-R4``'s host firewall
  drops RFC1918 from ``br-gtm-sbx`` by design. Handing the sandbox the internal URL would therefore
  produce a timeout, not a render. :func:`mediated_renderer_env` replaces both with the fixed
  sandbox-local sidecar routes, which reach the same renderers through the worker's own relay — the
  worker holds the internal address, the sandbox never does.
* **container exit → customer ``RunErrorCode``.** ``OOMKilled`` and a wall-clock timeout look
  identical to a caller that only sees "the run failed", and both have a plain-language explanation
  a customer can act on (``ES-R5``, ``UX-15``). :func:`sandbox_error_code` is the one derivation, so
  the SSE event, the run row and the operator log all name the same code.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from gtm_core import sandbox_mode as _sandbox_mode
from gtm_core.error_codes import ErrorCode

from . import uds_bridge

#: The closed set of modes, the selector's names and its parse all live in
#: :mod:`gtm_core.sandbox_mode` — ONE home, because ``gtm_core.deploy_env.isolation_mode()`` has to
#: answer for the whole stack and ``gtm_core`` cannot import ``agent`` (``tach check --exact``). A
#: second parse here would be a second answer, and the failure it produces is a readiness probe
#: reporting ``ephemeral`` on a worker that is running tenant code in its own process. Imported by
#: name (not through ``gtm_core.deploy_env``, whose ``sandbox_mode`` attribute is the module) and
#: re-exported so a caller of this package does not have to know which module owns the fact.
SANDBOX_MODES = _sandbox_mode.SANDBOX_MODES
SANDBOX_MODE_EPHEMERAL = _sandbox_mode.SANDBOX_MODE_EPHEMERAL
SANDBOX_MODE_PROCESS = _sandbox_mode.SANDBOX_MODE_PROCESS
SANDBOX_MODE_LOCAL = _sandbox_mode.SANDBOX_MODE_LOCAL
SANDBOX_MODE_ENV = _sandbox_mode.SANDBOX_MODE_ENV
ISOLATION_MODE_ALIAS_ENV = _sandbox_mode.ISOLATION_MODE_ALIAS_ENV
SANDBOX_MAX_WALL_SECONDS_ENV = _sandbox_mode.SANDBOX_MAX_WALL_SECONDS_ENV
DEFAULT_SANDBOX_MAX_WALL_SECONDS = _sandbox_mode.DEFAULT_SANDBOX_MAX_WALL_SECONDS
SandboxModeMisconfigured = _sandbox_mode.SandboxModeMisconfigured

#: Read-at-call-time selector. ``resolve_mode`` is this package's name for it; ``select`` below is
#: what turns the answer into a backend.
resolve_mode = _sandbox_mode.sandbox_mode
max_wall_seconds = _sandbox_mode.sandbox_max_wall_seconds

#: ``deploy/sandboxd``'s network vocabulary, mirrored here so the mapping below is checked against
#: a name rather than a string literal that could drift from the broker's.
BROKER_EGRESS_NONE = "none"
BROKER_EGRESS_SANDBOX = "sandbox_egress"
#: ``gtm_core.packs.loader._ALLOWED_EGRESS_SCOPES`` — the gate vocabulary, not a network one.
PACK_EGRESS_CAPTURE_MANIFEST = "capture_manifest"

#: The whole mapping. One entry today; a second pack scope is a second line here and a test, never
#: a passthrough.
_PACK_TO_BROKER_EGRESS: Mapping[str, str] = {
    # A pack that declared an egress gate has earned outbound HTTPS (the ``ES-R4`` chain accepts
    # 443 and pinned DNS and drops everything else), so it gets the filtered bridge — not the
    # unfiltered ``backend`` network, which the broker does not offer and must never offer.
    PACK_EGRESS_CAPTURE_MANIFEST: BROKER_EGRESS_SANDBOX,
}

#: ``SIGKILL`` from the kernel OOM path surfaces as this exit code as well as ``OOMKilled=true``.
OOM_EXIT_CODE = 137


# ── The two mappings that cross a boundary ──────────────────────────────────────────────────────


def broker_egress_scope(pack_scope: str | None) -> str:
    """The ``sandboxd`` network scope a pack's ``egress_scope`` earns.

    Fail-closed on the ONLY axis that matters here: an unmapped or absent pack scope yields
    ``"none"``, which the broker turns into ``NetworkMode="none"`` — no interface at all. A default
    in the other direction would give a pack nobody ever reviewed a route to the public internet.
    """
    if not pack_scope:
        return BROKER_EGRESS_NONE
    return _PACK_TO_BROKER_EGRESS.get(pack_scope.strip(), BROKER_EGRESS_NONE)


def mediated_renderer_env(mode: str, *, state_base_url: str | None = None) -> dict[str, str]:
    """The renderer addresses a run's environment should carry, for this mode.

    In ``process``/``none`` the run shares the worker's network namespace and reaches the internal
    renderers directly, so this returns an empty override and the existing environment stands. In
    ``ephemeral`` both internal addresses are unreachable by construction (``ES-R4`` drops RFC1918
    from ``br-gtm-sbx``), so both are REPLACED — never merely supplemented — by the fixed
    sandbox-local sidecar routes on the state relay's port. Replacing rather than adding is the
    point: a leftover ``DECK_RENDERER_URL`` pointing at ``deck-renderer:3000`` would be a working
    address in ``process`` mode and a hang in ``ephemeral`` mode, and the difference would only
    show up as a timeout in a customer's run.

    ``state_base_url`` defaults to the bridge's fixed sandbox-local address, which is the only one
    a sandbox can use; it is a parameter so a test can assert the shape without binding a port.
    """
    if mode != SANDBOX_MODE_EPHEMERAL:
        return {}
    base = (state_base_url or uds_bridge.sandbox_state_base_url()).rstrip("/")
    return {
        # The names the two renderers' existing clients already read. Both are the WORKER's
        # addresses in process mode; here they are routes into the worker's relay, and the relay is
        # what holds the internal URL (ES-R3's sidecar endpoints).
        "DECK_RENDERER_URL": f"{base}{uds_bridge.SIDECAR_DECK_RENDER_PATH}",
        "GTM_MOTION_RENDERER_HOST": f"{base}{uds_bridge.SIDECAR_MOTION_RENDER_PATH}",
        # Kept OUT of the sandbox on purpose, and named here so a reader looking for it finds the
        # reason rather than filing a bug: the news database is reached through the sidecar's
        # workspace-allowlisted query endpoint, so a sandbox holds no DSN to leak (ES-R3, FD-16).
        "NEWS_DB_DSN": "",
    }


# ── The failure mapping ─────────────────────────────────────────────────────────────────────────


def sandbox_error_code(
    *,
    oom_killed: bool = False,
    exit_code: int | None = None,
    timed_out: bool = False,
    broker_unreachable: bool = False,
) -> str:
    """The customer-facing ``RunErrorCode`` for one sandbox's end (PRD-108 ``ES-R5``, ``UX-14``).

    Precedence is deliberate and is the reason this is a function rather than a dict lookup at each
    call site:

    1. **broker unreachable → ``worker_unavailable``.** Nothing was learned about the container, so
       no claim about it may be made. This is also the code a client already treats as "re-run",
       which is the correct advice when the broker is down.
    2. **OOM → ``sandbox_memory_exceeded``.** ``OOMKilled`` first, then exit 137: the kernel's own
       flag is the evidence, and 137 alone is also what a plain ``SIGKILL`` produces, so it is the
       weaker signal and is only trusted when the flag is absent.
    3. **wall-clock timeout → ``sandbox_timeout``.**
    4. Otherwise ``worker_unavailable`` — the run did not fail on its own terms, the platform could
       not carry it, and inventing a more specific code from an unexplained exit would be a guess
       presented as a diagnosis.
    """
    if broker_unreachable:
        return ErrorCode.WORKER_UNAVAILABLE.value
    if oom_killed or exit_code == OOM_EXIT_CODE:
        return ErrorCode.SANDBOX_MEMORY_EXCEEDED.value
    if timed_out:
        return ErrorCode.SANDBOX_TIMEOUT.value
    return ErrorCode.WORKER_UNAVAILABLE.value


#: The plain-language copy for each code above, so a customer sees why and not only what
#: (``UX-15``). Keyed by the code string; the router reads it, never the enum.
SANDBOX_ERROR_COPY: Mapping[str, str] = {
    ErrorCode.SANDBOX_MEMORY_EXCEEDED.value: (
        "This run used more memory than its sandbox allows and was stopped. Nothing else running "
        "at the time was affected. Re-running usually succeeds; if it keeps happening, the task is "
        "handling more data in one step than the sandbox is sized for."
    ),
    ErrorCode.SANDBOX_TIMEOUT.value: (
        "This run did not finish inside its time limit and was stopped. Nothing was published and "
        "no message was sent. Re-run it, or split the task into smaller steps."
    ),
    ErrorCode.WORKER_UNAVAILABLE.value: (
        "The platform could not start or keep this run going. Nothing was published and no message "
        "was sent. Re-run it; if it fails again, the run log names the step that stopped."
    ),
    # PRD-109 FS-R9 / UX-6: a gateway policy refusal, not a network failure. The copy says what was
    # refused and what to do about it, and never names our internals (Envoy, a bridge, a CIDR).
    # `backend.services.runs.pack_executor.outcomes.sandbox_egress_denial_message` renders the
    # host-specific sentence; this is the fallback for a caller that only has the code.
    ErrorCode.SANDBOX_EGRESS_DENIED.value: (
        "This run tried to reach a website its task is not allowed to contact, so the request was "
        "refused. Nothing was published and no message was sent. Re-running it unchanged will be "
        "refused the same way — the site has to be added to this task's allowed list first."
    ),
}


def sandbox_error_copy(code: str) -> str:
    """The customer sentence for a sandbox error code, or a neutral one for an unrecognised code."""
    return SANDBOX_ERROR_COPY.get(code, SANDBOX_ERROR_COPY[ErrorCode.WORKER_UNAVAILABLE.value])


# ── The backend contract ────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SandboxSpec:
    """What a caller asks for. Identifiers and one scope — never a container field.

    The shape mirrors ``deploy/sandboxd``'s request vocabulary on purpose: a spec carries nothing
    the broker would refuse, so the mapping from spec to request body is total and cannot be used
    to smuggle an ``Image`` or a ``Binds`` entry through the worker.
    """

    run_id: str
    worker_id: str
    attempt: int = 1
    workspace_id: str = ""
    #: The pack's ``egress_scope`` (``gtm_core.packs.loader`` vocabulary), or ``None``.
    pack_egress_scope: str | None = None
    profile: str = ""

    @property
    def broker_egress_scope(self) -> str:
        """The broker's network scope this spec earns — see :func:`broker_egress_scope`."""
        return broker_egress_scope(self.pack_egress_scope)


@dataclass
class SandboxHandle:
    """What a launch returned, and everything the worker needs to steer and reap it.

    ``container_id`` is ``None`` in ``process`` mode: there is no container, and a handle that
    carried a fake one would be a handle the GC sweep tried to remove.
    """

    run_id: str
    mode: str
    container_id: str | None = None
    network_mode: str = BROKER_EGRESS_NONE
    scratch_dir: Path | None = None
    relay_dir: Path | None = None
    #: Environment the run's CLI is started with, on top of the worker's own scrubbed base.
    env: dict[str, str] = field(default_factory=dict)
    #: Sandbox-local base URLs the bridge exposes, so ``mcp.json`` can be written with fixed values.
    model_base_url: str = ""
    deepseek_base_url: str = ""
    state_base_url: str = ""
    #: Seconds after which the lease reaper kills this sandbox without a heartbeat.
    lease_seconds: int = 0
    #: Seconds after which the wall-clock ceiling kills it even WITH heartbeats.
    max_wall_seconds: int = DEFAULT_SANDBOX_MAX_WALL_SECONDS


@runtime_checkable
class SandboxBackend(Protocol):
    """The three verbs a mode implements. No fifth: there is no ``exec``.

    ``exec`` is absent for the same reason it is absent from ``deploy/sandboxd``: driving a run by
    exec-ing into a live container hands whoever can reach the backend the container API the backend
    exists to withhold. A run is started by its own command and steered through the relay files.
    """

    mode: str

    async def launch(self, spec: SandboxSpec) -> SandboxHandle:
        """Create the isolation for one run and return its handle."""
        raise NotImplementedError

    async def heartbeat(self, handle: SandboxHandle) -> None:
        """Renew the lease. A backend with no lease is a no-op, not an error."""
        raise NotImplementedError

    async def stop(self, handle: SandboxHandle) -> None:
        """Tear the isolation down and delete the per-run directories. Idempotent."""
        raise NotImplementedError


def select(mode: str | None = None) -> SandboxBackend | None:
    """The backend for one mode, or ``None`` for ``local``.

    ``None`` rather than a no-op object: a caller that asked for isolation and got something shaped
    like a backend would run tenant code in its own process and never find out. ``None`` forces the
    caller to say what it means.

    Imports are lazy and per-branch so that a box in ``process`` mode never imports the ephemeral
    backend (and therefore never reads ``GTM_SANDBOXD_SOCKET`` or opens a broker connection), and so
    a missing broker dependency surfaces on the box that actually asked for it rather than at every
    worker's boot.
    """
    resolved = resolve_mode() if mode is None else mode
    if resolved == SANDBOX_MODE_LOCAL:
        return None
    # No keyword pass-through, deliberately: both backends take their whole configuration from the
    # environment or from compiled-in defaults, and a `**kwargs` here would be a way to inject a
    # socket path, a scratch root or a wall ceiling from a caller — exactly the request-configurable
    # containment field `deploy/sandboxd` refuses to have. A test that needs different values
    # constructs the backend directly, which is also clearer about what it stands in for.
    if resolved == SANDBOX_MODE_PROCESS:
        from .process_backend import ProcessBackend

        return ProcessBackend()
    try:
        from .ephemeral_backend import EphemeralBackend
    except ModuleNotFoundError as exc:
        if exc.name and not exc.name.startswith("agent.sandbox.ephemeral_backend"):
            raise
        raise ModuleNotFoundError(
            "agent.sandbox.ephemeral_backend is not installed in this build",
            name="agent.sandbox.ephemeral_backend",
        ) from exc

    return EphemeralBackend()
