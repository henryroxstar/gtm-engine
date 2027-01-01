"""One canonical reading of the ``ENV`` deploy-environment variable.

Why this module exists. Three security guards compared ``ENV`` to the exact string
``"production"`` to decide whether to be strict:

* ``backend/main.py`` — whether a wildcard/unset ``CORS_ORIGINS`` may boot alongside
  ``allow_credentials=True``;
* ``gtm_core/db.py`` — whether a superuser/``BYPASSRLS`` runtime role is a hard failure or
  a ``warnings.warn`` (i.e. whether RLS being inert stops the process);
* ``backend/main.py`` again — whether ``POSTGRES_MIGRATION_URL`` and
  ``POSTGRES_GTMAPI_PASSWORD`` are required, or the two-role split may silently collapse.

``deploy/docker-compose.stg.yml`` sets ``ENV: staging``. No Python anywhere compared to
``"staging"``, so on the ONLY deployed stack all three guards were relaxed — the exact
posture they exist to prevent. The bug is not the string; it is that an unrecognised value
resolved to *lenient*. A guard whose default is "off" fails open on every future typo and
every new environment name.

So the polarity is inverted here: **strict unless explicitly told otherwise.** Only the two
names that genuinely need a relaxed posture — ``development`` (a laptop) and ``test``
(synthesised under pytest) — are lenient. Everything else, including an empty string, a typo
and a name nobody has invented yet, is hardened.

The two predicates are deliberately NOT complements. ``is_development()`` is exact-match and
gates things that must exist *only* on a laptop — fake runs, dev secrets, uvicorn reload.
Widening that alongside :func:`is_hardened` would have turned fake runs on in staging, which
is the opposite mistake and a worse one.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from . import sandbox_mode

log = logging.getLogger(__name__)

#: The deploy environments that get a RELAXED posture. Everything else is hardened,
#: including an unrecognised value — see the module docstring.
LENIENT_ENVS: frozenset[str] = frozenset({"development", "test"})

#: The single laptop-only environment. Exact match, never widened.
DEVELOPMENT = "development"

#: Recognised names, for error messages and tests. Not a validation set: an unknown value is
#: hardened rather than rejected, because refusing to boot on a typo in ENV would be a worse
#: failure than running strict.
KNOWN_ENVS: frozenset[str] = frozenset({"production", "staging", "development", "test"})


def deploy_env(value: str | None = None) -> str:
    """The deploy environment, whitespace-trimmed. Defaults to ``production`` when unset.

    Deliberately **case-SENSITIVE**: ``"Development"`` is not ``"development"``. The
    lenient postures grant capability (fake runs, dev secrets, a wildcard CORS), so a
    near-miss must fail towards strict rather than be helpfully coerced. Casefolding here
    would silently turn ``ENV=Development`` on a real host into a laptop posture —
    ``tests/backend/test_hardening_residuals.py`` and ``test_fake_runs.py`` already pin
    that, and they caught exactly that mistake when this module was introduced.
    """
    if value is None:
        from .settings import _cached_settings

        raw = (
            _cached_settings.env if _cached_settings is not None else os.getenv("ENV", "production")
        )
    else:
        raw = value
    return (raw or "").strip()


def is_hardened(value: str | None = None) -> bool:
    """True when this environment must run production-grade guards.

    Fail-closed: true for ``production`` and ``staging``, and **also** for any value this
    module does not recognise. Only :data:`LENIENT_ENVS` opt out.
    """
    return deploy_env(value) not in LENIENT_ENVS


def is_development(value: str | None = None) -> bool:
    """True only for the exact ``development`` environment.

    Gates laptop-only capability (fake runs, dev secrets, reload). Never widened to include
    staging — see the module docstring.
    """
    return deploy_env(value) == DEVELOPMENT


#: Where the API sends an OAuth client to approve a connection when ``OAUTH_CONSENT_URL`` is unset.
DEFAULT_CONSENT_URL = "/oauth/consent"


def _is_https_page(value: str) -> bool:
    """An https URL with a real host and no embedded credentials (not just a string that starts with https://)."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(value)
        return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc
    except ValueError:
        return False


def check_consent_url(raw: str | None, env: str) -> str:
    """Pure consent-URL guard. The default is a path on the API host, where no consent page exists:
    a staging or production API that boots with it sends every OAuth client to a 404 and nothing
    says why (client issue #414). Hardened environments must name the app's page, over https."""
    value = (raw or "").strip() or DEFAULT_CONSENT_URL
    if is_hardened(env) and not _is_https_page(value):
        raise RuntimeError(
            "OAUTH_CONSENT_URL must be the app's consent page over https in production and "
            "staging, e.g. OAUTH_CONSENT_URL=https://app.example.com/oauth/consent "
            "(set it in Doppler)"
        )
    return value


def resolve_consent_url() -> str:
    """Env-reading wrapper around :func:`check_consent_url`. Under pytest the environment is
    treated as ``test``, as ``backend.main.resolve_cors_origins`` does."""
    env = os.getenv("ENV", "production")
    if "pytest" in sys.modules:
        env = "test"
    return check_consent_url(os.getenv("OAUTH_CONSENT_URL"), env)


def check_pii_hash_key(raw: str | None, env: str | None) -> None:
    """A hardened api, worker or mcp refuses to boot without a usable ``GTM_PII_HASH_KEY``.

    Without it every erased person's kept row and every opt-out tombstone fails closed at the first
    send (``gtm_core/keyed_hash.py``, the one home of what a missing or changed key does), and account
    deletes holding opt-outs stall at a 503: an outage found by a tenant. Refusing to boot finds it at
    the deploy instead (PRD-081 GE-R19)."""
    from .keyed_hash import MASTER_ENV, MIN_MASTER_CHARS

    if is_hardened(env) and len((raw or "").strip()) < MIN_MASTER_CHARS:
        raise RuntimeError(
            f"{MASTER_ENV} must be set to at least {MIN_MASTER_CHARS} characters in production and "
            "staging (set it in Doppler, and never rotate it: gtm_core/keyed_hash.py)"
        )


_TRUTHY: frozenset[str] = frozenset({"1", "true", "yes", "on"})


def flag_truthy(raw: str | None) -> bool:
    """The flag's one parse, shared with the boot guards so they never disagree."""
    return (raw or "").strip().lower() in _TRUTHY


def env_flag(name: str) -> bool:
    """``flag_truthy`` of the named process variable, read at call time."""
    return flag_truthy(os.environ.get(name))


#: PRD-107 SS-R8, decision SS-D1: Wave 3's trigger gate. OFF by default, and NOT turned on for a
#: single-host deployment — a worker's on-disk scratch stays the profile store until multi-host
#: scaling (PRD-108) actually needs those disks to be disposable.
EPHEMERAL_SCRATCH_ENV = "GTM_EPHEMERAL_SCRATCH"


def ephemeral_scratch() -> bool:
    """True when a workspace's scratch directory is disposable: ``workspace_profile_files`` plus
    object storage own the profile, and the run manifest lives on ``runs.manifest_json``, so a
    worker that loses its disk can still hydrate a company and resume a paused run."""
    return env_flag(EPHEMERAL_SCRATCH_ENV)


#: The object-storage trio an ephemeral-scratch stack cannot run without: the artifact route and
#: the profile-blob hydrator both read from it, and there is no second copy of the bytes.
R2_REQUIRED_FOR_EPHEMERAL_SCRATCH: tuple[str, ...] = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
)


class EphemeralScratchMisconfigured(RuntimeError):
    """``GTM_EPHEMERAL_SCRATCH=1`` with no object storage: the stack would boot and then answer
    410 for every artifact, so it refuses at boot instead — a missing ``GTM_PII_HASH_KEY``'s
    posture, not a degraded start."""


def check_ephemeral_scratch_storage(env: Mapping[str, str] | None = None) -> None:
    """Refuse to boot an ephemeral-scratch process that holds no R2 credential (PRD-107 SS-R8).

    ``deploy/docker-compose.hosted-required.yml`` cannot say this as a ``${VAR:?message}``
    requirement: compose has no conditional-required form, and making the trio unconditional there
    would force every single-host stack — the one SS-D1 keeps the gate OFF on — to hold object
    storage credentials it never uses. So the gate is enforced here, at boot, in every process that
    would read an object, which is also where it is provable without a compose run.
    """
    if not ephemeral_scratch():
        return
    source: Mapping[str, str] = os.environ if env is None else env
    missing = [n for n in R2_REQUIRED_FOR_EPHEMERAL_SCRATCH if not (source.get(n) or "").strip()]
    if missing:
        raise EphemeralScratchMisconfigured(
            f"{EPHEMERAL_SCRATCH_ENV}=1 needs object storage, and {', '.join(missing)} is not set. "
            "Next: set the R2 credential trio in this stack's secret store, or leave the gate off — "
            "an ephemeral scratch with no object store holds no second copy of any artifact."
        )


#: How tenant runs are isolated on this box, strictest first (PRD-078 / PRD-100 HC-R1.2 / PRD-108).
ISOLATION_MODES: tuple[str, ...] = ("ephemeral", "launcher", "process")

#: PRD-108 ES-R5: the sandbox-mode selector. The parse, the vocabulary and the boot guards live in
#: :mod:`gtm_core.sandbox_mode` — one home, so this module's :func:`isolation_mode` and the worker's
#: ``agent.sandbox.backend`` cannot give two answers about the same box. Re-exported here because
#: every other deploy-posture guard is read from here, and a caller should not have to know which of
#: the two modules owns which fact.
SANDBOX_MODES = sandbox_mode.SANDBOX_MODES
SANDBOX_MODE_EPHEMERAL = sandbox_mode.SANDBOX_MODE_EPHEMERAL
SANDBOX_MODE_PROCESS = sandbox_mode.SANDBOX_MODE_PROCESS
SANDBOX_MODE_LOCAL = sandbox_mode.SANDBOX_MODE_LOCAL
SANDBOX_MODE_ENV = sandbox_mode.SANDBOX_MODE_ENV
ISOLATION_MODE_ALIAS_ENV = sandbox_mode.ISOLATION_MODE_ALIAS_ENV
SANDBOX_MAX_WALL_SECONDS_ENV = sandbox_mode.SANDBOX_MAX_WALL_SECONDS_ENV
DEFAULT_SANDBOX_MAX_WALL_SECONDS = sandbox_mode.DEFAULT_SANDBOX_MAX_WALL_SECONDS
SANDBOX_CANARY_PCT_ENV = sandbox_mode.SANDBOX_CANARY_PCT_ENV
WORKER_SWEEPS_ENV = sandbox_mode.WORKER_SWEEPS_ENV
SandboxModeMisconfigured = sandbox_mode.SandboxModeMisconfigured
sandbox_max_wall_seconds = sandbox_mode.sandbox_max_wall_seconds
check_sandbox_mode = sandbox_mode.check_sandbox_mode
canary_percent = sandbox_mode.canary_percent
worker_only_refusal = sandbox_mode.worker_only_refusal
worker_sweeps_enabled = sandbox_mode.worker_sweeps_enabled


def isolation_mode() -> str:
    """The ONE derivation of the isolation mode, strictest first: ``ephemeral`` when
    ``GTM_SANDBOX_MODE=ephemeral``, else ``launcher`` when ``GTM_TENANT_LAUNCHER`` is truthy, else
    ``process``.

    The startup posture guard (``gtm_core/settings.py``), the launcher readiness check
    (``backend/state_dirs.py``), the warm-session default (``backend/session.py``) and the
    readiness route (``backend/routers/readiness.py``) all read it from here, so what readiness
    reports is what the guards decided on — never a second copy.

    ``ephemeral`` short-circuits the launcher check on purpose (PRD-108 ``EA-21``): the container IS
    the boundary, so a box running every run in a disposable ``CapDrop=ALL`` container must not be
    refused for lacking a setuid launcher it does not use. Requiring both would mean ``ephemeral``
    could never be turned on without also turning on the thing it replaces.
    """
    from .settings import _cached_settings

    environ: Mapping[str, str] = os.environ
    mode = sandbox_mode.sandbox_mode(None, environ)
    if (
        mode == SANDBOX_MODE_EPHEMERAL
        and sandbox_mode.canary_percent(environ) == sandbox_mode.FULL_CANARY_PCT
    ):
        return "ephemeral"
    if _cached_settings is not None:
        return "launcher" if _cached_settings.gtm_tenant_launcher else "process"
    if (environ.get("GTM_TENANT_LAUNCHER") or "").strip().lower() in ("1", "true"):
        return "launcher"
    return "process"


#: PRD-086 HS-R6: the owner's dated list of workspaces that may run while tenant runs share the
#: worker's OS identity (process mode). ``<uuid>:<YYYY-MM-DD>,...``; absent or blank is none.
UNISOLATED_ENV = "GTM_UNISOLATED_WORKSPACE_IDS"
#: An entry may be dated at most this many days after the boot date, so every entry is reviewed.
UNISOLATED_MAX_DAYS = 183
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class UnisolatedList:
    """The parsed list: the active ids, and each expired entry as ``(1-based position, date)``."""

    active: frozenset[uuid.UUID]
    expired: tuple[tuple[int, str], ...]


def unisolated_workspaces(raw: str | None = None, *, today: date | None = None) -> UnisolatedList:
    """THE one parse of :data:`UNISOLATED_ENV` (read from the environment when ``raw`` is None).

    An entry is active through the end of its UTC date. Raises ``ValueError`` naming the 1-based
    position (never the text) for a non-UUID, a missing or unparseable date, a date more than
    :data:`UNISOLATED_MAX_DAYS` after ``today``, an empty entry (a stray or trailing comma) or a
    duplicate id. Ids compare as parsed UUIDs, so case and braces cannot make one id look like two.
    """
    text = os.environ.get(UNISOLATED_ENV, "") if raw is None else raw
    if not text.strip():
        return UnisolatedList(frozenset(), ())
    today = today or datetime.now(UTC).date()
    active: set[uuid.UUID] = set()
    seen: set[uuid.UUID] = set()
    expired: list[tuple[int, str]] = []
    for position, entry in enumerate(text.split(","), start=1):
        ident, sep, day = entry.strip().rpartition(":")
        try:
            wid = uuid.UUID(ident.strip())
            if not sep or not _ISO_DATE.match(day.strip()):
                raise ValueError
            until = date.fromisoformat(day.strip())
        except ValueError:
            raise ValueError(
                f"{UNISOLATED_ENV} entry {position} is not <uuid>:<YYYY-MM-DD>"
            ) from None
        if until > today + timedelta(days=UNISOLATED_MAX_DAYS):
            raise ValueError(
                f"{UNISOLATED_ENV} entry {position} is dated more than {UNISOLATED_MAX_DAYS} days ahead"
            )
        if wid in seen:
            raise ValueError(f"{UNISOLATED_ENV} entry {position} repeats an earlier id")
        seen.add(wid)
        if until < today:
            expired.append((position, until.isoformat()))
        else:
            active.add(wid)
    return UnisolatedList(frozenset(active), tuple(expired))


#: PRD-104 OP-R1: the owner's list of workspaces whose runs may be handed the ``news`` server. The news DB
#: is the operator's own data, never a tenant's, so a hosted (tenant-scoped) run never gets it unless the
#: operator names the workspace here. ``<uuid>,<uuid>,...``; absent or blank is none.
NEWS_WORKSPACES_ENV = "GTM_NEWS_WORKSPACE_IDS"


def news_workspaces(raw: str | None = None) -> frozenset[uuid.UUID]:
    """THE one parse of :data:`NEWS_WORKSPACES_ENV` (read from the environment when ``raw`` is None).

    Fails CLOSED: a list with ANY malformed entry (a non-UUID, an empty entry from a stray comma)
    grants nothing and logs the 1-based position, never the text. A half-read list would grant the
    operator's news DB to whichever entries happened to parse; none is the safe reading of a typo.
    Ids compare as parsed UUIDs, so case and braces cannot make one id look like two.
    """
    text = os.environ.get(NEWS_WORKSPACES_ENV, "") if raw is None else raw
    if not text.strip():
        return frozenset()
    ids: set[uuid.UUID] = set()
    for position, entry in enumerate(text.split(","), start=1):
        try:
            ids.add(uuid.UUID(entry.strip()))
        except ValueError:
            log.warning(
                "%s entry %d is not a workspace id; the whole list is ignored (no workspace "
                "is given the news server)",
                NEWS_WORKSPACES_ENV,
                position,
            )
            return frozenset()
    return frozenset(ids)


def check_unisolated_list(
    raw: str | None, env: str | None, *, today: date | None = None, mode: str | None = None
) -> UnisolatedList:
    """The boot check of :data:`UNISOLATED_ENV` (api, worker and mcp): a malformed list stops the boot
    (``RuntimeError``, the position only); on a hardened stack one INFO line gives the counts (a WARNING
    in process mode with nothing active) and each expired entry warns. Never logs an id."""
    try:
        parsed = unisolated_workspaces(raw or "", today=today)
    except ValueError as exc:
        raise RuntimeError(f"{exc} (set it in Doppler; PRD-086 HS-R6)") from None
    if is_hardened(env):
        mode = mode or isolation_mode()
        line = (
            f"isolation={mode}; unisolated workspaces listed: "
            f"{len(parsed.active)} active, {len(parsed.expired)} expired"
        )
        if mode == "process" and not parsed.active:
            log.warning("%s — every hosted run will be refused", line)
        else:
            log.info("%s", line)
        for position, day in parsed.expired:
            log.warning(
                "unisolated workspace entry %d expired on %s; that workspace is refused",
                position,
                day,
            )
    return parsed


def check_fake_runs(raw: str | None, env: str | None) -> bool:
    """Pure ``GTM_FAKE_RUNS`` boot guard. True when scripted runs are enabled."""
    enabled = flag_truthy(raw)
    if enabled and not is_development(env):
        raise RuntimeError(
            f"GTM_FAKE_RUNS is set but ENV={env!r} — scripted runs are local-development "
            "only. Unset GTM_FAKE_RUNS, or set ENV=development on a local stack."
        )
    return enabled


def check_fake_brain(raw: str | None, env: str | None) -> bool:
    """Pure ``GTM_FAKE_BRAIN`` boot guard. True when deterministic brain seam is enabled."""
    enabled = flag_truthy(raw)
    if enabled and not is_development(env):
        raise RuntimeError(
            f"GTM_FAKE_BRAIN is set but ENV={env!r} — fake brain seam is local-development "
            "only. Unset GTM_FAKE_BRAIN, or set ENV=development on a local stack."
        )
    return enabled


def check_fake_integrations(raw: str | None, env: str | None) -> bool:
    """Pure ``GTM_FAKE_INTEGRATIONS`` boot guard. True when simulated integrations are enabled."""
    enabled = flag_truthy(raw)
    if enabled and not is_development(env):
        raise RuntimeError(
            f"GTM_FAKE_INTEGRATIONS is set but ENV={env!r} — fake integrations are local-development "
            "only. Unset GTM_FAKE_INTEGRATIONS, or set ENV=development on a local stack."
        )
    return enabled


def check_verify_bypass(raw: str | None, env: str | None) -> bool:
    """Pure ``BYPASS_INTEGRATION_VERIFY`` boot guard (#564). True when BYOK key checks are skipped.

    A skipped check reports every key valid, so outside a laptop it would save a wrong key and let
    the run fail later, mid-spend."""
    enabled = flag_truthy(raw)
    if enabled and not is_development(env):
        raise RuntimeError(
            f"BYPASS_INTEGRATION_VERIFY is set but ENV={env!r} — skipping BYOK key checks is "
            "local-development only. Unset it, or set ENV=development on a local stack."
        )
    return enabled


def resolve_api_docs_urls(
    env: str | None = None,
    enable_prod_docs: str | None = None,
) -> tuple[str | None, str | None, None]:
    """Return ``(docs_url, openapi_url, redoc_url)`` for ``backend.main.create_app`` (PRD-079 OA-R9).

    Hardened environments disable ``/v1/docs``, ``/v1/openapi.json`` and ``/redoc`` unless
    ``GTM_ENABLE_PROD_DOCS=1`` explicitly opts in. ``redoc_url`` is always ``None``.
    """
    raw_env = (
        os.getenv("ENV", "production" if "pytest" not in sys.modules else "test")
        if env is None
        else env
    )
    prod_docs = os.getenv("GTM_ENABLE_PROD_DOCS") if enable_prod_docs is None else enable_prod_docs
    if is_hardened(raw_env) and (prod_docs or "").strip() != "1":
        return None, None, None
    return "/v1/docs", "/v1/openapi.json", None


#: PRD-113 F-R0: statement that fenced worker code (PR 2a + 2b) is deployed; without ``1``,
#: executors take the single-executor session advisory lock so a second executor refuses to start.
RUN_FENCING_ENV = "GTM_RUN_FENCING"


def run_fencing_enabled(raw: str | None = None) -> bool:
    """True only when ``GTM_RUN_FENCING=1`` (exact match, PRD-113 F-R0)."""
    val = os.getenv(RUN_FENCING_ENV) if raw is None else raw
    return (val or "").strip() == "1"
