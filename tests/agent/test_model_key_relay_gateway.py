"""FS-T3 clauses 1-4 (PRD-109 ``FS-R2``): the model relay's gateway headers, socket pool and failover.

Everything here runs against a LOCAL TLS server. No test reaches the network: the relay is pointed at
``https://gateway.ai.cloudflare.com:<ephemeral>`` and ``https://model-upstream.example.test:<ephemeral>``,
and an ``HTTPSConnection`` subclass in this module dials ``127.0.0.1`` while keeping the real hostname
for SNI, the ``Host`` header and certificate verification. That is what makes the upstream
"``gateway.ai.cloudflare.com``-shaped" rather than merely local: the production code path — host
detection, header injection, TLS verification against the real name — runs unmodified, and only the
socket's destination is redirected (§R6). Test plan §4 is explicit that live Cloudflare edge routing
is a staging-UAT leg, not a CI one.

The four clauses, and what each assertion is pinning:

1. ``cf-aig-authorization`` + ``cf-aig-metadata`` reach a gateway upstream, are NOT sent to a
   non-gateway upstream, and never appear in a tenant CLI environment.
2. The pool caps IDLE sockets, not active turns: 24 concurrent streaming turns all hold a socket at
   the same instant under ``max_idle_per_host = 16``; sequential turns reuse one socket; a stale
   pooled socket costs one transparent retry; an aborted mid-stream response is discarded, not parked.
3. A DeepSeek lease gets exactly one attempt, no Anthropic fallback key, and never paces the fleet.
4. A pre-header ``429`` fails over to ``fallback_api_keys[0]``, within a per-attempt budget that
   keeps the whole sequence inside the relay's own client timeout.
"""

from __future__ import annotations

import http.client
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent import model_relay_upstream
from agent.model_key_relay import _CLIENT_TIMEOUT_S, ModelKeyRelay
from agent.model_relay_attach import maybe_attach_tenant_relay
from agent.model_relay_pool import (
    CONNECT_TIMEOUT_S,
    MAX_IDLE_PER_HOST,
    UpstreamPool,
    pool_key_of,
)
from agent.session.env import _tenant_env_scrub
from gtm_core import llm_cooldown

#: Fictional hostnames (§R9). The gateway one is Cloudflare's real public endpoint name, which is the
#: point: ``is_aig_host`` matches it exactly, and a suffix match would have to be tested against
#: ``gateway.ai.cloudflare.com.attacker.example`` to mean anything.
GATEWAY_HOST = "gateway.ai.cloudflare.com"
PLAIN_HOST = "model-upstream.example.test"

PRIMARY_KEY = "sk-ant-primary-synthetic-do-not-leak"  # nosec B105 — synthetic fixture
FALLBACK_KEYS = ("sk-ant-spare-one-synthetic", "sk-ant-spare-two-synthetic")  # nosec B105
DEEPSEEK_KEY = "ds-synthetic-do-not-leak"  # nosec B105 — synthetic fixture
AIG_TOKEN = "aig-synthetic-bearer-do-not-leak"  # nosec B105 — synthetic fixture
WORKSPACE_ID = "11111111-2222-3333-4444-555555555555"
RUN_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

_CONCURRENCY = 24

#: Generous bound for waiting out a relay handler's post-response bookkeeping. Seconds, not
#: milliseconds, so a loaded CI worker settles rather than flakes; ``turn`` fails loudly past it.
_SETTLE_TIMEOUT_S = 30.0

pytestmark = pytest.mark.skipif(
    shutil.which("openssl") is None,
    reason="the local TLS mock needs openssl to mint a throwaway certificate",
)


# ── local TLS upstream ───────────────────────────────────────────────────────────────────────────


class _TlsUpstream(ThreadingHTTPServer):
    """A local HTTPS server that counts handshakes and records what arrived, per request."""

    daemon_threads = True
    allow_reuse_address = True
    # 24 turns arrive at once in the concurrency test; the socketserver default backlog of 5 would
    # drop connections before any pool behaviour was even exercised.
    request_queue_size = 128

    def __init__(self, ctx: ssl.SSLContext) -> None:
        self._ctx = ctx
        self.lock = threading.Lock()
        self.tls_conns = 0
        self.requests: list[dict[str, object]] = []
        self.sockets: list[socket.socket] = []
        self.behaviour: _Behaviour | None = None
        self.barrier: threading.Barrier | None = None
        super().__init__(("127.0.0.1", 0), _UpstreamHandler)

    def get_request(self) -> tuple[socket.socket, object]:
        sock, addr = self.socket.accept()
        wrapped = self._ctx.wrap_socket(sock, server_side=True)
        with self.lock:
            self.tls_conns += 1
            self.sockets.append(wrapped)
        return wrapped, addr

    # ── what the assertions read ────────────────────────────────────────────────────────────────

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def url(self, host: str, path: str = "") -> str:
        return f"https://{host}:{self.port}{path}"

    def header(self, index: int, name: str) -> str | None:
        headers = self.requests[index]["headers"]
        assert isinstance(headers, dict)
        return headers.get(name)

    def keys_presented(self) -> list[str | None]:
        """The ``x-api-key`` of every request, in order — what failover actually presented."""
        return [self.header(i, "x-api-key") for i in range(len(self.requests))]

    def cf_aig_headers(self, index: int = 0) -> list[str]:
        headers = self.requests[index]["headers"]
        assert isinstance(headers, dict)
        return sorted(name for name in headers if name.startswith("cf-aig-"))

    def kill_sockets(self) -> None:
        """Close every server-side socket, so a socket the client parked is now stale.

        ``shutdown`` before ``close``: closing an fd that another thread is blocked reading does not
        reliably wake it, and without the FIN/RST the client would not see the socket as dead — the
        test would then pass by reusing a socket it meant to poison.
        """
        with self.lock:
            pending, self.sockets = self.sockets, []
        for sock in pending:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def reset(self) -> None:
        with self.lock:
            self.requests.clear()
            self.tls_conns = 0
        self.barrier = None


_Behaviour = Callable[[_TlsUpstream, BaseHTTPRequestHandler, bytes], None]


class _UpstreamHandler(BaseHTTPRequestHandler):
    """HTTP/1.1, so the server keeps the connection alive exactly as a real provider would."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802 — http.server dispatches on do_<VERB>
        server = self.server
        assert isinstance(server, _TlsUpstream)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        with server.lock:
            server.requests.append(
                {
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "path": self.path,
                    "body": body,
                }
            )
        if server.barrier is not None:
            # Every concurrent turn must arrive before ANY of them is answered. A pool that capped
            # in-flight turns at 16 could never fill a 24-party barrier, so it breaks right here.
            server.barrier.wait()
        (server.behaviour or _respond_json)(server, self, body)

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (OSError, http.client.HTTPException, threading.BrokenBarrierError):
            # A test that kills or truncates a socket mid-turn lands here. The handler thread's work
            # is finished either way, and it must not print a traceback over the assertion that
            # actually matters.
            self.close_connection = True

    def finish(self) -> None:
        try:
            super().finish()
        except OSError:
            pass  # the aborted-stream test closes this socket from under the flush


def _respond_json(_server: _TlsUpstream, handler: BaseHTTPRequestHandler, _body: bytes) -> None:
    out = json.dumps({"id": "msg_synth_01", "ok": True}).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(out)))
    handler.end_headers()
    handler.wfile.write(out)


def _sse(frames: int = 3, delay: float = 0.02, abort: bool = False) -> _Behaviour:
    """Stream ``frames`` SSE frames, optionally truncating the chunked stream instead of ending it."""

    def behave(_server: _TlsUpstream, handler: BaseHTTPRequestHandler, _body: bytes) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        for index in range(frames):
            frame = f'event: ping\ndata: {{"seq": {index}}}\n\n'.encode()
            handler.wfile.write(f"{len(frame):X}\r\n".encode("ascii") + frame + b"\r\n")
            handler.wfile.flush()
            time.sleep(delay)
        if abort:
            # Die mid-stream: no terminating zero-length chunk. The bytes already sent stay unread
            # on the client's socket, which is exactly what makes it unreturnable to the pool.
            handler.close_connection = True
            try:
                handler.connection.close()
            except OSError:
                pass
            return
        handler.wfile.write(b"0\r\n\r\n")
        handler.wfile.flush()

    return behave


def _status(status: int, *, retry_after: str | None = None) -> _Behaviour:
    """Answer one fixed status to every request."""

    def behave(_server: _TlsUpstream, handler: BaseHTTPRequestHandler, _body: bytes) -> None:
        out = json.dumps({"type": "error", "error": {"type": "refused"}}).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(out)))
        if retry_after is not None:
            handler.send_header("Retry-After", retry_after)
        handler.end_headers()
        handler.wfile.write(out)

    return behave


def _refuse_then_succeed(status: int, *, retry_after: str | None = "7") -> _Behaviour:
    """Answer ``status`` to the first request and 200 JSON to every later one — the failover shape."""
    calls = {"n": 0}

    def behave(server: _TlsUpstream, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            _status(status, retry_after=retry_after)(server, handler, body)
            return
        _respond_json(server, handler, body)

    return behave


class _LocalDns:
    """Resolve the two hostnames under test to 127.0.0.1, and nothing else.

    Faking DNS rather than the connection class is what keeps this honest: ``http.client`` is left
    completely alone (patching ``HTTPSConnection`` would also break its own call-time ``super()``
    lookup), so SNI, the ``Host`` header and certificate hostname verification all still run against
    the real name and against the throwaway CA. Production code cannot tell the difference.
    """

    HOSTS = frozenset({GATEWAY_HOST, PLAIN_HOST})

    def __init__(self) -> None:
        self._real = socket.getaddrinfo
        self.resolved: list[str] = []

    def __call__(self, host, port, *args, **kwargs):
        if host in self.HOSTS:
            self.resolved.append(str(host))
            host = "127.0.0.1"
        return self._real(host, port, *args, **kwargs)

    def install(self, monkeypatch) -> None:
        monkeypatch.setattr(socket, "getaddrinfo", self)


class _HandlerSettler:
    """An in-flight gauge over the relay's handler threads, so a turn can wait out its bookkeeping.

    The relay answers a request from a ``ThreadingHTTPServer`` handler thread, and every side effect
    the assertions here read — ``UpstreamPool.release`` and ``llm_cooldown.publish_sync`` — runs in
    that thread AFTER it has streamed the response the client just read. In
    ``model_relay_upstream.send`` the order is ``_stream_and_release`` (which parks/poisons the
    socket in its ``finally``) and only THEN ``_maybe_publish_cooldown``. So a client that returns
    the instant it holds the bytes races the handler, and under ``-n auto`` load loses: the ``429``
    is in hand while the socket is not yet parked and the cooldown not yet published.

    Because ``publish_sync`` runs AFTER ``release``, ``pool.active_count == 0`` does NOT imply the
    publish happened — the whole handler must be waited out, which is why the fixture wraps
    ``process_request_thread`` and this gauge counts the thread, not the pool. The gauge decrements
    in ``process_request_thread``'s own ``finally``, i.e. after ``_handle`` -> ``send`` ->
    ``_maybe_publish_cooldown`` has fully returned, so ``wait_idle`` covering it covers both effects.

    This is what gives the NEGATIVE controls teeth: ``assert publishes == []`` and
    ``assert idle_count == 0`` only mean "the handler ran and published/parked nothing" once the
    handler has actually finished. Without the wait they also pass when the handler merely has not
    run yet — a suite that is green for the wrong reason.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._inflight = 0

    def entered(self) -> None:
        with self._cond:
            self._inflight += 1

    def exited(self) -> None:
        with self._cond:
            self._inflight -= 1
            self._cond.notify_all()

    def wait_idle(self, timeout: float) -> bool:
        """Block until no handler is in flight. True if it settled, False if ``timeout`` elapsed."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._inflight:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)
            return True


@dataclass
class _Rig:
    relay: ModelKeyRelay
    pool: UpstreamPool
    upstream: _TlsUpstream
    dns: _LocalDns
    #: Gauge over the relay's handler threads; ``turn`` waits on it so callers read settled state.
    settler: _HandlerSettler

    def gateway_url(self, path: str = "/v1/acct/gw/anthropic") -> str:
        return self.upstream.url(GATEWAY_HOST, path)

    def plain_url(self) -> str:
        return self.upstream.url(PLAIN_HOST)

    def pool_key(self, host: str = PLAIN_HOST):
        return pool_key_of("https", host, self.upstream.port)

    def lease(
        self,
        upstream_url: str,
        *,
        aig_token: str = "",
        workspace_id: str = "",
        run_id: str = "",
        provider: str = model_relay_upstream.PROVIDER_ANTHROPIC,
        fallback_api_keys: tuple[str, ...] = (),
    ):
        return self.relay.issue_lease(
            api_key=PRIMARY_KEY,
            upstream_url=upstream_url,
            provider=provider,
            fallback_api_keys=fallback_api_keys,
            aig_token=aig_token,
            workspace_id=workspace_id,
            run_id=run_id,
        )

    def turn(self, lease, *, body: bytes = b'{"stream": false}'):
        """One request through the relay, returning ``(status, body_bytes)``.

        Settles before returning: waits for the relay's handler thread to finish the bookkeeping it
        does AFTER streaming the response, so a caller reads parked-socket and cooldown state that
        has actually happened rather than racing the handler for it.
        """
        conn = http.client.HTTPConnection("127.0.0.1", self.relay.port, timeout=60)
        try:
            conn.request(
                "POST",
                "/v1/messages",
                body=body,
                headers={"x-api-key": lease.token, "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            status, payload = resp.status, resp.read()
        finally:
            conn.close()
        self.settle()
        return status, payload

    def settle(self) -> None:
        """Wait (bounded) for every in-flight relay handler to finish; raise loudly if none do.

        Public so the one test that drives a RAW client connection (the aborted-stream case, which
        cannot use ``turn`` because it must read until the socket dies) can settle identically. A
        timeout RAISES rather than returning: a settle that quietly gave up would let the assertion
        run against unsettled state and reintroduce exactly the vacuity this exists to prevent.
        """
        if not self.settler.wait_idle(_SETTLE_TIMEOUT_S):
            raise AssertionError(
                f"relay handler still in flight after {_SETTLE_TIMEOUT_S}s; "
                "handler-thread state (pool/cooldown) is not settled"
            )


@pytest.fixture()
def rig(tmp_path, monkeypatch) -> _Rig:
    """A throwaway certificate, a local TLS upstream, a relay with its own pool, and no network."""
    cert = tmp_path / "leaf.pem"
    key = tmp_path / "leaf-key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-subj",
            f"/CN={GATEWAY_HOST}",
            "-addext",
            f"subjectAltName=DNS:{GATEWAY_HOST},DNS:{PLAIN_HOST},IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    client_ctx = ssl.create_default_context(cafile=str(cert))

    # Redirect only these two hostnames to the local mock, at the resolver. Everything else keeps
    # the real resolver, so an accidental connection to a host not in the set would still fail here
    # rather than silently reaching the internet (§R6).
    dns = _LocalDns()
    dns.install(monkeypatch)

    upstream = _TlsUpstream(server_ctx)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()

    pool = UpstreamPool(ssl_context_factory=lambda: client_ctx)
    relay = ModelKeyRelay(pool=pool)
    # Wrap the relay server's per-request thread entry so ``turn`` can wait for the handler's
    # post-response bookkeeping (pool.release, then publish_sync) instead of racing it. Test-side
    # only — production gets no hook. ``process_request_thread`` is what ``ThreadingMixIn`` targets
    # for each request thread, so shadowing it on the instance counts every handler; the gauge is
    # decremented in the ``finally`` that runs after ``_handle`` (and thus ``send``) has returned.
    settler = _HandlerSettler()
    server = relay._server
    original_process = server.process_request_thread

    def _counted_process(request, client_address):
        settler.entered()
        try:
            return original_process(request, client_address)
        finally:
            settler.exited()

    monkeypatch.setattr(server, "process_request_thread", _counted_process)
    try:
        yield _Rig(relay=relay, pool=pool, upstream=upstream, dns=dns, settler=settler)
    finally:
        relay.close()
        pool.close_all()
        upstream.kill_sockets()
        upstream.shutdown()
        upstream.server_close()


@pytest.fixture()
def publishes(monkeypatch) -> list[float]:
    """Capture FS-R2's cooldown writes instead of touching Redis (that leg is the dbtest file's)."""
    seen: list[float] = []
    monkeypatch.setattr(
        llm_cooldown, "publish_sync", lambda until, **_kw: seen.append(until) or True
    )
    return seen


# ── clause 1: Cloudflare AI Gateway headers, and their absence from tenant env ───────────────────


def test_a_gateway_upstream_receives_the_cf_aig_headers(rig: _Rig) -> None:
    lease = rig.lease(
        rig.gateway_url(), aig_token=AIG_TOKEN, workspace_id=WORKSPACE_ID, run_id=RUN_ID
    )
    status, _ = rig.turn(lease)
    assert status == 200
    assert rig.upstream.header(0, "cf-aig-authorization") == f"Bearer {AIG_TOKEN}"
    metadata = json.loads(rig.upstream.header(0, "cf-aig-metadata") or "{}")
    assert metadata == {"workspace_id": WORKSPACE_ID, "run_id": RUN_ID}
    assert rig.upstream.header(0, "x-api-key") == PRIMARY_KEY
    assert lease.token not in json.dumps(rig.upstream.requests[0]["headers"])


def test_a_non_gateway_upstream_receives_no_cf_aig_header(rig: _Rig) -> None:
    """The host check is the enforcement point: a configured token must not follow the turn elsewhere."""
    lease = rig.lease(rig.plain_url(), aig_token=AIG_TOKEN, workspace_id="ws", run_id="run")
    assert rig.turn(lease)[0] == 200
    assert rig.upstream.cf_aig_headers() == []
    assert AIG_TOKEN not in json.dumps(rig.upstream.requests[0]["headers"])


def test_a_gateway_lease_with_no_token_configured_sends_no_cf_aig_header(rig: _Rig) -> None:
    assert rig.turn(rig.lease(rig.gateway_url()))[0] == 200
    assert rig.upstream.cf_aig_headers() == []


def test_a_tool_use_turn_is_marked_uncacheable_and_a_plain_turn_is_not(rig: _Rig) -> None:
    lease = rig.lease(rig.gateway_url(), aig_token=AIG_TOKEN, workspace_id="ws", run_id=RUN_ID)
    rig.turn(lease, body=json.dumps({"stream": False, "tools": [{"name": "shell"}]}).encode())
    assert rig.upstream.header(0, "cf-aig-cache-ttl") == "0"

    rig.upstream.reset()
    # An empty tools array drove no tools, so the gateway's own caching default is left alone.
    rig.turn(lease, body=json.dumps({"stream": False, "tools": []}).encode())
    assert rig.upstream.header(0, "cf-aig-cache-ttl") is None
    assert rig.upstream.header(0, "cf-aig-authorization") == f"Bearer {AIG_TOKEN}"


def test_a_lookalike_gateway_host_is_not_treated_as_the_gateway() -> None:
    for host in (
        f"{GATEWAY_HOST}.attacker.example",
        f"not-{GATEWAY_HOST}",
        f"{GATEWAY_HOST}.evil.example",
        # Neither the vendor's apex nor the gateway host's own parent is the gateway: the match is
        # exact, so a bearer token is never handed to a neighbouring host in the same namespace.
        "cloudflare.com",
        "ai.cloudflare.com",
    ):
        assert model_relay_upstream.is_aig_host(host) is False, host
    assert model_relay_upstream.is_aig_host(GATEWAY_HOST.upper()) is True
    assert model_relay_upstream.is_aig_host(f"{GATEWAY_HOST}.") is True


def test_the_gateway_secrets_never_reach_a_tenant_environment() -> None:
    """FS-T3 clause 1's second half: the headers are armed from the WORKER's env, never the CLI's."""
    environ = {
        "ANTHROPIC_API_KEY": PRIMARY_KEY,
        "ANTHROPIC_BASE_URL": f"https://{GATEWAY_HOST}:8443/v1/acct/gw/anthropic",
        "GTM_CF_AIG_TOKEN": AIG_TOKEN,
        "ANTHROPIC_FALLBACK_API_KEYS": ",".join(FALLBACK_KEYS),
        "GTM_MODEL_KEY_RELAY_ENABLED": "1",
    }
    env_overrides: dict[str, str] = {}
    lease = maybe_attach_tenant_relay(
        env_overrides,
        provider="anthropic",
        default_base_url="",
        environ=environ,
        workspace_id=WORKSPACE_ID,
        run_id=RUN_ID,
    )
    # Blanked in the overlay the SDK merges OVER os.environ, so the CLI process never sees a value.
    assert env_overrides["GTM_CF_AIG_TOKEN"] == ""
    assert env_overrides["ANTHROPIC_FALLBACK_API_KEYS"] == ""
    # ...and the shape-based scrub blanks them too, including the ANTHROPIC_-prefixed one that the
    # CLI-own exemption would otherwise wave straight through.
    scrubbed = _tenant_env_scrub(environ)
    assert scrubbed["GTM_CF_AIG_TOKEN"] == ""
    assert scrubbed["ANTHROPIC_FALLBACK_API_KEYS"] == ""
    # The relay did get both, which is the whole point: held in the worker, presented upstream by it.
    assert lease is not None
    assert lease.facts.gateway.aig_token == AIG_TOKEN
    assert lease.facts.gateway.workspace_id == WORKSPACE_ID
    assert lease.facts.gateway.run_id == RUN_ID
    assert lease.facts.fallback_api_keys == FALLBACK_KEYS
    lease.revoke()


# ── clause 2: the cap is on IDLE sockets, not on active turns ────────────────────────────────────


def test_twenty_four_concurrent_streams_hold_sockets_under_a_sixteen_idle_cap(rig: _Rig) -> None:
    """All 24 turns must be in flight AT THE SAME INSTANT, which a barrier proves and a cap forbids.

    ``max_idle_per_host`` is 16. If the pool limited in-flight turns rather than parked sockets, only
    16 could ever reach a 24-party barrier, the barrier would break and every turn would fail — so
    this cannot pass by accident against the wrong implementation.
    """
    rig.upstream.barrier = threading.Barrier(_CONCURRENCY, timeout=30)
    observed: dict[str, int] = {}

    def streaming(server: _TlsUpstream, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        # Sampled after the barrier, i.e. while all 24 handler threads are simultaneously live.
        observed["active"] = rig.pool.active_count
        _sse(frames=2, delay=0.01)(server, handler, body)

    rig.upstream.behaviour = streaming
    lease = rig.lease(rig.plain_url())

    results: list[int] = [0] * _CONCURRENCY
    errors: list[str] = []

    def one(index: int) -> None:
        try:
            results[index] = rig.turn(lease)[0]
        except BaseException:  # noqa: BLE001 — collected and asserted below, never swallowed
            errors.append(traceback.format_exc())

    threads = [threading.Thread(target=one, args=(i,)) for i in range(_CONCURRENCY)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=90)

    assert not errors, f"{len(errors)} concurrent turns failed:\n{errors[0]}"
    assert results == [200] * _CONCURRENCY
    assert observed["active"] == _CONCURRENCY, "24 turns were not simultaneously holding a socket"
    assert rig.pool.max_idle_per_host == MAX_IDLE_PER_HOST == 16
    # 24 sockets were opened because none was parked yet; at most 16 may be parked afterwards, and
    # the other 8 must have been closed rather than queued behind the cap.
    assert rig.upstream.tls_conns == _CONCURRENCY
    assert rig.pool.idle_count(rig.pool_key()) <= MAX_IDLE_PER_HOST
    assert rig.pool.active_count == 0


def test_sequential_turns_reuse_one_tls_socket(rig: _Rig) -> None:
    lease = rig.lease(rig.plain_url())
    for _ in range(3):
        assert rig.turn(lease)[0] == 200
    assert rig.upstream.tls_conns == 1, "three sequential turns opened more than one TLS connection"
    assert rig.pool.active_count == 0
    assert rig.pool.idle_count(rig.pool_key()) == 1


def test_a_parked_socket_leaves_the_pool_on_the_header_timeout(rig: _Rig) -> None:
    """The 12s per-attempt budget must hold for REUSED sockets, not just freshly connected ones.

    A turn bumps its socket to the 300s streaming timeout once headers arrive. Parked and reused
    without a reset, the next attempt would wait up to 300s for headers — and the arithmetic that
    keeps every key's attempt inside the relay's 60s client timeout would silently stop holding for
    exactly the warm-socket case the pool exists to create.
    """
    lease = rig.lease(rig.plain_url())
    assert rig.turn(lease)[0] == 200
    assert rig.pool.idle_count(rig.pool_key()) == 1

    conn = rig.pool.acquire(rig.pool_key())
    try:
        assert conn.sock is not None, "the parked socket should still be open"
        assert conn.sock.gettimeout() == CONNECT_TIMEOUT_S, (
            "a reused socket kept its streaming timeout, so this attempt's header wait is unbounded"
        )
    finally:
        rig.pool.release(rig.pool_key(), conn, reusable=True)

    # A freshly built connection is on the same budget, so the two paths cannot drift apart.
    fresh = rig.pool.new_connection(rig.pool_key())
    try:
        assert fresh.timeout == CONNECT_TIMEOUT_S
    finally:
        fresh.close()
        rig.pool.release(rig.pool_key(), fresh, reusable=False)


def test_a_stale_pooled_socket_costs_one_transparent_retry(rig: _Rig) -> None:
    lease = rig.lease(rig.plain_url())
    assert rig.turn(lease)[0] == 200
    assert rig.pool.idle_count(rig.pool_key()) == 1

    rig.upstream.kill_sockets()  # the provider dropped the socket we parked; only using it can tell
    rig.upstream.reset()

    assert rig.turn(lease)[0] == 200
    assert len(rig.upstream.requests) == 1, "the stale retry must not reach the upstream twice"
    assert rig.upstream.tls_conns == 1, "the retry should open exactly one replacement socket"
    assert rig.pool.active_count == 0


def test_an_aborted_mid_stream_response_discards_the_poisoned_socket(rig: _Rig) -> None:
    lease = rig.lease(rig.plain_url())
    rig.upstream.behaviour = _sse(frames=2, delay=0.01)
    assert rig.turn(lease)[0] == 200
    assert rig.pool.idle_count(rig.pool_key()) == 1, "a cleanly-read turn should park its socket"

    rig.upstream.behaviour = _sse(frames=6, delay=0.02, abort=True)
    conn = http.client.HTTPConnection("127.0.0.1", rig.relay.port, timeout=60)
    try:
        conn.request(
            "POST",
            "/v1/messages",
            body=b'{"stream": true}',
            headers={"x-api-key": lease.token, "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        with pytest.raises((http.client.HTTPException, OSError)):
            while resp.read(64):
                pass
    finally:
        conn.close()

    # This turn used a RAW client (it must read until the socket dies, which ``turn`` cannot), so it
    # did not settle itself. The poisoned-socket decision — ``pool.release(reusable=False)`` — runs
    # in the relay handler AFTER the abort reaches this client, so wait for it or ``active_count == 0``
    # below races the very release it is asserting on.
    rig.settle()

    # It reused the parked socket, so no new connection was opened...
    assert rig.upstream.tls_conns == 1
    # ...and that socket came back with unread bytes still on it, so it must have been CLOSED rather
    # than parked. Park it and the next turn's stream begins with this turn's tail.
    assert rig.pool.idle_count(rig.pool_key()) == 0
    assert rig.pool.active_count == 0


def test_an_idle_socket_past_its_ttl_is_not_handed_out(rig: _Rig) -> None:
    lease = rig.lease(rig.plain_url())
    assert rig.turn(lease)[0] == 200
    assert rig.pool.idle_count(rig.pool_key()) == 1
    rig.pool.idle_ttl_s = 0.0  # expire everything already parked
    assert rig.pool.idle_count(rig.pool_key()) == 0
    assert rig.turn(lease)[0] == 200
    assert rig.upstream.tls_conns == 2, "an expired socket must be replaced, not reused"


# ── clause 3: Anthropic-only failover and cooldown ───────────────────────────────────────────────


def test_a_deepseek_lease_never_presents_an_anthropic_fallback_key(rig: _Rig, publishes) -> None:
    rig.upstream.behaviour = _status(429, retry_after="9")
    lease = rig.relay.issue_lease(
        auth_token=DEEPSEEK_KEY,
        upstream_url=rig.plain_url(),
        allowed_paths=frozenset({"/v1/messages"}),
        provider=model_relay_upstream.PROVIDER_DEEPSEEK,
        # Even handed the keys explicitly, a DeepSeek lease must not be able to use them: issue_lease
        # zeroes them, so no mistaken call site can reach an Anthropic credential from here.
        fallback_api_keys=FALLBACK_KEYS,
    )
    assert lease.facts.fallback_api_keys == ()
    assert model_relay_upstream.credential_attempts("", DEEPSEEK_KEY, lease.facts) == (
        model_relay_upstream.Attempt(auth_token=DEEPSEEK_KEY),
    )

    status, _ = rig.turn(lease)
    assert status == 429, "the provider's own status is forwarded, not a synthesised 502"
    assert rig.upstream.keys_presented() == [None], "exactly one attempt, and no x-api-key at all"
    assert rig.upstream.header(0, "authorization") == f"Bearer {DEEPSEEK_KEY}"
    assert publishes == [], "a DeepSeek 429 says nothing about Anthropic's budget"


def test_an_anthropic_lease_whose_keys_all_429_paces_the_fleet(rig: _Rig, publishes) -> None:
    rig.upstream.behaviour = _status(429, retry_after="9")
    lease = rig.lease(rig.plain_url(), fallback_api_keys=FALLBACK_KEYS)
    assert rig.turn(lease)[0] == 429
    assert rig.upstream.keys_presented() == [PRIMARY_KEY, *FALLBACK_KEYS]
    assert len(publishes) == 1
    # clamp(Retry-After=9, 2, 60) == 9, published as an absolute epoch end.
    assert publishes[0] == pytest.approx(time.time() + 9.0, abs=5.0)


def test_a_retry_after_outside_the_clamp_is_published_clamped(rig: _Rig, publishes) -> None:
    rig.upstream.behaviour = _status(429, retry_after="3600")
    lease = rig.lease(rig.plain_url())
    assert rig.turn(lease)[0] == 429
    assert publishes[0] == pytest.approx(time.time() + llm_cooldown.COOLDOWN_MAX_S, abs=5.0)


def test_an_all_503_outcome_does_not_pace_the_fleet(rig: _Rig, publishes) -> None:
    """Only an ALL-429 outcome pauses the fleet; a provider having a bad minute must not."""
    rig.upstream.behaviour = _status(503)
    lease = rig.lease(rig.plain_url(), fallback_api_keys=FALLBACK_KEYS)
    assert rig.turn(lease)[0] == 503
    assert len(rig.upstream.requests) == 1 + len(FALLBACK_KEYS)
    assert publishes == []


def test_a_client_auth_error_is_never_retried(rig: _Rig, publishes) -> None:
    """A 401 is about THIS credential; a second key would fail identically and only add latency."""
    rig.upstream.behaviour = _status(401)
    lease = rig.lease(rig.plain_url(), fallback_api_keys=FALLBACK_KEYS)
    assert rig.turn(lease)[0] == 401
    assert len(rig.upstream.requests) == 1
    assert publishes == []


# ── clause 4: pre-header 429 fails over, inside the client timeout ───────────────────────────────


def test_a_pre_header_429_fails_over_to_the_first_fallback_key(rig: _Rig, publishes) -> None:
    rig.upstream.behaviour = _refuse_then_succeed(429, retry_after="3")
    lease = rig.lease(rig.plain_url(), fallback_api_keys=FALLBACK_KEYS)
    status, body = rig.turn(lease)
    assert status == 200
    assert json.loads(body)["ok"] is True
    assert rig.upstream.keys_presented() == [PRIMARY_KEY, FALLBACK_KEYS[0]]
    assert publishes == [], "a failover that succeeded must not pace the fleet"


def test_a_refused_attempt_returns_its_socket_so_the_retry_can_reuse_it(rig: _Rig) -> None:
    """A drained 429 body is a cleanly-read response, so its socket goes back rather than being closed."""
    rig.upstream.behaviour = _refuse_then_succeed(429)
    lease = rig.lease(rig.plain_url(), fallback_api_keys=FALLBACK_KEYS)
    assert rig.turn(lease)[0] == 200
    assert rig.upstream.tls_conns == 1, "both attempts should share one connection"


@pytest.mark.parametrize("status", sorted(model_relay_upstream.RETRYABLE_STATUSES))
def test_every_retryable_status_fails_over(rig: _Rig, status: int) -> None:
    rig.upstream.behaviour = _refuse_then_succeed(status)
    lease = rig.lease(rig.plain_url(), fallback_api_keys=FALLBACK_KEYS)
    assert rig.turn(lease)[0] == 200
    assert rig.upstream.keys_presented() == [PRIMARY_KEY, FALLBACK_KEYS[0]]


def test_the_failover_budget_fits_inside_the_relay_client_timeout() -> None:
    """The arithmetic FS-R2 asks for: every attempt's header budget, times every attempt, under 60s."""
    assert CONNECT_TIMEOUT_S <= 12.0
    attempts = model_relay_upstream.MAX_ATTEMPTS
    assert attempts * CONNECT_TIMEOUT_S < _CLIENT_TIMEOUT_S
    # The key list is truncated to match, so an operator pasting ten keys cannot break that bound.
    parsed = model_relay_upstream.anthropic_fallback_keys(",".join(f"k{i}" for i in range(10)))
    assert len(parsed) == attempts - 1


def test_fallback_keys_survive_a_reformat_and_drop_duplicates() -> None:
    parse = model_relay_upstream.anthropic_fallback_keys
    assert parse("") == ()
    assert parse("   ") == ()
    assert parse("a, b ,c") == ("a", "b", "c")
    assert parse("a\nb\r\nc") == ("a", "b", "c")
    assert parse("a,a,b") == ("a", "b"), "a repeated key must not burn two attempts"
    assert parse("a,,b") == ("a", "b")


def test_retry_after_is_clamped_and_only_the_delta_form_is_honoured() -> None:
    assert llm_cooldown.retry_after_s([("Retry-After", "0.4")]) == llm_cooldown.COOLDOWN_MIN_S
    assert llm_cooldown.retry_after_s([("retry-after", "3600")]) == llm_cooldown.COOLDOWN_MAX_S
    assert llm_cooldown.retry_after_s([("Retry-After", "17")]) == 17.0
    assert llm_cooldown.retry_after_s([("Retry-After", "Wed, 21 Oct 2026 07:28:00 GMT")]) == 2.0
    assert llm_cooldown.retry_after_s([]) == llm_cooldown.COOLDOWN_MIN_S
    assert llm_cooldown.retry_after_s(None) == llm_cooldown.COOLDOWN_MIN_S


def test_publishing_without_a_redis_url_is_a_quiet_no_op(monkeypatch) -> None:
    """Redis is latency, never correctness: no address, no writer, no exception into a model turn."""
    monkeypatch.delenv(llm_cooldown.REDIS_URL_ENV, raising=False)
    assert llm_cooldown.publish_sync(time.time() + 5.0) is False
