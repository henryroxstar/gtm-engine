"""The wire between the worker's network namespace and a sandbox's (PRD-108 ES-R3).

A sandbox on ``NetworkMode="none"`` or on the ``br-gtm-sbx`` bridge cannot reach the worker's
``127.0.0.1``: loopback is per-namespace, and the host firewall drops RFC1918 from the bridge. Two
things are shared with it instead, and this module owns both halves of each.

**1. The relay sockets, host side.** ``ModelKeyRelay`` and ``RuntimeStateRelay`` each bind a second
listener on an ``AF_UNIX`` socket inside ``/run/gtm-relays/<run_id>/``, which the broker bind-mounts
read-only at ``/run/gtm-relay`` (PRD-108 ``EA-20``: the relay directory is deliberately OUTSIDE the
scratch tree the run may write). :func:`bind_unix_socket` is the one place that bind happens, and it
carries the lesson ``deploy/sandboxd/server.py`` learned the hard way: an ``AF_UNIX`` socket is born
``0777 & ~umask``, so under a normal host umask of ``022`` it is created world-connectable and a
later ``chmod`` only closes a window that already existed. On Linux ``connect(2)`` permission on an
``AF_UNIX`` path is checked against the **socket inode mode**, so the umask is narrowed *around the
bind* and the socket is ``0660`` from the instant it exists. The directory is ``0700`` for the same
reason: a ``0755`` directory lets any local uid reach the socket's path and try, and the socket mode
then becomes the only thing standing between them and a capability relay.

**2. The fixed ports, sandbox side.** :class:`RelayBridge` runs INSIDE the sandbox (started by
``/usr/local/bin/gtm-sandbox-init``) and listens on three deterministic loopback ports, forwarding
each to one socket in the read-only relay mount. Deterministic is the property that matters: the
URLs written into ``/run/gtm-relay/mcp.json`` are then the same for every run, so nothing per-run
has to be templated into a file the run can read, and a port the worker happened to get from the
kernel is never a secret a sandbox has to be told (``QA-17``).

Neither half is §R6 egress. Both are local IPC: one is a Unix socket between two processes on the
same host, the other is a loopback splice inside a single network namespace. Neither names a
hostname, a port on a remote machine, or a third-party processor.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread

#: The three fixed ports the bridge listens on inside a sandbox. Chosen from the dynamic range's
#: edge so they are unlikely to collide with anything a run starts for itself, and pinned so
#: ``mcp.json`` never has to be templated per run (PRD-108 ``QA-17``).
SANDBOX_MODEL_PORT = 18080
SANDBOX_DEEPSEEK_PORT = 18081
SANDBOX_STATE_PORT = 18082

SANDBOX_LOOPBACK = "127.0.0.1"

#: Where the broker mounts the relay directory inside a sandbox. Mirrors
#: ``deploy/sandboxd/limits.RELAY_MOUNT``; duplicated as a literal rather than imported because
#: ``deploy/sandboxd`` ships alone in its own image and is not an importable package of the engine.
SANDBOX_RELAY_MOUNT = Path("/run/gtm-relay")

#: The socket filenames inside the relay directory. ``model.sock`` carries the Anthropic relay,
#: ``deepseek.sock`` the DeepSeek one, ``state.sock`` the runtime-state relay and its sidecar
#: endpoints (PRD-108 ES-R3).
MODEL_SOCKET_NAME = "model.sock"
DEEPSEEK_SOCKET_NAME = "deepseek.sock"
STATE_SOCKET_NAME = "state.sock"

#: Directory and socket modes. ``0750`` when created locally (or ``02770`` when prepared by
#: ``sandboxd`` as ``10002:10002``) and ``0660`` on the socket so the sandbox (``10002:10002``) can
#: traverse and connect via the shared group without world bits ever opening (SBX-C2, SBX-H6b).
RELAY_DIR_MODE = 0o750
RELAY_SOCKET_MODE = 0o660
#: ``0777 & ~0117 == 0660``. Narrowed for the bind alone and restored immediately after.
RELAY_SOCKET_UMASK = 0o117
#: Serializes process-wide ``os.umask`` changes across concurrent worker run binds (SBX-H6b).
_UMASK_LOCK = Lock()

#: ``AF_UNIX`` caps ``sun_path`` at 108 bytes on Linux and 104 on macOS, and the resulting
#: ``OSError`` names neither the limit nor the fix. Checked before the bind so the message does.
_SUN_PATH_LIMIT = 104

#: The sidecar routes the state relay exposes to a sandbox, and the base URL that reaches them.
#: A sandbox uses these INSTEAD of an internal renderer address or a news DSN (PRD-108 ``FD-16``).
SIDECAR_NEWS_QUERY_PATH = "/v1/sidecar/news-query"
SIDECAR_DECK_RENDER_PATH = "/v1/sidecar/deck-render"
SIDECAR_MOTION_RENDER_PATH = "/v1/sidecar/motion-render"

_ClientCb = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


def sandbox_state_base_url() -> str:
    """The base URL a sandbox uses for the state relay and its sidecar routes."""
    return f"http://{SANDBOX_LOOPBACK}:{SANDBOX_STATE_PORT}"


def sandbox_model_base_url() -> str:
    """The base URL a sandbox uses for the Anthropic model relay."""
    return f"http://{SANDBOX_LOOPBACK}:{SANDBOX_MODEL_PORT}"


def sandbox_deepseek_base_url() -> str:
    """The base URL a sandbox uses for the DeepSeek model relay."""
    return f"http://{SANDBOX_LOOPBACK}:{SANDBOX_DEEPSEEK_PORT}"


def relay_socket_path(relay_dir: Path | str, name: str) -> Path:
    """One relay socket's path under ``relay_dir``.

    ``name`` is checked against the closed set of three rather than joined blindly: the relay
    directory is a path the broker created, but the filename comes from this module's callers, and a
    name containing ``/`` or ``..`` would put a socket somewhere the ``0700`` directory mode does
    not govern.
    """
    if name not in (MODEL_SOCKET_NAME, DEEPSEEK_SOCKET_NAME, STATE_SOCKET_NAME):
        raise RelaySocketNameError(f"{name!r} is not one of the three relay socket names")
    return Path(relay_dir) / name


class RelaySocketNameError(ValueError):
    """A relay socket was named from outside the closed set of three.

    A subclass rather than a bare ``ValueError`` so a caller can catch this specific mistake (a
    programming error in whoever built the path) separately from a socket that failed to bind.
    """


class RelaySocketError(OSError):
    """A relay socket could not be bound. Raised, never defaulted around.

    A relay that silently lost its Unix listener is a sandbox with no way to reach the model API and
    no way to write a ledger row — which presents as a hung run, not as a missing socket. Failing
    the launch is the cheaper diagnosis and the safer posture.
    """


def bind_unix_socket(path: Path | str, *, group: int | None = None) -> socket.socket:
    """Bind and listen on ``path``, born at :data:`RELAY_SOCKET_MODE`, in a ``0700`` directory.

    The umask is narrowed around ``bind`` and restored in a ``finally``, so the socket never exists
    at a looser mode than its shipped one. ``umask`` is process-wide; that is safe here because this
    runs on a relay's startup path, where nothing else in the process is creating files. The
    explicit ``chmod`` afterwards is kept as a SECOND line, not as the mechanism: it repairs a stale
    socket file the bind did not create, and it makes the intended mode readable at the call site.
    """
    target = Path(path)
    encoded = str(target).encode("utf-8")
    if len(encoded) > _SUN_PATH_LIMIT:
        raise RelaySocketError(
            f"{target} is too long for an AF_UNIX path (the kernel limit is 108 bytes, "
            f"{len(encoded)} given): shorten the relay directory, not the filename"
        )
    parent = target.parent
    # Only create and mode the parent directory when it does not exist yet: under VFS ownership
    # inversion (SBX-C2), sandboxd (10002:10002) prepares the per-run relay directory at 02770
    # beforehand, so calling os.chmod from worker uid 10001 would fail with EPERM while leaving
    # world bits closed on both paths (0750 locally, 02770 when broker-prepared).
    if not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- local fallback 0o750 has no world bits; broker-prepared dir is 0o2770
        os.chmod(parent, RELAY_DIR_MODE)
    target.unlink(missing_ok=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with _UMASK_LOCK:
        previous_umask = os.umask(RELAY_SOCKET_UMASK)
        try:
            sock.bind(str(target))
        except OSError as exc:
            sock.close()
            raise RelaySocketError(f"cannot bind the relay socket {target}: {exc}") from exc
        finally:
            os.umask(previous_umask)
    try:
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- 0o660 group-shared UDS between worker and sandbox; no world bits
        os.chmod(target, RELAY_SOCKET_MODE)
        if group is not None and os.stat(target).st_gid != group:
            os.chown(target, os.geteuid(), group)
        sock.listen(128)
    except OSError as exc:
        sock.close()
        target.unlink(missing_ok=True)
        raise RelaySocketError(
            f"cannot hand the relay socket {target} to its group: {exc}"
        ) from exc
    return sock


async def serve_unix(
    client_connected_cb: _ClientCb,
    path: Path | str | None,
    *,
    group: int | None = None,
) -> asyncio.Server | None:
    """Serve ``client_connected_cb`` on a Unix socket, or return ``None`` when ``path`` is None.

    ``None`` is the laptop and API-only case, where there is no sandbox to reach the relay and
    binding a socket under ``/run`` would fail on permissions for no benefit. Callers therefore add
    one line, not a branch: ``self._unix = await serve_unix(self._handle_client, path)``.
    """
    if path is None:
        return None
    sock = bind_unix_socket(path, group=group)
    try:
        return await asyncio.start_server(client_connected_cb, sock=sock)
    except BaseException:
        sock.close()
        Path(path).unlink(missing_ok=True)
        raise


async def stop_unix(server: asyncio.Server | None) -> None:
    """Close a Unix listener. ``None`` in, ``None`` out, so ``close()`` stays one line."""
    if server is None:
        return
    server.close()
    with contextlib.suppress(OSError):
        await server.wait_closed()


# ── The threaded (``http.server``) relays ───────────────────────────────────────────────────────


def serve_unix_http(
    handler: type,
    path: Path | str,
    *,
    server_attrs: Mapping[str, object] | None = None,
    group: int | None = None,
) -> ThreadingHTTPServer:
    """Serve an ``http.server`` handler class on a Unix socket, in its own daemon thread.

    The threaded twin of :func:`serve_unix`, for the relays built on ``ThreadingHTTPServer`` rather
    than ``asyncio``. The handler class is passed in and the server attributes are set on a
    generated subclass, which is how ``deploy/sandboxd/server.py`` hands its broker to a handler and
    how ``agent.model_key_relay`` hands its relay to ``_RelayHandler``: the handler reads
    ``self.server.<attr>``, so the attribute belongs on the server, not on the handler.

    The bind is delegated to :func:`bind_unix_socket`, so the umask dance and the resulting mode
    have exactly ONE home in this module — a second copy here is a second place for the birth mode
    to drift back to the host umask, which is the bug this design exists to prevent.
    """
    target = Path(path)
    encoded = str(target).encode("utf-8")
    if len(encoded) > _SUN_PATH_LIMIT:
        raise RelaySocketError(
            f"{target} is too long for an AF_UNIX path (the kernel limit is 108 bytes, "
            f"{len(encoded)} given)"
        )
    server_class = type(
        "UnixRelayServer",
        (ThreadingHTTPServer,),
        {"address_family": socket.AF_UNIX, "daemon_threads": True, **(server_attrs or {})},
    )
    # Constructed UNBOUND and then handed the socket :func:`bind_unix_socket` created. Besides
    # keeping one home for the birth mode, it avoids a suppression: ``TCPServer`` types its address
    # as an AF_INET tuple, so passing an AF_UNIX path to the constructor would not type-check even
    # though ``socketserver`` accepts it at runtime.
    server = server_class(("", 0), handler, bind_and_activate=False)
    server.socket.close()
    try:
        server.socket = bind_unix_socket(target, group=group)
    except RelaySocketError:
        server.server_close()
        raise
    Thread(target=server.serve_forever, name=f"gtm-relay-{target.name}", daemon=True).start()
    return server


def stop_unix_http(server: ThreadingHTTPServer | None, path: Path | str | None = None) -> None:
    """Stop a threaded Unix listener and unlink its socket. Idempotent; never raises."""
    if server is None:
        return
    server.shutdown()
    server.server_close()
    if path is not None:
        Path(path).unlink(missing_ok=True)


# ── The sandbox side ────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BridgeRoute:
    """One fixed port and the relay socket it forwards to."""

    port: int
    socket_path: Path
    label: str


def default_routes(relay_dir: Path | str = SANDBOX_RELAY_MOUNT) -> tuple[BridgeRoute, ...]:
    """The three routes the bridge installs, in port order.

    Returned as data so a test can assert the whole mapping — port, socket, label — without binding
    anything, and so adding a fourth relay is one line here rather than one branch per caller.
    """
    root = Path(relay_dir)
    return (
        BridgeRoute(SANDBOX_MODEL_PORT, root / MODEL_SOCKET_NAME, "model"),
        BridgeRoute(SANDBOX_DEEPSEEK_PORT, root / DEEPSEEK_SOCKET_NAME, "deepseek"),
        BridgeRoute(SANDBOX_STATE_PORT, root / STATE_SOCKET_NAME, "state"),
    )


_SPLICE_CHUNK = 65536


async def _splice(
    source: asyncio.StreamReader, sink: asyncio.StreamWriter, *, half_close: bool
) -> None:
    """Copy one direction until EOF, then signal the peer if the protocol allows it.

    ``half_close`` matters for HTTP/1.1 with ``Connection: close``: the relays answer and close, so
    a splice that tore down both directions on the first EOF would truncate a response still in
    flight. ``write_eof`` lets the far end finish writing.
    """
    try:
        while True:
            chunk = await source.read(_SPLICE_CHUNK)
            if not chunk:
                break
            sink.write(chunk)
            await sink.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        with contextlib.suppress(OSError, AttributeError):
            if half_close:
                sink.write_eof()


class RelayBridge:
    """The sandbox-side TCP↔UDS forwarder: three fixed loopback ports onto three relay sockets.

    Bytes are spliced, never parsed. The bridge does not know whether a frame is an Anthropic SSE
    chunk, a state-relay POST or a sidecar render request, and that is the property that keeps it out
    of the security argument: it cannot widen a relay's route allowlist, rewrite a lease header, or
    invent an endpoint, because it never looks. What it adds is reachability across a namespace
    boundary and nothing else.

    One task pair per connection, cancelled when either side ends, so a client that opens a socket
    and never writes cannot hold a descriptor past the sandbox's own ``nofile`` rlimit.
    """

    def __init__(self, routes: tuple[BridgeRoute, ...] = default_routes()) -> None:
        self.routes = routes
        self._servers: list[asyncio.Server] = []

    async def start(self) -> list[int]:
        """Bind every route and return the ports now listening.

        A route whose socket is absent is skipped rather than fatal: a relay that declined to bind
        (no ``--unix-path`` on a laptop) leaves a bridge with one fewer port, and a sandbox that
        then cannot reach it fails on its own request instead of on the bridge's boot.
        """
        bound: list[int] = []
        for route in self.routes:
            if not route.socket_path.exists():
                continue
            server = await asyncio.start_server(
                _make_handler(route.socket_path),
                host=SANDBOX_LOOPBACK,
                port=route.port,
            )
            self._servers.append(server)
            bound.append(route.port)
        return bound

    async def serve_forever(self) -> None:
        """Run until cancelled. Used by ``gtm-sandbox-init``."""
        if not self._servers:
            raise RelaySocketError(
                "no relay socket was present to bridge, so no fixed port is listening: the relay "
                f"directory {SANDBOX_RELAY_MOUNT} is empty or was not mounted"
            )
        await asyncio.gather(*(server.serve_forever() for server in self._servers))

    async def close(self) -> None:
        for server in self._servers:
            server.close()
        for server in self._servers:
            with contextlib.suppress(OSError):
                await server.wait_closed()
        self._servers.clear()


def _make_handler(socket_path: Path) -> _ClientCb:
    """The per-connection handler for one route, closing over its socket path."""

    async def handle(
        client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter
    ) -> None:
        try:
            upstream_reader, upstream_writer = await asyncio.open_unix_connection(str(socket_path))
        except OSError:
            client_writer.close()
            return
        tasks = (
            asyncio.create_task(_splice(client_reader, upstream_writer, half_close=True)),
            asyncio.create_task(_splice(upstream_reader, client_writer, half_close=True)),
        )
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            for writer in (upstream_writer, client_writer):
                with contextlib.suppress(OSError):
                    writer.close()

    return handle
