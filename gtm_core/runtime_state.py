"""Where a run's ledger truth lives: one port, three adapters (PRD-107 SS-R2 / SS-R3).

Hosted runs split runtime state across two stores — RLS Postgres (``cost_records``,
``tenant_suppression``, ``dispatch_intents``) and host-volume files (``costs.jsonl``,
``history.jsonl``, ``denials.jsonl``, ``suppression.csv``). The split *was* the bug: a spend
check globbed every profile's JSONL, and a worker write that landed only on disk was invisible to
the SQL readers. This module is the seam that closes it.

Three adapters satisfy :class:`RuntimeStatePort`, each in its own module because this one sits at
the 500-line ceiling. :func:`resolve_runtime_state` returns the right one, so a caller never needs
to know which file holds it:

  - :class:`gtm_core.runtime_state_file.JsonlSqliteRuntimeStateAdapter` — laptop / single-tenant.
    The existing local JSONL and CSV shapes, zero Docker, zero sockets.
  - :class:`gtm_core.runtime_state_relay_client.RelayHttpRuntimeStateAdapter` — a stdio MCP worker
    child, or any synchronous caller inside a hosted run. It holds no ``DATABASE_URL``; it posts to
    the loopback :mod:`agent.runtime_state_relay` and proves who it is with a ``0400`` per-run lease.
    Its caller must NOT be on the relay's own event loop — a blocking POST there would stall the
    server it is posting to. Children are separate processes, so this is the normal case; an
    in-process async caller awaits the Postgres adapter's ``a*`` methods instead.
  - :class:`gtm_core.runtime_state_pg.PostgresRuntimeStateAdapter` — the backend/worker process
    itself, writing asyncpg rows strictly inside :func:`gtm_core.db.workspace_scope`.

Two small supporting modules complete the seam: :mod:`gtm_core.runtime_state_sync` (the sync-over-
async bridge the Postgres adapter's port methods use, which refuses rather than deadlocking inside a
running loop) and — on the ``agent`` side — :mod:`agent.runtime_state_lease` (the 256-bit HMAC
capability) and :mod:`agent.state_relay_attach` (the session and stdio-child wiring).

Mode resolution is fail-closed (PRD-107 UX-13): a hardened environment with
``GTM_HOSTED_SINGLE_STORE=1`` and no ``GTM_WORKSPACE_ID`` refuses with an actionable CLI message
instead of writing local files nobody monitors.

Layering (PRD-107 EA-15): ``gtm_core`` may not import ``agent`` or ``backend``, so the relay
client here is pure stdlib (``urllib``) and the Postgres connection is duck-typed through
:mod:`gtm_core.db_protocols`. ``tach check --exact`` and the OSS-carve boundary test both hold
this.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from gtm_core.deploy_env import LENIENT_ENVS, deploy_env
from gtm_core.errors import GtmError, InvalidInput

if TYPE_CHECKING:  # type hints only — no runtime asyncpg import on this side of the seam
    from gtm_core import db_protocols

#: The loopback relay a hosted run's children post their state to.
STATE_RELAY_URL_ENV = "GTM_STATE_RELAY_URL"
#: Path of the ``0400`` per-run capability lease. A *file path*, never the token: the name carries
#: none of ``gtm_core.secret_names._SECRET_NAME``'s shapes, so it survives
#: ``CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`` (PRD-107 EA-10 / QA-9).
STATE_RELAY_LEASE_FILE_ENV = "GTM_STATE_RELAY_LEASE_FILE"
#: Turns the hosted single store on. Off (default) keeps the dual-store readers filtering
#: ``source = 'brain'`` so a backfilled row never double-sums with its on-disk twin.
HOSTED_SINGLE_STORE_ENV = "GTM_HOSTED_SINGLE_STORE"
#: The workspace a hosted process is bound to. Unset on a laptop.
WORKSPACE_ID_ENV = "GTM_WORKSPACE_ID"

#: Lease token prefix. ``sk-``-free on purpose: a loopback capability is not a credential, and a
#: secret scanner that flagged it would train operators to ignore the scanner.
LEASE_PREFIX = "gtm_rsr_"
#: The header a relay caller presents its lease in.
LEASE_HEADER = "X-GTM-Run-Lease"
#: Lease token bits — 256, matching the model-key relay's capability token.
LEASE_TOKEN_BYTES = 32

#: Genesis link of an empty audit chain. The same constant ``gtm_core.append_only`` uses, so a
#: chain migrated from JSONL to Postgres verifies against one vocabulary.
GENESIS_SHA256 = "0" * 64

_TRUTHY = frozenset({"1", "true", "yes", "on"})

#: Active run's fencing lease_epoch in this async task context (PRD-113 F-R5).
#: Supplied by the worker's RunClaim; never read from a child process payload.
_CURRENT_LEASE_EPOCH: ContextVar[int | None] = ContextVar("gtm_lease_epoch", default=None)


class RunClaimLostError(RuntimeError):
    """Base error raised when a worker discovers its run ownership claim was superseded (PRD-113 F-R4)."""


def current_lease_epoch() -> int | None:
    """Return the active run's lease_epoch in this task context, or ``None``."""
    return _CURRENT_LEASE_EPOCH.get()


@contextmanager
def bind_lease_epoch(epoch: int | None) -> Iterator[None]:
    """Bind ``epoch`` for in-process single-store cost writes and relay lease issuance."""
    token = _CURRENT_LEASE_EPOCH.set(epoch)
    try:
        yield
    finally:
        _CURRENT_LEASE_EPOCH.reset(token)


#: The pack node running in this async task context (PRD-117 CH-R4), stamped on its cost rows.
_CURRENT_NODE_ID: ContextVar[str | None] = ContextVar("gtm_node_id", default=None)


def current_node_id() -> str | None:
    """Return the pack node running in this task context, or ``None``."""
    return _CURRENT_NODE_ID.get()


@contextmanager
def bind_node_id(node_id: str | None) -> Iterator[None]:
    """Bind ``node_id`` for this node's cost writes and relay lease."""
    token = _CURRENT_NODE_ID.set(node_id)
    try:
        yield
    finally:
        _CURRENT_NODE_ID.reset(token)


class RuntimeStateUnavailable(GtmError):
    """The single store is required but this process cannot reach it.

    Fail-closed: a hosted run that cannot prove where its ledger truth lives must not quietly
    start writing files nobody monitors.
    """

    default_http_status = 500
    default_code = "service_unavailable"


class HostedSingleStoreMisconfigured(InvalidInput):
    """``GTM_HOSTED_SINGLE_STORE=1`` with no workspace to bind the store to (PRD-107 UX-13)."""


@dataclass(frozen=True)
class AuditRow:
    """One ``workspace_audit_events`` row, or its JSONL equivalent.

    ``row_sha256`` is the Postgres/relay row's own digest. In file mode the chain runs over raw
    JSONL lines instead (``gtm_core.ledger_verify`` is its verifier), so it is ``""`` there — an
    empty digest is "this chain does not carry one", never "the digest of nothing".
    """

    seq: int
    event_type: str
    payload: dict
    prev_sha256: str
    row_sha256: str
    run_id: str | None = None
    recorded_at: str | None = None


@dataclass(frozen=True)
class ClaimOutcome:
    """The answer to a dispatch claim: allowed (with its batch), or refused (with why)."""

    ok: bool
    batch_id: str | None
    reason: str | None
    overlap: tuple[str, ...] = ()
    message: str = ""


def mint_lease_token() -> str:
    """A fresh 256-bit per-run capability token (PRD-107 SS-R2)."""
    return f"{LEASE_PREFIX}{os.urandom(LEASE_TOKEN_BYTES).hex()}"


def read_lease_token(path: str | Path | None) -> str:
    """The lease token in a ``0400`` lease file, or ``""`` when there is none.

    Read from the file on every call, never cached in the environment: the token then never
    travels in an env var, so a scrub that blanks secret-shaped names cannot lose it and
    ``/proc/<pid>/environ`` never carries it.
    """
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def canonical_payload(payload: Mapping) -> str:
    """One canonical JSON spelling for an audit payload: sorted keys, no whitespace, ASCII.

    Shared by every writer and reader of the chain — the Postgres adapter, the backfill that lifts
    a JSONL ledger into it, and any verifier — so the same logical row hashes identically wherever
    it was written. Two spellings would mean two chains that each verify alone and disagree.
    """
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def row_sha256(prev_sha256: str, seq: int, event_type: str, payload: Mapping) -> str:
    """One audit row's chain link: ``sha256(prev || seq || event_type || canonical_json)``.

    Canonical JSON (sorted keys, no whitespace, ASCII) so the same logical row hashes identically
    on every writer — the relay, the direct adapter, and a verifier reading either back.
    """
    head = f"{prev_sha256}|{seq}|{event_type}|".encode()
    return hashlib.sha256(head + canonical_payload(payload).encode("utf-8")).hexdigest()


def verify_audit_chain(rows: Sequence[AuditRow]) -> list[str]:
    """Every defect in an ordered audit chain; ``[]`` when it is sound.

    Contiguity from 1, each link's ``prev_sha256``, and each carried digest — so a gap, a rewrite
    and a re-order each report differently rather than all reading as "chain broken". Rows with an
    empty ``row_sha256`` (file mode) are link-checked only; see :class:`AuditRow`.
    """
    defects: list[str] = []
    prev = GENESIS_SHA256
    for index, row in enumerate(rows, start=1):
        if row.seq != index:
            defects.append(f"seq gap: position {index} holds seq {row.seq}")
        if row.prev_sha256 != prev:
            defects.append(f"seq {row.seq}: prev_sha256 {row.prev_sha256[:12]} != {prev[:12]}")
        if row.row_sha256:
            expected = row_sha256(row.prev_sha256, row.seq, row.event_type, row.payload)
            if row.row_sha256 != expected:
                defects.append(f"seq {row.seq}: row_sha256 does not match its own contents")
        prev = row.row_sha256 or prev
    return defects


@runtime_checkable
class RuntimeStatePort(Protocol):
    """The narrow surface every runtime-state consumer codes against.

    Deliberately small: one method per *kind of state*, never one per row or per caller, so a new
    consumer cannot widen what a worker child is able to write. Bodies are ``...`` — this is a
    structural contract, never instantiated (see :mod:`gtm_core.db_protocols` for the house style).
    """

    def record_cost(self, record: Mapping) -> str:
        """One spend row. Returns its ``record_id`` (a UUID string)."""
        ...

    def unit_total(self, tool: str, unit_key: str, year_month: str | None = None) -> float:
        """A finite non-dollar unit total (a pooled lookup/credit cap) for one tool this month."""
        ...

    def run_spend_usd(self, run_id: str) -> Decimal:
        """What one run has cost: exact ``Decimal``, one indexed read."""
        ...

    def append_audit(
        self, event_type: str, payload: Mapping, *, run_id: str | None = None
    ) -> AuditRow:
        """Append one hash-chained audit row and return it."""
        ...

    def audit_rows(self, *, limit: int | None = None) -> list[AuditRow]:
        """The chain in ``seq`` order, oldest first."""
        ...

    def published_content_hashes(self) -> set[str]:
        """Content digests already committed (``published`` or ``scheduled``) for this profile."""
        ...

    def append_denial(self, record: Mapping) -> None:
        """One denied/escalated tool call, or one admission refusal."""
        ...

    def claim_dispatch(
        self,
        scope: str,
        recipients: Sequence[str],
        *,
        tool: str,
        label: str | None = None,
        provider: str = "saleshandy",
    ) -> ClaimOutcome:
        """Claim recipients for one outbound call under one lock, or refuse and say why."""
        ...

    def record_dispatch_outcome(
        self, batch_id: str, state: str, *, detail: str | None = None
    ) -> None:
        """Record a terminal outcome (``sent``, ``failed``, ``unknown``) for an owned batch."""
        ...

    def dispatch_rows(self, scope: str | None = None) -> list[dict]:
        """Dispatch-intent rows, newest first, for a reconcile or a status read."""
        ...

    def denials_summary(self, days: int = 7, recent: int = 10) -> dict:
        """Aggregate denial events over the trailing ``days`` window for this profile."""
        ...

    def month_cost_total(self, year_month: str | None = None) -> float:
        """Sum cost USD across cost records in the given ``YYYY-MM`` window."""
        ...


def _profile_of(profile: str) -> str:
    """Reject a profile segment that could escape the content root (the writers' own defence)."""
    from gtm_core.paths import _safe_segment

    return _safe_segment(profile, "profile")


def audit_row_from_mapping(raw: Mapping) -> AuditRow:
    """An :class:`AuditRow` from a relay/Postgres row mapping.

    Shared by the two hosted adapters so one wire shape has one reader: a field the relay renames
    or drops is a bug both adapters see, not two bugs that disagree.
    """
    payload = raw.get("payload")
    return AuditRow(
        seq=int(raw.get("seq") or 0),
        event_type=str(raw.get("event_type") or ""),
        payload=dict(payload) if isinstance(payload, Mapping) else {},
        prev_sha256=str(raw.get("prev_sha256") or ""),
        row_sha256=str(raw.get("row_sha256") or ""),
        run_id=raw.get("run_id"),
        recorded_at=raw.get("recorded_at"),
    )


def resolve_runtime_state(
    *,
    profile: str,
    content_root: Path | str | None = None,
    pool: db_protocols.Pool | None = None,
    workspace_id: str | None = None,
    run_id: str | None = None,
    lease_epoch: int | None = None,
    environ: Mapping[str, str] | None = None,
) -> RuntimeStatePort:
    """The adapter this process must use, resolved from its environment (PRD-107 UX-13).

    Fail-closed in both directions: a laptop never opens a socket, and a hardened process told to
    use the single store that cannot name its workspace refuses rather than writing local files no
    monitor reads. The adapters are imported lazily so this module carries no ``asyncpg`` or
    ``urllib`` client for a caller that only needs the file one.
    """
    env = dict(os.environ if environ is None else environ)
    hosted = (env.get(HOSTED_SINGLE_STORE_ENV) or "").strip().lower() in _TRUTHY
    ws_id = (workspace_id or env.get(WORKSPACE_ID_ENV) or "").strip()

    if not hosted:
        if content_root is None:
            raise RuntimeStateUnavailable(
                message=(
                    "file-mode runtime state needs a content_root: pass one, or set "
                    f"{HOSTED_SINGLE_STORE_ENV}=1 with {WORKSPACE_ID_ENV}"
                )
            )
        from gtm_core.runtime_state_file import JsonlSqliteRuntimeStateAdapter

        return JsonlSqliteRuntimeStateAdapter(Path(content_root), profile, run_id=run_id)

    if not ws_id:
        raise HostedSingleStoreMisconfigured(
            message=(
                f"{HOSTED_SINGLE_STORE_ENV}=1 is active; pass --workspace-id or invoke via the "
                f"backend API (set {WORKSPACE_ID_ENV}). Refusing to write unmonitored local "
                "ledger files in a hardened environment."
            )
        )

    relay_url = (env.get(STATE_RELAY_URL_ENV) or "").strip()
    lease_file = (env.get(STATE_RELAY_LEASE_FILE_ENV) or "").strip()
    if relay_url and lease_file:
        from gtm_core.runtime_state_relay_client import RelayHttpRuntimeStateAdapter

        return RelayHttpRuntimeStateAdapter(
            relay_url, lease_file, profile, workspace_id=ws_id, run_id=run_id
        )
    if pool is not None:
        from gtm_core.runtime_state_pg import PostgresRuntimeStateAdapter

        effective_epoch = lease_epoch if lease_epoch is not None else current_lease_epoch()
        return PostgresRuntimeStateAdapter(
            pool, ws_id, profile, run_id=run_id, lease_epoch=effective_epoch
        )
    raise RuntimeStateUnavailable(
        message=(
            f"{HOSTED_SINGLE_STORE_ENV}=1 and {WORKSPACE_ID_ENV} is set, but this process has "
            f"neither {STATE_RELAY_URL_ENV}+{STATE_RELAY_LEASE_FILE_ENV} nor a database pool."
        )
    )


def hosted_single_store(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this process must treat Postgres as the only runtime-state store."""
    env = os.environ if environ is None else environ
    return (env.get(HOSTED_SINGLE_STORE_ENV) or "").strip().lower() in _TRUTHY


def lenient_environment(environ: Mapping[str, str] | None = None) -> bool:
    """True when ``ENV`` is one of :data:`gtm_core.deploy_env.LENIENT_ENVS` (laptop posture)."""
    env = os.environ if environ is None else environ
    name = (env.get("ENV") or "").strip()
    return (name if name else deploy_env()) in LENIENT_ENVS


def child_state_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """What a spawned stdio MCP child needs to reach the single store, and nothing else.

    Forwarded by ``agent/mcp_config.py`` and ``agent/session/env.py``. No ``DATABASE_URL``: the
    point of the relay is that a worker child holds a loopback capability instead of database
    credentials. Empty when the relay is not running, so a laptop child's environment is
    byte-identical to what it was before PRD-107.
    """
    env = dict(os.environ if environ is None else environ)
    relay_url = (env.get(STATE_RELAY_URL_ENV) or "").strip()
    lease_file = (env.get(STATE_RELAY_LEASE_FILE_ENV) or "").strip()
    if not relay_url or not lease_file:
        return {}
    out = {STATE_RELAY_URL_ENV: relay_url, STATE_RELAY_LEASE_FILE_ENV: lease_file}
    for name in (WORKSPACE_ID_ENV, HOSTED_SINGLE_STORE_ENV):
        if (env.get(name) or "").strip():
            out[name] = env[name].strip()
    return out
