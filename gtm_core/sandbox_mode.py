"""The sandbox-mode selector: one parse, one vocabulary, one boot guard (PRD-108 ES-R5 / ES-R7).

``GTM_SANDBOX_MODE`` answers *where does a hosted tenant run execute*. This module is the ONE place
that question is parsed, and it lives in ``gtm_core`` rather than in ``agent/sandbox`` for a
layering reason that is also the reason it is a module of its own: ``gtm_core.deploy_env
.isolation_mode()`` has to answer for the whole stack — the startup posture guard, the launcher
readiness check, the warm-session default and the readiness route all read it — and ``gtm_core``
cannot import ``agent`` (``tach check --exact``). A second parse in ``agent/sandbox/backend.py``
would be a second answer, and the failure that produces is a ``/health/ready`` probe reporting
``ephemeral`` on a worker that is actually running tenant code in its own process.

It is split out of :mod:`gtm_core.deploy_env` rather than added to it because that module was
already at 415 lines against §R10's 500-line cap for a file that is not on the complexity
allowlist, and the honest way to make room is a new module, not a shorter comment.

Three postures, and the fail-closed direction of each is the point:

* An **unrecognised** value is a refusal naming the closed set, never a default. Defaulting would
  answer "the operator typed ``ephemerall``" with "your runs are now in-process".
* The two spellings of the selector (``GTM_SANDBOX_MODE`` and its alias ``GTM_ISOLATION_MODE``)
  **disagreeing** is also a refusal. One is an alias of the other, so a disagreement means the
  environment does not know what it wants, and picking one silently is how a box ends up in a mode
  nobody chose.
* ``local`` — no boundary at all — is **refused in a hardened environment** by
  :func:`check_sandbox_mode`. On a laptop it is the point; on a box serving other people's
  workspaces it is the posture PRD-108 exists to remove.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping

#: The closed set. Order is strictness-descending, which is the order a reader compares two boxes in.
SANDBOX_MODES: tuple[str, ...] = ("ephemeral", "process", "local")
SANDBOX_MODE_EPHEMERAL = "ephemeral"
SANDBOX_MODE_PROCESS = "process"
#: ``local`` is the no-boundary mode: a laptop, or the API-only process that never executes a run.
SANDBOX_MODE_LOCAL = "local"
#: Accepted spellings of ``local``. ``none`` is the implementation plan's name for the same mode;
#: honouring both means an operator's env file is not silently ignored over a synonym.
SANDBOX_MODE_ALIASES: Mapping[str, str] = {
    "none": SANDBOX_MODE_LOCAL,
    "disabled": SANDBOX_MODE_LOCAL,
}

SANDBOX_MODE_ENV = "GTM_SANDBOX_MODE"
#: Older spelling of the same axis, honoured so an existing env file still boots. The primary name
#: wins when both are set.
ISOLATION_MODE_ALIAS_ENV = "GTM_ISOLATION_MODE"

#: PRD-108 ``ES-R5``/``ES-R6``: the per-run wall-clock ceiling. Enforced by ``deploy/sandboxd``'s
#: reaper (its own copy of the default lives in ``deploy/sandboxd/limits.py``, which ships alone in
#: a 77 MB image and cannot import this package); read here so the worker can tell a customer why a
#: run stopped without asking the broker.
SANDBOX_MAX_WALL_SECONDS_ENV = "GTM_SANDBOX_MAX_WALL_SECONDS"
DEFAULT_SANDBOX_MAX_WALL_SECONDS = 1800

#: PRD-108 ``ES-R5``/``ES-R7``: the percentage of runs routed to ``ephemeral``. ``100`` is the only
#: value a ``worker-only`` node accepts (``ST-17``), because a fleet node that half-runs tenant code
#: in its own process is a fleet node whose isolation depends on which run it happened to claim.
SANDBOX_CANARY_PCT_ENV = "GTM_SANDBOX_CANARY_PCT"
DEFAULT_SANDBOX_CANARY_PCT = 0
FULL_CANARY_PCT = 100

#: PRD-108 ``ES-R7`` (``ST-14``): the DB sweeps a ``worker-only`` node must not run. One worker per
#: deployment does them under an advisory try-lock already; a second host repeating them is wasted
#: pool connections on a box whose whole budget is ``BACKEND_POOL_MAX_SIZE=6``.
WORKER_SWEEPS_ENV = "GTM_WORKER_SWEEPS_ENABLED"


class SandboxModeMisconfigured(RuntimeError):
    """The selector names something this build cannot honour, or two names disagree.

    A boot refusal in the posture of :class:`gtm_core.deploy_env.EphemeralScratchMisconfigured`: an
    unrecognised mode must not fall through to a default, because the default is weaker isolation
    than the operator asked for and nothing would say so.
    """


def _hardened(env: str | None) -> bool:
    """``gtm_core.deploy_env.is_hardened`` without the import cycle.

    Lazy on purpose: ``deploy_env.isolation_mode()`` imports THIS module, so a module-level import
    in the other direction would be a cycle that only works by accident of import order.
    """
    from .deploy_env import is_hardened

    return is_hardened(env)


def _development(env: str | None) -> bool:
    from .deploy_env import is_development

    return is_development(env)


def default_sandbox_mode(env: str | None = None) -> str:
    """The mode a box gets when the selector is unset: ``local`` on a laptop, ``process`` elsewhere.

    ``process`` is the shipped PRD-106 posture (``gtm-launch`` + subreaper + ``pids_limit``), so an
    existing hosted box that has never heard of ``GTM_SANDBOX_MODE`` keeps exactly the isolation it
    has today. ``ephemeral`` is never the default: it needs a broker socket, a host firewall unit and
    a bridge network, and defaulting to it would turn a missing ``sandboxd`` into a boot failure on
    every box that has not been provisioned for one (PRD-108 ``ES-D0`` is a trigger gate, not a flip).
    """
    return SANDBOX_MODE_LOCAL if _development(env) else SANDBOX_MODE_PROCESS


def sandbox_mode(env: str | None = None, environ: Mapping[str, str] | None = None) -> str:
    """The one parse of :data:`SANDBOX_MODE_ENV` (and its alias), or a refusal.

    Blank means unset, and unset means :func:`default_sandbox_mode`. Read at call time, never
    cached: a worker process is short-lived relative to a deploy, and a cached value would survive
    the ``--force-recreate`` that changed it.
    """
    source: Mapping[str, str] = os.environ if environ is None else environ
    primary = (source.get(SANDBOX_MODE_ENV) or "").strip().lower()
    alias = (source.get(ISOLATION_MODE_ALIAS_ENV) or "").strip().lower()
    if primary and alias and primary != alias:
        raise SandboxModeMisconfigured(
            f"{SANDBOX_MODE_ENV}={primary!r} and {ISOLATION_MODE_ALIAS_ENV}={alias!r} disagree; "
            f"{ISOLATION_MODE_ALIAS_ENV} is an alias of {SANDBOX_MODE_ENV}, so set one of them. "
            f"Valid modes: {', '.join(SANDBOX_MODES)}."
        )
    raw = primary or alias
    if not raw:
        return default_sandbox_mode(env)
    resolved = SANDBOX_MODE_ALIASES.get(raw, raw)
    if resolved not in SANDBOX_MODES:
        raise SandboxModeMisconfigured(
            f"{SANDBOX_MODE_ENV}={raw!r} is not one of {', '.join(SANDBOX_MODES)}. Next: pick a "
            "mode this build implements — an unrecognised mode must not quietly fall back to the "
            "weaker one."
        )
    return resolved


def check_sandbox_mode(raw: str | None, env: str | None) -> str:
    """Boot guard: a hardened environment may not run in ``local`` mode (PRD-108 ``ES-T9``).

    ``local`` means no boundary at all — tenant code in the worker's own process, sharing its
    network namespace, cgroup and uid. Refusing at boot rather than reporting it from
    ``/health/ready`` is the difference between an operator finding it at deploy time and a tenant's
    run finding it first.
    """
    mode = sandbox_mode(env, None if raw is None else {SANDBOX_MODE_ENV: raw})
    if _hardened(env) and mode == SANDBOX_MODE_LOCAL:
        from .deploy_env import deploy_env

        raise RuntimeError(
            f"{SANDBOX_MODE_ENV}={SANDBOX_MODE_LOCAL} runs tenant code with no isolation boundary, "
            f"which a hardened environment ({deploy_env(env)}) may not do. Next: set "
            f"{SANDBOX_MODE_ENV}={SANDBOX_MODE_PROCESS} for the gtm-launch posture or "
            f"{SANDBOX_MODE_EPHEMERAL} for per-run containers."
        )
    return mode


def sandbox_max_wall_seconds(environ: Mapping[str, str] | None = None) -> int:
    """The per-run wall-clock ceiling. Malformed is a refusal, never a silent default."""
    return _positive_int(environ, SANDBOX_MAX_WALL_SECONDS_ENV, DEFAULT_SANDBOX_MAX_WALL_SECONDS, 1)


def canary_percent(environ: Mapping[str, str] | None = None) -> int:
    """The percentage of runs routed to ``ephemeral``, clamped to ``0..100``.

    Out-of-range is a refusal rather than a clamp: ``150`` is not ``100``, it is an operator who
    does not know what this knob is, and a canary nobody understands is a canary nobody reads.
    """
    value = _positive_int(environ, SANDBOX_CANARY_PCT_ENV, DEFAULT_SANDBOX_CANARY_PCT, 0)
    if value > FULL_CANARY_PCT:
        raise SandboxModeMisconfigured(
            f"{SANDBOX_CANARY_PCT_ENV}={value} is not a percentage; it must be 0..{FULL_CANARY_PCT}"
        )
    return value


def worker_only_refusal(environ: Mapping[str, str] | None = None) -> str | None:
    """Why a ``worker-only`` fleet node may not start, or ``None`` when it may (PRD-108 ``ST-17``).

    Returned as a sentence rather than raised so the caller decides where it lands: the compose
    entrypoint writes it to stderr and exits, ``deploy/check-host-baseline.sh --worker-only`` prints
    it as a preflight failure, and a test asserts on the text. Two conditions, both because a fleet
    node is a node whose whole job is executing other hosts' runs:

    * the mode must be ``ephemeral`` — a ``process`` node in a fleet puts tenant code back in the
      worker's own namespace on a box nobody provisioned a launcher for;
    * the canary must be ``100`` — a partial canary means which isolation a run got depends on
      which node claimed it, so an operator cannot answer "how are runs isolated here?" for the
      fleet.
    """
    source: Mapping[str, str] = os.environ if environ is None else environ
    mode = sandbox_mode(None, source)
    if mode != SANDBOX_MODE_EPHEMERAL:
        return (
            f"a worker-only node refuses to start with {SANDBOX_MODE_ENV}={mode!r}: every run on a "
            f"fleet node executes in a disposable container, so set "
            f"{SANDBOX_MODE_ENV}={SANDBOX_MODE_EPHEMERAL}"
        )
    pct = canary_percent(source)
    if pct != FULL_CANARY_PCT:
        return (
            f"a worker-only node refuses to start with {SANDBOX_CANARY_PCT_ENV}={pct}: a partial "
            f"canary makes a run's isolation depend on which node claimed it, so a fleet node "
            f"requires {SANDBOX_CANARY_PCT_ENV}={FULL_CANARY_PCT}"
        )
    return None


def canary_bucket(run_id: str, buckets: int = FULL_CANARY_PCT) -> int:
    """Which canary bucket a run falls in, deterministically, as an int in ``[0, buckets)``.

    Hashed on the run id rather than drawn at random, and rather than taken from a counter, for two
    reasons that are easy to lose:

    * a run that is RETRIED must land in the same bucket, or an operator cannot reproduce a
      customer's bug report by re-running it, and a canary's whole purpose is comparing the two
      paths on comparable traffic;
    * a counter advances differently on every worker, so two hosts would disagree about which run is
      canaried — the same mistake as making a parametrized test's values counter-derived, which
      turns collection determinism into value collisions.

    ``sha256`` rather than Python's ``hash``: the latter is salted per process, so it would give a
    different answer on every worker and every restart.
    """
    digest = hashlib.sha256(str(run_id).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % buckets


def routes_to_ephemeral(run_id: str, pct: int | None = None) -> bool:
    """Whether one run is routed to an ephemeral container at the configured canary percentage.

    ``0`` routes nothing and ``100`` routes everything, and neither end is computed from the hash —
    so the two settings an operator actually deploys (off, and fully on) cannot be moved by a hash
    change. Everything between is a stable per-run decision.
    """
    percent = canary_percent() if pct is None else pct
    if percent <= 0:
        return False
    if percent >= FULL_CANARY_PCT:
        return True
    return canary_bucket(run_id) < percent


def worker_sweeps_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this worker runs the deployment-wide DB sweeps (PRD-108 ``ST-14``).

    Defaults ON, so nothing changes for the single-host stack that has always run them. A
    ``worker-only`` node sets ``0``: the sweeps are one-per-deployment work already guarded by an
    advisory try-lock, and repeating them from N hosts spends pool connections on a budget of six.
    Absent or blank means enabled; only an explicit falsy value turns them off.
    """
    from .deploy_env import flag_truthy

    source: Mapping[str, str] = os.environ if environ is None else environ
    raw = source.get(WORKER_SWEEPS_ENV)
    if raw is None or not raw.strip():
        return True
    return flag_truthy(raw)


def _positive_int(environ: Mapping[str, str] | None, name: str, default: int, minimum: int) -> int:
    """An env int with a floor, or the default when unset. Malformed is a refusal."""
    source: Mapping[str, str] = os.environ if environ is None else environ
    raw = (source.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise SandboxModeMisconfigured(f"{name}={raw!r} is not an integer") from exc
    if value < minimum:
        raise SandboxModeMisconfigured(f"{name} must be at least {minimum}, got {value}")
    return value
