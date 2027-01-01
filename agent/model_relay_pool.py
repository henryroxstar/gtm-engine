"""The model relay's idle-capped keep-alive pool (PRD-109 ``FS-R2``).

Before this, every model turn opened a fresh TLS connection to the provider: a full TCP handshake
plus a TLS handshake per turn, on a path that a 10,000-workspace fleet turns into thousands of
handshakes a minute against one upstream. This pool keeps the finished sockets and hands them back.

**The cap is on IDLE sockets, and that distinction is the whole design.** :data:`MAX_IDLE_PER_HOST`
bounds how much of the provider's connection budget the relay parks between turns; it is *not* a
concurrency limit, and :meth:`UpstreamPool.acquire` never waits for a slot. A worker streaming 24
turns at once gets 24 sockets, because the 25th acquire finds an empty idle list and simply opens a
new connection — and only the sockets that come *back* are counted. Capping in-flight turns instead
would stall the fleet exactly when it is busiest, which is the failure ``FS-T3`` clause 2 exists to
catch; :attr:`UpstreamPool.active_count` is published so a test can assert the two numbers apart.

**A socket is only pooled if its response was read cleanly to EOF.** ``http.client`` keeps one
response's unread bytes on the socket, so returning a half-read connection hands the next turn a
stream that begins with the previous turn's tail — a corrupted model response that looks like a
provider failure. Callers therefore pass ``reusable=False`` on any turn that aborted mid-stream, and
:meth:`UpstreamPool.release` closes rather than parks it. That is the poisoned-socket clause.

Transport stays ``http.client``: the relay is a synchronous ``ThreadingHTTPServer``, and an
``asyncio``/``httpx`` client here would mean rewriting a working, tested transport for no behaviour
``FS-R2`` asks for. The PRD's requirement is the pool's shape (keyed by ``(scheme, host, port)``,
idle-capped, thread-safe), not its library.
"""

from __future__ import annotations

import http.client
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable

__all__ = [
    "CONNECT_TIMEOUT_S",
    "IDLE_TTL_S",
    "MAX_IDLE_PER_HOST",
    "PoolKey",
    "STREAM_TIMEOUT_S",
    "UpstreamPool",
    "default_ssl_context",
    "pool_key_of",
    "shared_pool",
]

#: Idle sockets kept per ``(scheme, host, port)``. Beyond this a returned socket is closed, not
#: parked: the marginal saving of a 17th warm socket is smaller than the provider-side budget and
#: the local file-descriptor cost of holding one indefinitely.
MAX_IDLE_PER_HOST = 16

#: How long an idle socket may be reused. Anything older is closed on the next sweep, so a socket
#: the provider already dropped for idleness is never handed to a turn that would then fail on it.
IDLE_TTL_S = 60.0

#: Per-attempt connect + response-header budget. Bounded well under the relay's own 60s client
#: timeout so the whole failover sequence across every key still fits inside it (``FS-R2``).
CONNECT_TIMEOUT_S = 12.0

#: Socket timeout for the body, once headers have arrived. A streaming turn legitimately runs for
#: minutes; only the *header* wait is what failover may retry.
STREAM_TIMEOUT_S = 300.0

#: ``(scheme, host, port)`` — the pool's key. Scheme is in it because the same host on 443 spoken to
#: over plain http is a different connection, not a reusable one.
PoolKey = tuple[str, str, int]

_SslContextFactory = Callable[[], ssl.SSLContext]


def default_ssl_context() -> ssl.SSLContext:
    """The platform-trust TLS context the pool uses for ``https`` upstreams."""
    return ssl.create_default_context()


def pool_key_of(scheme: str, host: str, port: int) -> PoolKey:
    """The canonical pool key for one upstream endpoint."""
    return (scheme.lower(), host.lower(), int(port))


class UpstreamPool:
    """Thread-safe pool of reusable upstream connections, capped on how many it parks idle."""

    def __init__(
        self,
        *,
        max_idle_per_host: int = MAX_IDLE_PER_HOST,
        idle_ttl_s: float = IDLE_TTL_S,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        ssl_context_factory: _SslContextFactory | None = None,
    ) -> None:
        self.max_idle_per_host = max(0, int(max_idle_per_host))
        self.idle_ttl_s = float(idle_ttl_s)
        self.connect_timeout_s = float(connect_timeout_s)
        self._ssl_context_factory = ssl_context_factory or default_ssl_context
        self._lock = threading.Lock()
        # LIFO: the most recently returned socket is the warmest and the least likely to have been
        # dropped by the provider's own idle timeout, so it is the one worth reusing first.
        self._idle: dict[PoolKey, deque[tuple[http.client.HTTPConnection, float]]] = {}
        self._active = 0

    @property
    def active_count(self) -> int:
        """Sockets checked out right now. Reported, never limited — see the module docstring."""
        with self._lock:
            return self._active

    def idle_count(self, key: PoolKey) -> int:
        """Sockets parked for ``key``, after dropping the ones whose TTL has passed."""
        with self._lock:
            self._sweep_locked(key)
            return len(self._idle.get(key, ()))

    def new_connection(self, key: PoolKey) -> http.client.HTTPConnection:
        """Build one un-pooled connection for ``key``, at the header-phase timeout.

        Public because the stale-socket retry needs a connection that did not come off the idle
        list: reusing the pool to recover from the pool handing back a dead socket would loop.
        """
        scheme, host, port = key
        if scheme == "https":
            # nosemgrep: python.lang.security.audit.httpsconnection-detected.httpsconnection-detected
            return http.client.HTTPSConnection(
                host, port, timeout=self.connect_timeout_s, context=self._ssl_context_factory()
            )
        return http.client.HTTPConnection(host, port, timeout=self.connect_timeout_s)

    def acquire_fresh(self, key: PoolKey) -> http.client.HTTPConnection:
        """A brand-new connection that counts as checked out, for replacing a stale pooled one.

        Separate from :meth:`new_connection` because the accounting has to stay exact: the stale
        socket it replaces was already released (and already decremented ``active_count``), so a
        caller that built its replacement through ``new_connection`` would release a connection the
        pool never counted as active and drive the figure below the truth.
        """
        with self._lock:
            self._active += 1
        return self.new_connection(key)

    def acquire(self, key: PoolKey) -> http.client.HTTPConnection:
        """A connection for ``key``: a warm idle one, or a new one. Never blocks on the cap.

        This is where "idle-capped" is enforced by *omission*: there is no counter consulted here and
        no semaphore to wait on, so the number of simultaneous turns is bounded only by the worker's
        own slot cap. Expired and already-closed sockets are dropped on the way past.
        """
        now = time.monotonic()
        with self._lock:
            self._sweep_locked(key, now)
            bucket = self._idle.get(key)
            while bucket:
                conn, _ = bucket.pop()
                if conn.sock is not None:
                    # A parked socket still carries the STREAMING timeout its last turn set on it
                    # after headers arrived. Reset it to the header budget, or this attempt's wait
                    # for a response inherits 300s instead of 12s — and the arithmetic that keeps
                    # the whole failover sequence inside the relay's 60s client timeout only holds
                    # if every attempt, reused or fresh, is bounded the same way.
                    conn.sock.settimeout(self.connect_timeout_s)
                    self._active += 1
                    return conn
                _close_quietly(conn)
            self._active += 1
        return self.new_connection(key)

    def release(self, key: PoolKey, conn: http.client.HTTPConnection, *, reusable: bool) -> None:
        """Return a connection: park it, or close it.

        ``reusable=False`` closes unconditionally — that is the poisoned-socket rule, and it is the
        caller's call because only the caller knows whether the response reached EOF. A reusable
        socket that finds the idle list full is closed rather than queued: the cap is a ceiling on
        what is parked, not a promise that every returned socket is kept.
        """
        with self._lock:
            self._active = max(0, self._active - 1)
            if not reusable or conn.sock is None:
                _close_quietly(conn)
                return
            # Sweep BEFORE taking the bucket: an empty sweep drops the key entirely, so a bucket
            # fetched first could be one this call has already detached from ``self._idle``.
            self._sweep_locked(key)
            bucket = self._idle.setdefault(key, deque())
            if len(bucket) >= self.max_idle_per_host:
                _close_quietly(conn)
                return
            bucket.append((conn, time.monotonic()))

    def close_all(self) -> None:
        """Close every parked socket. In-flight ones are their owners' to release."""
        with self._lock:
            for bucket in self._idle.values():
                while bucket:
                    _close_quietly(bucket.pop()[0])
            self._idle.clear()

    def _sweep_locked(self, key: PoolKey, now: float | None = None) -> None:
        """Drop ``key``'s TTL-expired sockets, in place. Caller holds the lock.

        Sockets are parked in increasing ``parked_at`` order, so every expired one sits at the old
        end of the bucket and the sweep stops at the first live one — no rebuild, and a caller
        already holding the bucket keeps holding the one that is in ``self._idle``.
        """
        bucket = self._idle.get(key)
        if not bucket:
            return
        moment = time.monotonic() if now is None else now
        while bucket:
            conn, parked_at = bucket[0]
            if moment - parked_at <= self.idle_ttl_s:
                break
            bucket.popleft()
            _close_quietly(conn)
        if not bucket:
            self._idle.pop(key, None)


def _close_quietly(conn: http.client.HTTPConnection) -> None:
    """Close a connection, ignoring a failure to close something being discarded anyway."""
    try:
        conn.close()
    except OSError:
        pass


_shared_lock = threading.Lock()
_shared_pool: UpstreamPool | None = None


def shared_pool() -> UpstreamPool:
    """The process-wide pool the relay's listeners share.

    One pool per process, not one per lease or per listener: the sockets are worth keeping precisely
    because turns from different runs to the same provider endpoint can reuse each other's
    handshake, and the relay's Unix-socket listener (PRD-108 ``ES-R3``) and its loopback listener
    are the same handler over the same credentials.
    """
    global _shared_pool
    with _shared_lock:
        if _shared_pool is None:
            _shared_pool = UpstreamPool()
        return _shared_pool
