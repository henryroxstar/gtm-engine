"""Loopback runtime-state relay for a hosted run's children (PRD-107 SS-R2).

A stdio MCP worker child holds no ``DATABASE_URL`` — it is started by the CLI with a scrubbed
environment, and ``CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`` blanks anything secret-shaped. Before this
relay, that meant the child's spend and denials landed in ``content/<profile>/costs.jsonl`` while
the brain's landed in RLS Postgres: two stores, and a spend check that globbed every profile's file
to reconcile them (PRD-107 F-14c).

``RuntimeStateRelay`` closes that gap without handing a child a credential:

1. :meth:`issue_lease` mints a per-run capability — a **256-bit HMAC** over
   ``(workspace_id, profile, run_id, nonce)`` under a key that never leaves this process — and
   :meth:`write_lease_file` drops it in a ``0400`` file whose *path* (never its contents) travels in
   ``GTM_STATE_RELAY_LEASE_FILE``. The name matches none of ``gtm_core.secret_names``' shapes, so
   the scrub cannot lose it (PRD-107 EA-10 / QA-9).
2. The child posts to ``http://127.0.0.1:<ephemeral>`` with the token in ``X-GTM-Run-Lease``.
3. Every request re-derives the **workspace from the validated lease only**. A payload
   ``workspace_id`` that disagrees with the lease is refused ``422``; an unknown, revoked or
   badly-signed token is refused ``401`` before any socket is opened to Postgres. The payload is
   data about *what* to write, never about *whose* rows to write.

   The profile is treated differently, deliberately: it is the caller's choice *inside* the
   lease's own workspace, validated as a bare path segment. Every profile of a workspace belongs to
   one tenant, and a backend writer legitimately addresses more than one than its run's —
   ``wallet._audit`` writes the ``_billing`` pseudo-profile, ``callers/audit.record_refusal`` writes
   whichever profile the request named. Binding the profile into the *check* would have made those
   writers fail closed into a swallowed exception and silently lose the audit row, which is the
   worse outcome. The workspace — the actual tenant boundary — stays inside the HMAC.
4. Every write runs inside :func:`gtm_core.db.workspace_scope`, so FORCE RLS is in force on the
   relay's own connection too.

Two liveness properties the naive version would lose:

* **Loopback only.** A non-loopback bind address is refused at construction, so the relay can never
  become a network-facing write path into a tenant's ledgers. PRD-108 ``ES-R3`` adds a SECOND
  listener per run on an ``AF_UNIX`` socket under ``/run/gtm-relays/<run_id>/`` (``0700`` directory,
  ``0660`` socket), because a sandbox has its own network namespace and cannot reach this process's
  ``127.0.0.1``. Same handler, same lease check, no new route: the Unix socket is another way to
  reach the identical surface, not a wider one.

* **Bounded concurrency.** ``asyncio.Semaphore(4)`` caps how many relay callers hold a pool
  connection at once. ``worker``'s pool is ``BACKEND_POOL_MAX_SIZE=10``; without the bound, 16
  concurrent worker writes would hold every connection and starve ``heartbeat_loop`` and
  ``claim_loop`` — the run would be reclaimed as dead while still running (PRD-107 ST-10).

Layering: ``agent`` may import ``gtm_core`` but never ``backend`` (``tach check --exact``), so the
relay uses :mod:`gtm_core.db` and :mod:`gtm_core.runtime_state_pg` directly.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from gtm_core import db_protocols
from gtm_core.errors import InvalidInput
from gtm_core.runtime_state import LEASE_HEADER
from gtm_core.runtime_state_pg import PostgresRuntimeStateAdapter

from .runtime_state_lease import LeaseMinter, StateRelayLease
from .runtime_state_routes import ROUTES as _ROUTES
from .sandbox import uds_bridge

log = logging.getLogger(__name__)

#: Loopback addresses the relay will bind. Anything else is refused.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
#: Concurrent pool acquisitions a relay caller may hold (PRD-107 ST-10). 4 of the worker's 10.
MAX_CONCURRENT_DB_CALLS = 4

_MAX_BODY_BYTES = 4 * 1024 * 1024
_MAX_HEADER_LINES = 64
_MAX_HEADER_BYTES = 16 * 1024
_READ_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class _Request:
    """One parsed HTTP request. The lease is already authenticated before the body is buffered."""

    method: str
    path: str
    lease: StateRelayLease
    body: bytes


async def _read_headers(
    reader: asyncio.StreamReader, initial_bytes: int
) -> tuple[dict[str, str] | None, tuple[int, dict]]:
    """Read HTTP headers under the 64-line / 16 KiB cap (SBX-M1)."""
    headers: dict[str, str] = {}
    header_bytes = initial_bytes
    while True:
        line = await reader.readline()
        if line in (b"\r\n", b"\n", b""):
            return headers, (200, {})
        header_bytes += len(line)
        if len(headers) >= _MAX_HEADER_LINES or header_bytes > _MAX_HEADER_BYTES:
            return None, (431, {"error": "request headers exceed 64 lines or 16 KiB"})
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()


def _parse_content_length(headers: Mapping[str, str]) -> tuple[int | None, tuple[int, dict]]:
    try:
        length = int(headers.get("content-length") or 0)
    except ValueError:
        return None, (400, {"error": "invalid Content-Length"})
    if length < 0 or length > _MAX_BODY_BYTES:
        return None, (413, {"error": "request body exceeds 4 MiB"})
    return length, (200, {})


async def _read_request(
    reader: asyncio.StreamReader,
    validate: Callable[[str], StateRelayLease | None],
) -> tuple[_Request, tuple[int, dict]] | tuple[None, tuple[int, dict]]:
    """Parse request line and bounded headers, validate lease BEFORE buffering body (SBX-M1).

    Split out of the router so a malformed frame, oversized header block (431), or unauthenticated
    request (401) is rejected before allocating up to 4 MiB for the request body.
    """
    request_line = await reader.readline()
    if not request_line or len(request_line) > _MAX_HEADER_BYTES:
        code = 431 if len(request_line) > _MAX_HEADER_BYTES else 400
        return None, (code, {"error": "empty or oversized request line"})
    parts = request_line.decode("latin-1").split()
    if len(parts) < 2:
        return None, (400, {"error": "malformed request line"})

    headers, refusal = await _read_headers(reader, len(request_line))
    if headers is None:
        return None, refusal

    method = parts[0].upper()
    if method != "POST":
        return None, (405, {"error": "the runtime-state relay accepts POST only"})
    lease = validate(headers.get(LEASE_HEADER.lower(), ""))
    if lease is None:
        return None, (401, {"error": "invalid, revoked or unknown runtime-state lease"})

    length, refusal = _parse_content_length(headers)
    if length is None:
        return None, refusal
    body = await reader.readexactly(length) if length else b""
    return (
        _Request(method=method, path=parts[1].split("?", 1)[0], lease=lease, body=body),
        (200, {}),
    )


class RuntimeStateRelay:
    """The loopback daemon. One per worker process; leases are minted per run."""

    def __init__(
        self,
        pool: db_protocols.Pool,
        *,
        bind_host: str = "127.0.0.1",
        bind_port: int = 0,
        max_concurrent: int = MAX_CONCURRENT_DB_CALLS,
        scratch_root: Path | None = None,
    ) -> None:
        if bind_host not in LOOPBACK_HOSTS:
            raise InvalidInput(
                message=(
                    f"RuntimeStateRelay must bind strictly to a loopback address "
                    f"({sorted(LOOPBACK_HOSTS)}), got {bind_host!r}: it is a write path into "
                    "tenant ledgers and must never be network-reachable"
                )
            )
        self._pool = pool
        self._bind_host = bind_host
        self._bind_port = bind_port
        self.scratch_root = (
            scratch_root if scratch_root is not None else Path("/var/lib/gtm-scratch")
        )
        self._leases = LeaseMinter()
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._server: asyncio.Server | None = None
        #: One ``AF_UNIX`` listener per attached run, keyed by socket path (PRD-108 ES-R3).
        self._unix_servers: dict[str, asyncio.Server] = {}

    # -- lifecycle -------------------------------------------------------------------------
    async def start(self) -> None:
        """Bind and start serving. Idempotent."""
        if self._server is not None:
            return
        self._server = await asyncio.start_server(
            self._handle_client, host=self._bind_host, port=self._bind_port
        )

    @property
    def base_url(self) -> str:
        """The loopback URL to put in ``GTM_STATE_RELAY_URL``."""
        if self._server is None:
            raise InvalidInput(message="RuntimeStateRelay.base_url read before start()")
        sockets = self._server.sockets or ()
        port = int(sockets[0].getsockname()[1]) if sockets else self._bind_port
        host = "127.0.0.1" if self._bind_host == "localhost" else self._bind_host
        return f"http://{host}:{port}"

    async def attach_run_socket(self, path: Path | str, *, group: int | None = None) -> None:
        """Bind a second, per-run ``AF_UNIX`` listener for one sandbox (PRD-108 ES-R3).

        The relay is process-wide and serves every run, while the socket is per-run: the broker
        bind-mounts ``/run/gtm-relays/<run_id>`` read-only into one sandbox, so each run needs its
        own path and they all share this handler. Attaching a second socket to a running server is
        not possible with ``asyncio.start_server``, hence a second ``Server`` per run rather than a
        second address on the first.

        Idempotent on the path, so a retried launch does not leak a listener or fail on ``EADDRINUSE``.
        """
        key = str(path)
        if key in self._unix_servers:
            return
        server = await uds_bridge.serve_unix(self._handle_client, path, group=group)
        if server is not None:
            self._unix_servers[key] = server

    async def detach_run_socket(self, path: Path | str) -> None:
        """Close one run's Unix listener and unlink its socket. Idempotent; never raises."""
        server = self._unix_servers.pop(str(path), None)
        await uds_bridge.stop_unix(server)
        Path(path).unlink(missing_ok=True)

    async def close(self) -> None:
        """Revoke every lease and stop serving, on the loopback listener and every Unix one."""
        self._leases.revoke_all()
        for key, server in list(self._unix_servers.items()):
            await uds_bridge.stop_unix(server)
            Path(key).unlink(missing_ok=True)
        self._unix_servers.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- leases (the minting and validation rules live in agent.runtime_state_lease) ----------
    def issue_lease(
        self,
        workspace_id: str,
        profile: str,
        *,
        run_id: str | None = None,
        lease_epoch: int | None = None,
        node_id: str | None = None,
    ) -> StateRelayLease:
        """Mint one run's 256-bit HMAC capability, bound to its workspace, profile, and epoch."""
        return self._leases.issue(
            workspace_id, profile, run_id=run_id, lease_epoch=lease_epoch, node_id=node_id
        )

    def write_lease_file(self, lease: StateRelayLease, directory: Path | str) -> Path:
        """Put a lease's token in a ``0400`` file; return the path a child's env carries."""
        return LeaseMinter.write_lease_file(lease, directory)

    def revoke(self, lease: StateRelayLease) -> None:
        """Revoke a lease and forget it, so a post-run replay gets ``401``, not a stale write."""
        self._leases.revoke(lease)

    @property
    def active_lease_count(self) -> int:
        return self._leases.active_count

    def validate(self, presented: str) -> StateRelayLease | None:
        """The live lease a token names, or ``None`` — before any pool connection is acquired."""
        return self._leases.validate(presented)

    # -- HTTP ------------------------------------------------------------------------------
    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            status, body = await asyncio.wait_for(self._route(reader), _READ_TIMEOUT_S)
        except TimeoutError:
            status, body = 408, {"error": "request timed out"}
        except (InvalidInput, ValueError, ArithmeticError, json.JSONDecodeError) as exc:
            status, body = 422, {"error": f"bad request: {exc}"}
        except (OSError, EOFError):
            status, body = 400, {"error": "bad request"}
        except Exception:  # noqa: BLE001 — never drop the raw socket without an HTTP response (SS-C3)
            log.exception("runtime-state relay handler failed")
            status, body = 500, {"error": "internal_relay_error"}
        try:
            await self._respond(writer, status, body)
        except OSError:
            pass  # the caller hung up; nothing to report to
        finally:
            writer.close()

    async def _route(self, reader: asyncio.StreamReader) -> tuple[int, dict]:
        request, refusal = await _read_request(reader, self.validate)
        if request is None:
            return refusal
        scoped, payload, refusal = self._authenticate(request)
        if scoped is None:
            return refusal
        handler = _ROUTES.get(request.path)
        if handler is None:
            return 404, {"error": f"no runtime-state endpoint at {request.path}"}
        return await handler(self, scoped, payload)

    def _authenticate(
        self, request: _Request
    ) -> tuple[StateRelayLease | None, dict, tuple[int, dict]]:
        """Validate payload JSON and tenant scope against the pre-authenticated lease.

        Authentication happens before the body is buffered, parsed, or sent to any pool acquisition:
        ``_read_request`` validates the HMAC lease header first so an unauthenticated caller can
        neither allocate a 4 MiB request buffer nor make this process touch the database.

        The WORKSPACE comes from the validated lease and nowhere else. The profile is the caller's
        own choice inside that workspace — a backend writer legitimately addresses ``_billing`` or
        whichever profile a request named — and is validated as a bare path segment so it cannot
        escape the content root.
        """
        refuse = (None, {})
        lease = request.lease
        try:
            payload = json.loads(request.body or b"{}")
        except ValueError:
            return (*refuse, (400, {"error": "body is not JSON"}))
        if not isinstance(payload, dict):
            return (*refuse, (422, {"error": "body must be a JSON object"}))
        if conflict := _scope_conflict(lease, payload):
            return (
                *refuse,
                (422, {"error": f"payload {conflict} disagrees with the run lease"}),
            )
        try:
            return lease.with_profile(_scoped_profile(lease, payload)), payload, (200, {})
        except ValueError as exc:
            return (*refuse, (422, {"error": str(exc)}))

    @staticmethod
    async def _respond(writer: asyncio.StreamWriter, status: int, body: Mapping) -> None:
        blob = json.dumps(dict(body), default=str).encode("utf-8")
        reason = _STATUS_TEXT.get(status, "OK" if status < 400 else "Error")
        head = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(blob)}\r\n"
            f"Connection: close\r\n\r\n"
        )
        writer.write(head.encode("latin-1") + blob)
        await writer.drain()

    def _adapter(self, lease: StateRelayLease) -> PostgresRuntimeStateAdapter:
        """The adapter for one request: built from the LEASE, never from the payload."""
        return PostgresRuntimeStateAdapter(
            self._pool,
            lease.workspace_id,
            lease.profile,
            run_id=lease.run_id,
            lease_epoch=lease.lease_epoch,
            node_id=lease.node_id,
        )

    async def _guarded[T](
        self,
        lease: StateRelayLease,
        work: Callable[[PostgresRuntimeStateAdapter], Awaitable[T]],
    ) -> T:
        """Run one DB operation under the concurrency bound (PRD-107 ST-10)."""
        async with self._semaphore:
            return await work(self._adapter(lease))


_STATUS_TEXT = {
    200: "OK",
    400: "Bad Request",
    401: "Unauthorized",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    413: "Payload Too Large",
    422: "Unprocessable Entity",
    431: "Request Header Fields Too Large",
    500: "Internal Server Error",
}


def _scope_conflict(lease: StateRelayLease, payload: Mapping) -> str | None:
    """The field a payload tried to re-aim at another tenant, or ``None``.

    Only ``workspace_id`` is a security boundary, and it is checked strictly: a payload naming a
    different workspace than its lease carries is refused ``422`` rather than ignored, so a spoof is
    a visible refusal and never a silent write into someone else's rows. The lease's HMAC covers the
    workspace, so no caller can produce a token that says otherwise.

    ``profile_name`` is NOT a boundary — every profile of a workspace belongs to one tenant, and a
    backend writer legitimately addresses more than one (``wallet._audit`` writes ``_billing``). It
    is taken from the payload and validated as a bare path segment by :func:`_scoped_profile`.
    """
    presented = payload.get("workspace_id")
    if presented is not None and str(presented) != lease.workspace_id:
        return "workspace_id"
    return None


def _scoped_profile(lease: StateRelayLease, payload: Mapping) -> str:
    """The profile this request writes, validated as a bare segment.

    Raises ``ValueError`` (answered ``422``) for anything that could escape the profile directory —
    the same guard every other writer of ``content/<profile>/`` applies.
    """
    from gtm_core.paths import _safe_segment

    presented = payload.get("profile_name")
    if presented is None or str(presented) == lease.profile:
        return lease.profile
    name = _safe_segment(str(presented), "profile_name")
    if lease.run_id and name.startswith("_"):
        raise InvalidInput(message=f"run lease cannot address reserved profile {name!r}")
    return name


_relay_singleton: RuntimeStateRelay | None = None


async def start_runtime_state_relay(pool: db_protocols.Pool) -> RuntimeStateRelay:
    """Start (once) the process-wide relay for ``pool`` and return it.

    Called by the worker at boot when the single store is on. Starting it is an ``await`` because
    the bind happens on the running loop — which is also why a session that finds no relay simply
    gets no lease rather than trying to start one from ``asyncio.to_thread``.
    """
    global _relay_singleton  # noqa: PLW0603 — one process-wide relay, mirroring get_model_key_relay
    if _relay_singleton is None:
        relay = RuntimeStateRelay(pool)
        await relay.start()
        _relay_singleton = relay
    return _relay_singleton


def get_runtime_state_relay() -> RuntimeStateRelay | None:
    """The process-wide relay, or ``None`` when this process never started one.

    ``None`` is the laptop and the API-only case: a session then keeps writing local ledgers, and
    no lease file is created. Never starts a relay as a side effect — binding a socket from a
    thread with no running loop would fail obscurely instead of declining cleanly.
    """
    return _relay_singleton


async def stop_runtime_state_relay() -> None:
    """Close and clear the process-wide runtime-state relay. Idempotent (SS-C1)."""
    global _relay_singleton  # noqa: PLW0603 — mirrors start_runtime_state_relay
    relay = _relay_singleton
    _relay_singleton = None
    if relay is not None:
        await relay.close()
