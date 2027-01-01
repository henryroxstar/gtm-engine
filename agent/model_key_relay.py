"""Loopback model-credential capability relay for tenant runs (PRD-078 TI-R13 / PRD-100 HC-R1.3, #823).

A tenant run's CLI subprocess runs inside the workspace tree (under ``gtm-launch`` UID ``20000..29999``).
Even with ``CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1``, the CLI process itself had to hold ``ANTHROPIC_API_KEY``
in its own environment until this relay: any escape into the CLI's own ``/proc/self/environ`` or process
memory would recover the platform's master Anthropic key.

``ModelKeyRelay`` keeps the real ``ANTHROPIC_API_KEY`` / ``ANTHROPIC_AUTH_TOKEN`` inside the parent worker
process (UID ``10001``) and binds a ``ThreadingHTTPServer`` strictly to ``127.0.0.1:0``:

1. ``issue_lease(...)`` mints a single-run 256-bit capability token (``sk-ant-relay-<64hex>``).
2. ``agent/session.py`` sets ``ANTHROPIC_BASE_URL`` to ``http://127.0.0.1:<port>``, ``ANTHROPIC_API_KEY``
   to ``lease.token``, and blanks ``ANTHROPIC_AUTH_TOKEN`` and ``CLAUDE_CODE_OAUTH_TOKEN`` in the tenant
   CLI's environment.
3. On each request, the relay checks ``x-api-key`` / ``Authorization: Bearer`` in constant time
   (:func:`hmac.compare_digest`), rejects unknown or revoked tokens with ``401`` before opening any
   upstream socket, strips the capability token, injects the real upstream credential, and streams response
   chunks immediately without buffering SSE frames.
4. ``lease.revoke()`` runs in ``stream_brain_messages`` ``finally:`` and ``AgentSession.close()``.

PRD-108 ``ES-R3`` adds a second listener per run: :meth:`ModelKeyRelay.attach_run_socket` binds
``/run/gtm-relays/<run_id>/model.sock`` (``0700`` directory, ``0660`` socket, group ``10002``),
which the sandbox broker bind-mounts read-only at ``/run/gtm-relay``. A sandbox has its own
network namespace and cannot reach ``127.0.0.1:<port>`` in this one; the Unix socket is the way
in, and it reaches the identical handler, so the capability token, the path allowlist and the
credential injection are unchanged and no key ever crosses the boundary.

PRD-109 ``FS-R2`` changes how the upstream half is spoken to, and moves it into two siblings so this
file stays under its §R10 cap: :mod:`agent.model_relay_pool` owns the idle-capped keep-alive sockets
that replace the fresh TLS handshake every turn used to cost, and :mod:`agent.model_relay_upstream`
owns the attempt loop — Cloudflare AI Gateway headers, multi-key failover scoped to Anthropic leases
only, and the platform cooldown published when every key comes back ``429``. Reading the client's
request body moved to :mod:`agent.model_relay_request`. What stays here is the capability itself:
minting, matching and revoking leases, and the client-facing streaming.
"""

from __future__ import annotations

import hmac
import http.client
import json
import re
import secrets
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

from gtm_core.errors import InvalidInput

from . import model_relay_upstream
from .model_relay_pool import UpstreamPool, shared_pool
from .model_relay_request import RelayBodyTooLargeError, read_request_body
from .model_relay_upstream import Gateway, LeaseFacts, UpstreamTarget
from .sandbox import uds_bridge

TOKEN_PREFIX = "sk-ant-relay-"  # nosec B105 — capability token prefix, not a credential
DEFAULT_UPSTREAM_URL = "https://api.anthropic.com"
_ALLOWED_MESSAGES_PATHS = frozenset({"/v1/messages", "/v1/messages/count_tokens"})
_SAFE_QUERY_RE = re.compile(r"^[A-Za-z0-9_.~=&%-]*$")
_LOOPBACK_HOST = "127.0.0.1"
_CLIENT_TIMEOUT_S = 60.0
_STREAM_CHUNK_BYTES = 4096
# Bounds concurrent 32 MiB requests while accommodating the 24-turn FS-T3 concurrency floor (SBX-L4).
_MAX_INFLIGHT_REQUESTS = 32

_HOP_BY_HOP_HEADERS = frozenset(
    "connection keep-alive proxy-authenticate proxy-authorization te trailers transfer-encoding upgrade".split()
)
_STRIP_REQUEST_HEADERS = _HOP_BY_HOP_HEADERS | frozenset(
    {"host", "content-length", "x-api-key", "authorization"}
)


@dataclass
class RelayLease:
    """One per-run capability token bound to upstream Anthropic credentials."""

    token: str
    base_url: str
    upstream_url: str
    api_key: str = field(repr=False, default="")
    auth_token: str = field(repr=False, default="")
    allowed_paths: frozenset[str] = field(default=_ALLOWED_MESSAGES_PATHS)
    #: PRD-109 ``FS-R2``: which provider this lease talks to, which fallback keys it may present,
    #: and what the AI Gateway headers should say. ``repr=False`` because it carries the gateway
    #: token. One field rather than four so a lease cannot be constructed half-scoped.
    facts: LeaseFacts = field(repr=False, default_factory=LeaseFacts)
    _relay: ModelKeyRelay | None = field(repr=False, default=None)
    _revoked: bool = field(default=False, init=False)
    _extra_leases: list[RelayLease] = field(default_factory=list, repr=False, init=False)

    def revoke(self) -> None:
        """Idempotently revoke this lease so subsequent requests receive HTTP 401."""
        self._revoked = True
        if self._relay is not None:
            self._relay.revoke_token(self.token)
        for extra in list(self._extra_leases):
            extra.revoke()


def _extract_presented_token(headers: object) -> str:
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return ""
    api_key = str(getter("x-api-key") or "").strip()
    if api_key:
        return api_key
    auth = str(getter("Authorization") or getter("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


class _RelayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    #: PRD-109 ``FS-R2``: one process-wide relay serves every concurrent model turn of every run on
    #: this worker, and ``socketserver``'s default backlog of 5 resets tenant CLIs that connect while
    #: the accept loop is busy. Observed, not predicted: 24 simultaneous turns were refused at
    #: ``connect()`` with ECONNRESET before any pool behaviour was reached. The backlog only has to
    #: cover the burst between the kernel accepting a connection and this server's thread taking it.
    request_queue_size = 128

    def __init__(self, bind_host: str, bind_port: int, relay: ModelKeyRelay) -> None:
        if bind_host != _LOOPBACK_HOST:
            raise InvalidInput(
                message=f"ModelKeyRelay must bind strictly to {_LOOPBACK_HOST}, got {bind_host!r}"
            )
        self.relay = relay
        super().__init__((bind_host, bind_port), _RelayHandler)


class _RelayHandler(BaseHTTPRequestHandler):
    protocol_version: ClassVar[str] = "HTTP/1.1"
    _headers_sent: bool = False

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(_CLIENT_TIMEOUT_S)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Never log paths or headers that might carry auth metadata.
        return

    def _send_json_error(self, status: int, err_type: str, message: str) -> None:
        payload = json.dumps(
            {"type": "error", "error": {"type": err_type, "message": message}}
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self._headers_sent = True
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()
        self.close_connection = True

    def _stream_upstream_response(self, resp: http.client.HTTPResponse) -> None:
        self.send_response(resp.status)
        upstream_cl: str | None = None
        for rk, rv in resp.getheaders():
            rk_low = rk.lower()
            if rk_low in _HOP_BY_HOP_HEADERS:
                continue
            if rk_low == "content-length":
                upstream_cl = rv
                continue
            self.send_header(rk, rv)

        if upstream_cl is not None:
            self.send_header("Content-Length", upstream_cl)
            self.send_header("Connection", "close")
            self._headers_sent = True
            self.end_headers()
            while True:
                chunk = resp.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        else:
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self._headers_sent = True
            self.end_headers()
            read_chunk = getattr(resp, "read1", resp.read)
            while True:
                chunk = read_chunk(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii") + chunk + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        self.close_connection = True

    def _build_upstream_headers(
        self, lease: RelayLease, host_netloc: str, content_len: int
    ) -> dict[str, str]:
        out_headers: dict[str, str] = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in _STRIP_REQUEST_HEADERS or kl.startswith("cf-aig-"):
                continue
            k.encode("ascii")
            v.encode("latin-1")
            out_headers[k] = v
        out_headers["Host"] = host_netloc
        out_headers["Content-Length"] = str(content_len)
        if lease.api_key:
            out_headers["x-api-key"] = lease.api_key
        if lease.auth_token:
            out_headers["Authorization"] = f"Bearer {lease.auth_token}"
        return out_headers

    def _forward_to_upstream(
        self,
        pool: UpstreamPool,
        lease: RelayLease,
        scheme: str,
        host: str,
        port: int,
        target_path: str,
        body: bytes,
        headers: dict[str, str],
    ) -> None:
        """Send one turn upstream through the pooled, failing-over attempt loop (PRD-109 ``FS-R2``).

        The socket, the credential sequence, the ``cf-aig-*`` headers and the fleet cooldown all live
        in :mod:`agent.model_relay_upstream`; what stays here is the client-facing half — streaming
        the response back and turning "no response at all" into the 502 the CLI expects. A response
        that DID arrive, including a final ``429`` after every key was refused, is streamed through
        untouched so the CLI sees the provider's own status and backs off on its own schedule.
        """
        try:
            model_relay_upstream.send(
                pool=pool,
                target=UpstreamTarget(scheme=scheme, host=host, port=port, path=target_path),
                method=self.command or "POST",
                body=body,
                headers=headers,
                facts=lease.facts,
                stream=self._stream_upstream_response,
                api_key=lease.api_key,
                auth_token=lease.auth_token,
            )
        except (OSError, http.client.HTTPException, UnicodeError):
            if not self._headers_sent:
                self._send_json_error(502, "api_error", "upstream model API unreachable")
            else:
                self.close_connection = True

    def _handle(self) -> None:
        self._headers_sent = False
        # Guarded on the server carrying a REAL relay, not on the server's class: PRD-108 ES-R3 adds
        # a second listener per run, built by `uds_bridge.serve_unix_http` as a generated
        # ``ThreadingHTTPServer`` subclass with ``relay`` set on it. An ``isinstance(_RelayServer)``
        # check here answered that listener with a 500 "misconfigured" instead of running the
        # identical lease check — measured, not predicted. What matters is that a relay is present;
        # a server without one is the misconfiguration this refuses.
        relay = getattr(self.server, "relay", None)
        if not isinstance(relay, ModelKeyRelay):
            self._send_json_error(500, "api_error", "relay server misconfigured")
            return
        lease = relay.lookup_lease(_extract_presented_token(self.headers))
        if lease is None:
            self._send_json_error(
                401, "authentication_error", "invalid or revoked relay capability token"
            )
            return
        clean_path, sep, raw_query = self.path.partition("?")
        if clean_path not in lease.allowed_paths or (
            sep and not _SAFE_QUERY_RE.fullmatch(raw_query)
        ):
            self._send_json_error(
                404, "not_found_error", "relay permits POST /v1/messages* endpoints only"
            )
            return
        if not relay.inflight.acquire(blocking=False):
            self._send_json_error(503, "overloaded_error", "model key relay saturated")
            return
        try:
            self._handle_admitted(relay, lease, clean_path, sep, raw_query)
        finally:
            relay.inflight.release()

    def _handle_admitted(
        self, relay: ModelKeyRelay, lease: RelayLease, clean_path: str, sep: str, raw_query: str
    ) -> None:
        try:
            body = read_request_body(self)
        except RelayBodyTooLargeError:
            self._send_json_error(413, "request_too_large", "request body exceeds 32 MiB limit")
            return
        except (InvalidInput, ValueError, OSError):
            self._send_json_error(400, "invalid_request_error", "malformed request body")
            return
        parts = urlsplit(lease.upstream_url)
        scheme, host = parts.scheme.lower(), parts.hostname
        if scheme not in ("https", "http") or not host:
            self._send_json_error(502, "api_error", "invalid upstream URL")
            return
        try:
            port = parts.port or (443 if scheme == "https" else 80)
        except ValueError:
            self._send_json_error(502, "api_error", "invalid upstream URL")
            return
        base_path = parts.path.rstrip("/")
        canonical_req = f"{clean_path}?{raw_query}" if sep and raw_query else clean_path
        target_path = f"{base_path}{canonical_req}" if base_path else canonical_req
        try:
            out_headers = self._build_upstream_headers(lease, parts.netloc, len(body))
        except UnicodeError:
            self._send_json_error(400, "invalid_request_error", "invalid header encoding")
            return
        self._forward_to_upstream(
            relay.pool, lease, scheme, host, port, target_path, body, out_headers
        )

    def do_POST(self) -> None:
        self._handle()

    def do_GET(self) -> None:
        self._send_json_error(
            405, "invalid_request_error", "relay permits POST /v1/messages* endpoints only"
        )

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_GET


class ModelKeyRelay:
    """Thread-safe loopback HTTP proxy holding upstream model credentials out of tenant subprocesses."""

    def __init__(
        self,
        *,
        bind_host: str = _LOOPBACK_HOST,
        bind_port: int = 0,
        pool: UpstreamPool | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.inflight = threading.BoundedSemaphore(_MAX_INFLIGHT_REQUESTS)
        self._leases: dict[str, RelayLease] = {}
        #: PRD-109 ``FS-R2``: the keep-alive pool this relay's turns draw upstream sockets from.
        #: Defaults to the process-wide one so sockets survive across leases and across relay
        #: instances — which is the entire saving. ``close()`` deliberately does NOT close it:
        #: ownership follows construction, so an injected pool is its injector's to tear down and
        #: the shared one outlives every relay. Its own 60s idle TTL is what bounds it.
        self._pool = shared_pool() if pool is None else pool
        self._server = _RelayServer(bind_host, bind_port, self)
        #: One ``AF_UNIX`` listener per attached run, keyed by socket path (PRD-108 ES-R3). The
        #: relay is process-wide and holds the credentials; the socket is per-run because the broker
        #: bind-mounts ``/run/gtm-relays/<run_id>`` into exactly one sandbox.
        self._unix_servers: dict[str, ThreadingHTTPServer] = {}
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="gtm-model-key-relay", daemon=True
        )
        self._thread.start()

    def attach_run_socket(self, path: Path | str, *, group: int | None = None) -> None:
        """Add a per-run Unix listener for one sandbox, served by the same handler and lease table.

        A sandbox has its own network namespace, so it cannot reach this relay's ``127.0.0.1`` port;
        it reaches ``/run/gtm-relay/model.sock`` instead, which the broker bind-mounted read-only.
        The socket is another way to reach the IDENTICAL surface — same capability-token check, same
        path allowlist, same upstream injection — and adds no route, so it cannot widen what a lease
        permits. Idempotent on the path, so a retried launch neither leaks a listener nor fails.
        """
        key = str(path)
        with self._lock:
            if key in self._unix_servers:
                return
            self._unix_servers[key] = uds_bridge.serve_unix_http(
                _RelayHandler, path, server_attrs={"relay": self}, group=group
            )

    def detach_run_socket(self, path: Path | str) -> None:
        """Stop one run's Unix listener and unlink its socket. Idempotent; never raises."""
        with self._lock:
            server = self._unix_servers.pop(str(path), None)
        uds_bridge.stop_unix_http(server, path)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://{_LOOPBACK_HOST}:{self.port}"

    @property
    def pool(self) -> UpstreamPool:
        """The keep-alive pool this relay's turns draw upstream sockets from (PRD-109 ``FS-R2``)."""
        return self._pool

    def issue_lease(
        self,
        *,
        api_key: str = "",
        auth_token: str = "",
        upstream_url: str = DEFAULT_UPSTREAM_URL,
        allowed_paths: frozenset[str] = _ALLOWED_MESSAGES_PATHS,
        provider: str = model_relay_upstream.PROVIDER_ANTHROPIC,
        fallback_api_keys: tuple[str, ...] = (),
        aig_token: str = "",
        workspace_id: str = "",
        run_id: str = "",
    ) -> RelayLease:
        clean_key = api_key.strip()
        clean_auth = auth_token.strip()
        if not clean_key and not clean_auth:
            raise InvalidInput(message="ModelKeyRelay.issue_lease requires api_key or auth_token")
        target = (upstream_url or "").strip() or DEFAULT_UPSTREAM_URL
        if target.rstrip("/") == self.base_url.rstrip("/"):
            target = DEFAULT_UPSTREAM_URL
        token = f"{TOKEN_PREFIX}{secrets.token_hex(32)}"
        lease = RelayLease(
            token=token,
            base_url=self.base_url,
            upstream_url=target,
            api_key=clean_key,
            auth_token=clean_auth,
            allowed_paths=allowed_paths,
            # Scoped here, once, at the only place a lease is minted: ``provider`` decides whether
            # the fallback keys below are ever presented and whether an all-keys 429 paces the
            # fleet, so a DeepSeek lease cannot inherit either by omission.
            facts=LeaseFacts(
                provider=provider,
                fallback_api_keys=(
                    ()
                    if provider != model_relay_upstream.PROVIDER_ANTHROPIC
                    else tuple(fallback_api_keys)
                ),
                gateway=Gateway(aig_token=aig_token, workspace_id=workspace_id, run_id=run_id),
            ),
            _relay=self,
        )
        with self._lock:
            self._leases[token] = lease
        return lease

    def lookup_lease(self, presented_token: str) -> RelayLease | None:
        if not presented_token or not presented_token.startswith(TOKEN_PREFIX):
            return None
        presented_bytes = presented_token.encode("utf-8")
        matched: RelayLease | None = None
        with self._lock:
            candidates = list(self._leases.values())
        for candidate in candidates:
            if hmac.compare_digest(presented_bytes, candidate.token.encode("utf-8")):
                if not candidate._revoked:
                    matched = candidate
        return matched

    def revoke_token(self, token: str) -> None:
        with self._lock:
            lease = self._leases.pop(token, None)
            if lease is not None:
                lease._revoked = True

    @property
    def active_lease_count(self) -> int:
        with self._lock:
            return len(self._leases)

    def close(self) -> None:
        with self._lock:
            for lease in self._leases.values():
                lease._revoked = True
            self._leases.clear()
            unix_items = list(self._unix_servers.items())
            self._unix_servers.clear()
        for key, server in unix_items:
            uds_bridge.stop_unix_http(server, key)
        self._server.shutdown()
        self._server.server_close()


_singleton_lock = threading.Lock()
_singleton_relay: ModelKeyRelay | None = None


def get_model_key_relay() -> ModelKeyRelay:
    """Return the process-wide loopback ModelKeyRelay, starting it lazily on first use."""
    global _singleton_relay
    with _singleton_lock:
        if _singleton_relay is None:
            _singleton_relay = ModelKeyRelay()
        return _singleton_relay
