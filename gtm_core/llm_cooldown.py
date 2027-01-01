"""The platform-wide provider cooldown: one Redis key, one encoding, one clamp (PRD-109 ``FS-R2``).

When every Anthropic key the relay holds comes back ``429``, the platform is being rate-limited, and
claiming another run only produces another run that cannot be served. So the model relay publishes an
end time here and the claim loop reads it:
``SET gtm:llm:cooldown <epoch second the cooldown ends> EX 60``.

Two processes, one key, one encoding — which is why the name lives here rather than in each side's own
copy. The writer is the model relay, which sits in ``agent/`` and may import only ``gtm_core``
(``tach.toml``); the readers are ``backend``'s readiness probe, its claim loop, and the fair-share wire
fields in ``backend/services/runs/fair_lane.py``. Every one of them reaches the name and the value
shape through this module, so a rename cannot leave a reader polling a key nobody writes.

**Redis is latency, never correctness** (``CLAUDE.md``). Every function here degrades to "no
cooldown": an unreachable Redis costs the fleet its pacing for as long as the outage lasts and changes
no claim decision, because what the queue claims and in what order is Postgres' (``claim_next_run``,
V124). Nothing in this module raises.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterable

__all__ = [
    "COOLDOWN_KEY",
    "COOLDOWN_MAX_S",
    "COOLDOWN_MIN_S",
    "COOLDOWN_TTL_S",
    "REDIS_URL_ENV",
    "clamp_cooldown_s",
    "encode_value",
    "parse_epoch",
    "publish_sync",
    "retry_after_s",
]

#: FS-R2's cooldown key. Written by the relay, read by the readiness probe and the claim loop.
COOLDOWN_KEY = "gtm:llm:cooldown"

#: The key's own expiry. It bounds a lost writer: a relay that dies mid-publish cannot hold the
#: fleet back for longer than this, whatever end time it managed to write.
COOLDOWN_TTL_S = 60

#: A provider that says "retry in 0.4s" is still saying "not now", and one that says "retry in an
#: hour" is saying something this key's own 60s TTL cannot express — so both ends are clamped.
COOLDOWN_MIN_S = 2.0
COOLDOWN_MAX_S = 60.0

#: Where the Redis address comes from. Named here so the writer and the readers cannot disagree
#: about it, and so ``docs/reference/env-registry.toml`` has one spelling to point at.
REDIS_URL_ENV = "REDIS_URL"


def clamp_cooldown_s(seconds: float) -> float:
    """Clamp a provider's ``Retry-After`` into the range this key is allowed to express."""
    return max(COOLDOWN_MIN_S, min(COOLDOWN_MAX_S, float(seconds)))


def encode_value(until_epoch_s: float) -> str:
    """The key's value: the epoch second the cooldown ends, as text.

    ``repr`` of a float round-trips exactly, so a reader on the other side of Redis gets back the
    number that was written rather than a rounded copy of it.
    """
    return repr(float(until_epoch_s))


def parse_epoch(raw: object) -> float | None:
    """The epoch second a stored value ends at, or ``None`` for absent/unreadable.

    ``None`` (not ``0.0``) is the honest answer for "no cooldown", and it is what every reader
    turns into "do not pace". Redis hands bytes back; a hand-written key may hold anything, so an
    unparseable value is treated exactly like an absent one rather than raising into a claim loop.
    """
    if raw is None:
        return None
    if isinstance(raw, bytes | bytearray):
        raw = bytes(raw).decode("utf-8", "replace")
    try:
        return float(str(raw))
    except (TypeError, ValueError):
        return None


def retry_after_s(headers: Iterable[tuple[str, str]] | None) -> float:
    """A response's ``Retry-After`` in seconds, clamped; the floor when it is absent or unparseable.

    Only the delta-seconds form is honoured. The HTTP-date form is not: a provider that answers
    "retry after <date>" is answering a question about its own clock, and guessing the skew between
    that clock and this one to derive a cooldown would be a worse number than the 2s floor.
    """
    if headers is None:
        return COOLDOWN_MIN_S
    for name, value in headers:
        if name.lower() != "retry-after":
            continue
        try:
            return clamp_cooldown_s(float(value.strip()))
        except (AttributeError, TypeError, ValueError):
            return COOLDOWN_MIN_S
    return COOLDOWN_MIN_S


def publish_sync(
    until_epoch_s: float, *, url: str = "", timeout_s: float = 2.0, redis_url_env: str = ""
) -> bool:
    """Best-effort synchronous ``SET`` of the cooldown, for the relay's request thread.

    Synchronous because the relay is a ``ThreadingHTTPServer`` over ``http.client``: it has no event
    loop to await on, and blocking one request thread for up to ``timeout_s`` is cheaper than losing
    the fleet's pacing. Returns whether the write landed — a ``False`` is logged by the caller and
    costs pacing only, never correctness, so no failure mode here is allowed to propagate into a
    model turn that would otherwise have succeeded.

    A short timeout on both connect and socket is deliberate: this runs on the path that just
    discovered the provider is overloaded, which is exactly when the local Redis is also most likely
    to be slow, and a 2s stall there must not become the 60s client timeout.
    """
    target = (url or os.environ.get(redis_url_env or REDIS_URL_ENV, "") or "").strip()
    if not target and not redis_url_env:
        fallback = (os.environ.get("RATELIMIT_STORAGE_URI", "") or "").strip()
        if fallback.startswith(("redis://", "rediss://")):
            target = fallback
    if not target:
        return False
    try:
        # Optional infra dependency, absent in the OSS carve — imported here so an installation
        # without Redis still loads this module and simply never paces.
        from redis import Redis  # noqa: PLC0415
        from redis.exceptions import RedisError  # noqa: PLC0415
    except ImportError:
        return False
    client = None
    try:
        client = Redis.from_url(target, socket_timeout=timeout_s, socket_connect_timeout=timeout_s)
        return bool(client.set(COOLDOWN_KEY, encode_value(until_epoch_s), ex=COOLDOWN_TTL_S))
    except (OSError, ValueError, RedisError):
        # Pacing is latency, never correctness: an unreachable Redis must not break a model turn
        # that would otherwise have succeeded, so the failure is a False the caller logs.
        return False
    finally:
        if client is not None:
            with contextlib.suppress(OSError, RedisError):
                client.close()
