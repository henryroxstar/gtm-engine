"""The relay's upstream attempt loop: gateway headers, failover, and the cooldown (PRD-109 ``FS-R2``).

:meth:`send` is the one place the relay talks to a model provider. It owns three things that used to
be spread through the handler or did not exist at all:

* **Cloudflare AI Gateway headers.** When the lease's upstream is ``gateway.ai.cloudflare.com``, the
  turn carries ``cf-aig-authorization`` (the operator's gateway token) and ``cf-aig-metadata``. A
  turn whose request declares ``tools`` also carries ``cf-aig-cache-ttl: 0`` — a tool-use turn is a
  conversation state the gateway must not serve from cache, because the cached answer would describe
  tool calls this run never made.
* **Multi-key failover, Anthropic only.** A response that arrives at the header stage with
  :data:`RETRYABLE_STATUSES` is retried on the next credential. The fallback list is built from
  ``ANTHROPIC_FALLBACK_API_KEYS`` and is attached to Anthropic leases ONLY: a DeepSeek lease that
  consumed an Anthropic key would bill the wrong provider and leak one tenant's credential path into
  another's turn, which is what ``FS-T3`` clause 3 exists to catch.
* **The platform cooldown.** When *every* key came back ``429``, the platform — not this run — is
  rate-limited, so the end time is published to Redis for the claim loop to pace on. A DeepSeek lease
  never publishes: its ``429`` says nothing about Anthropic's budget, and pausing the whole fleet
  because one cheap-worker key was throttled would be a self-inflicted outage.

Nothing here streams on its own: the caller passes the handler's own stream function, so the SSE
path, the chunked framing and the "were the headers already sent" bookkeeping stay in the one place
that owns the client connection.
"""

from __future__ import annotations

import http.client
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from gtm_core import llm_cooldown

from .model_relay_pool import STREAM_TIMEOUT_S, PoolKey, UpstreamPool, pool_key_of

__all__ = [
    "AIG_HOST",
    "MAX_ATTEMPTS",
    "PROVIDER_ANTHROPIC",
    "PROVIDER_DEEPSEEK",
    "RETRYABLE_STATUSES",
    "Attempt",
    "UpstreamTarget",
    "anthropic_fallback_keys",
    "credential_attempts",
    "gateway_headers",
    "is_aig_host",
    "send",
]

log = logging.getLogger(__name__)

#: Cloudflare AI Gateway's universal endpoint. Matched EXACTLY (not as a substring): a suffix test
#: would admit ``gateway.ai.cloudflare.com.attacker.example``.
AIG_HOST = "gateway.ai.cloudflare.com"

#: The only provider whose keys may be failed over to. See the module docstring.
PROVIDER_ANTHROPIC = "anthropic"

#: The cheap bulk-draft worker's provider. Named so the exclusion is a constant and not a literal
#: spelled at each call site: a lease carrying this provider gets one attempt and never paces the
#: fleet, because its ``429`` says nothing about Anthropic's budget.
PROVIDER_DEEPSEEK = "deepseek"

#: Statuses worth another key. All of them are "the provider could not take this now", not "this
#: request was wrong" — a 400 or 401 is never retried, because a second key would fail identically
#: and the delay would be pure.
RETRYABLE_STATUSES = frozenset({429, 502, 503, 504, 529})

#: Credentials tried per turn. 4 x the pool's 12s connect/header budget = 48s, which still fits
#: inside the relay's own 60s client timeout — the bound ``FS-R2`` asks for. A longer fallback list
#: is truncated rather than allowed to overrun the turn.
MAX_ATTEMPTS = 4

#: Separators accepted in ``ANTHROPIC_FALLBACK_API_KEYS``, so an operator can write a comma list or
#: a newline list in a secret manager without guessing which one this reads.
_KEY_SEPARATORS = (",", "\n", "\r", " ", "\t")

_StreamFn = Callable[[http.client.HTTPResponse], None]


@dataclass(frozen=True)
class UpstreamTarget:
    """Where one turn goes: endpoint plus the request path within it."""

    scheme: str
    host: str
    port: int
    path: str

    @property
    def key(self) -> PoolKey:
        return pool_key_of(self.scheme, self.host, self.port)


@dataclass(frozen=True)
class Attempt:
    """One credential to present upstream. Exactly one of the two fields is normally set."""

    api_key: str = ""
    auth_token: str = ""


@dataclass(frozen=True)
class Gateway:
    """What the AI Gateway headers need. Empty token means the gateway is not configured."""

    aig_token: str = ""
    workspace_id: str = ""
    run_id: str = ""


@dataclass(frozen=True)
class LeaseFacts:
    """The lease fields ``send`` needs, without importing the relay (which imports this)."""

    provider: str = PROVIDER_ANTHROPIC
    fallback_api_keys: tuple[str, ...] = ()
    gateway: Gateway = Gateway()


def is_aig_host(host: str) -> bool:
    """Whether ``host`` is Cloudflare AI Gateway's endpoint."""
    return host.strip().rstrip(".").lower() == AIG_HOST


def gateway_headers(gateway: Gateway, *, tool_use: bool) -> dict[str, str]:
    """The ``cf-aig-*`` headers for one turn; empty when no gateway token is configured.

    ``cf-aig-metadata`` carries the workspace and run identifiers RAW, following the PRD literally.
    That is consistent with what the repo already sends sub-processors, and is the reason it is not
    hashed: the Art. 28 sub-processor list registers ``agent/model_key_relay.py`` as sending
    Anthropic "run prompts, drafted content, and the customer-PII-bearing stages", and
    ``gtm_core/observability.py``'s Sentry ``before_send`` already attaches ``workspace_id`` and
    ``run_id`` as *safe* context tags. ``gtm_core/keyed_hash.py`` is the mechanism for a record kept
    about an erased PERSON, not for a tenant's own identifiers.
    """
    out: dict[str, str] = {}
    if gateway.aig_token:
        out["cf-aig-authorization"] = f"Bearer {gateway.aig_token}"
    metadata: dict[str, str] = {}
    if gateway.workspace_id:
        metadata["workspace_id"] = gateway.workspace_id
    if gateway.run_id:
        metadata["run_id"] = gateway.run_id
    if metadata:
        out["cf-aig-metadata"] = json.dumps(metadata, separators=(",", ":"))
    if tool_use:
        # Never cache a turn that drove tools: the cached body would describe tool calls this run
        # did not make, and a replayed one would skip the side effects the run asked for.
        out["cf-aig-cache-ttl"] = "0"
    return out


def declares_tools(body: bytes) -> bool:
    """Whether a Messages API request body declares a non-empty ``tools`` array.

    The substring probe first: it is a sound necessary condition, so the overwhelmingly common
    no-tools turn never pays a ``json.loads`` on a body that can be megabytes. A body that cannot be
    parsed is treated as not declaring tools — the conservative direction here is *not* to disable
    caching on a guess, because a mis-parse would silently turn off gateway caching for every turn.
    """
    if b'"tools"' not in body:
        return False
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, ValueError):
        return False
    if not isinstance(parsed, Mapping):
        return False
    tools = parsed.get("tools")
    return isinstance(tools, Sequence) and not isinstance(tools, str | bytes) and len(tools) > 0


def anthropic_fallback_keys(raw: str) -> tuple[str, ...]:
    """Parse ``ANTHROPIC_FALLBACK_API_KEYS`` into the keys failover may present, in order.

    Truncated to :data:`MAX_ATTEMPTS` - 1 so the whole sequence provably finishes inside the relay's
    client timeout: a 9-key list would be 9 x 12s of connect budget on a turn the client gave up on
    at 60s. Duplicates and empties are dropped — an operator pasting the primary key into the
    fallback list would otherwise burn one attempt re-presenting a key that just said 429.
    """
    text = (raw or "").strip()
    if not text:
        return ()
    for sep in _KEY_SEPARATORS:
        text = text.replace(sep, ",")
    seen: dict[str, None] = {}
    for part in text.split(","):
        key = part.strip()
        if key:
            seen.setdefault(key, None)
    return tuple(list(seen)[: MAX_ATTEMPTS - 1])


def credential_attempts(api_key: str, auth_token: str, facts: LeaseFacts) -> tuple[Attempt, ...]:
    """The credential sequence for one turn: the lease's own, then Anthropic fallbacks.

    The provider check is the enforcement point, not a comment: a non-Anthropic lease gets exactly
    one attempt whatever ``fallback_api_keys`` holds, so a DeepSeek turn cannot present an Anthropic
    key even if a future call site populated the field by mistake.
    """
    first = Attempt(api_key=api_key, auth_token=auth_token)
    if facts.provider != PROVIDER_ANTHROPIC:
        return (first,)
    return (first, *(Attempt(api_key=k) for k in facts.fallback_api_keys))


def _apply_attempt(headers: dict[str, str], attempt: Attempt) -> dict[str, str]:
    """A copy of ``headers`` presenting exactly one credential."""
    out = dict(headers)
    out.pop("x-api-key", None)
    out.pop("X-Api-Key", None)
    out.pop("authorization", None)
    out.pop("Authorization", None)
    if attempt.api_key:
        out["x-api-key"] = attempt.api_key
    if attempt.auth_token:
        out["Authorization"] = f"Bearer {attempt.auth_token}"
    return out


def _drain(resp: http.client.HTTPResponse) -> bool:
    """Read a refused response's (small) body to EOF; True when it ended cleanly.

    Draining is what makes the socket reusable, and a retryable status is an error body — bounded by
    the provider, not by us — so this cannot become the multi-megabyte read a streaming turn does.
    """
    try:
        while resp.read(4096):
            pass
    except (OSError, http.client.HTTPException):
        return False
    return not resp.will_close


def _get_response(
    pool: UpstreamPool,
    target: UpstreamTarget,
    method: str,
    body: bytes,
    headers: dict[str, str],
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    """Send one attempt and return its connection and response, retrying a stale pooled socket once.

    The stale retry is the pooled-socket half of the deal this module makes with
    :class:`~agent.model_relay_pool.UpstreamPool`: a socket parked for up to 60s may have been closed
    by the provider in the meantime, and the only way to find out is to use it. Finding out must
    cost one transparent retry, not a failed turn — so a connection that came off the idle list gets
    exactly one fresh replacement before the attempt is given up on.
    """
    conn = pool.acquire(target.key)
    from_pool = True
    for _ in range(2):
        try:
            conn.request(method, target.path, body=body, headers=headers)
            resp = conn.getresponse()
            if conn.sock is not None:
                conn.sock.settimeout(STREAM_TIMEOUT_S)
            return conn, resp
        except (OSError, http.client.HTTPException) as exc:
            pool.release(target.key, conn, reusable=False)
            # A header-phase timeout is the 12s attempt budget being spent, not a stale socket: it
            # goes back to the attempt loop to spend the NEXT credential, not a second connection.
            if not from_pool or isinstance(exc, TimeoutError):
                raise
            # Only a socket that came off the idle list earns the replacement: a brand-new
            # connection that failed is a real failure, and retrying it would just be slower.
            from_pool = False
            conn = pool.acquire_fresh(target.key)
    raise http.client.BadStatusLine(
        "unreachable"
    )  # pragma: no cover — the loop always returns/raises


def send(
    *,
    pool: UpstreamPool,
    target: UpstreamTarget,
    method: str,
    body: bytes,
    headers: Mapping[str, str],
    facts: LeaseFacts,
    stream: _StreamFn,
    api_key: str = "",
    auth_token: str = "",
) -> None:
    """Deliver one turn upstream, failing over across credentials, and pace the fleet if all say 429.

    Raises the last transport error when no attempt produced a response at all; a response that did
    arrive — including a final ``429`` — is streamed to the caller's client untouched, so the CLI
    sees the provider's real status and runs its own backoff rather than a synthesised 502.
    """
    attempts = credential_attempts(api_key, auth_token, facts)
    # The host check is the enforcement point, not a convenience: ``cf-aig-authorization`` is a
    # bearer token, and sending it to anything other than Cloudflare's own gateway endpoint would
    # hand a third-party upstream the operator's gateway credential. A lease whose token was set but
    # whose upstream is api.anthropic.com therefore sends no cf-aig-* header at all.
    extra = (
        gateway_headers(facts.gateway, tool_use=declares_tools(body))
        if is_aig_host(target.host)
        else {}
    )
    statuses: list[int] = []
    retry_after = llm_cooldown.COOLDOWN_MIN_S
    last_error: Exception | None = None

    for index, attempt in enumerate(attempts):
        outgoing = _apply_attempt({**headers, **extra}, attempt)
        is_last = index == len(attempts) - 1
        try:
            conn, resp = _get_response(pool, target, method, body, outgoing)
        except (OSError, http.client.HTTPException) as exc:
            last_error = exc
            continue
        if resp.status in RETRYABLE_STATUSES and not is_last:
            statuses.append(resp.status)
            if resp.status == 429:
                retry_after = llm_cooldown.retry_after_s(resp.getheaders())
            reusable = _drain(resp)
            pool.release(target.key, conn, reusable=reusable)
            continue
        statuses.append(resp.status)
        if resp.status == 429:
            retry_after = llm_cooldown.retry_after_s(resp.getheaders())
        _stream_and_release(pool, target, conn, resp, stream)
        _maybe_publish_cooldown(statuses, retry_after, facts)
        return

    _maybe_publish_cooldown(statuses, retry_after, facts)
    if last_error is not None:
        raise last_error


def _stream_and_release(
    pool: UpstreamPool,
    target: UpstreamTarget,
    conn: http.client.HTTPConnection,
    resp: http.client.HTTPResponse,
    stream: _StreamFn,
) -> None:
    """Hand the response to the caller's streamer, then park or poison the socket accordingly.

    ``reusable`` is True only when the stream reached EOF without raising AND the provider did not
    ask to close. An aborted turn leaves unread bytes on the socket, and parking that socket would
    hand the next turn a stream beginning with this turn's tail — so it is closed instead. This is
    the poisoned-socket clause, and it is why the decision lives here rather than in the pool: only
    the streaming site knows whether EOF was reached.
    """
    clean = False
    try:
        stream(resp)
        clean = True
    finally:
        pool.release(target.key, conn, reusable=clean and not resp.will_close)


def _maybe_publish_cooldown(statuses: Sequence[int], retry_after: float, facts: LeaseFacts) -> None:
    """Publish the fleet cooldown when every key that answered said ``429`` — Anthropic leases only.

    "Every status observed was a 429, and at least one was" is the condition — not "some key said
    429", and not "every attempt failed":

    * a mix of ``429`` and ``503`` paces nothing. That is a provider having a bad minute, and
      pausing every worker in the fleet for it would turn one tenant's retryable error into a
      platform-wide stall;
    * an empty ``statuses`` paces nothing. No attempt ever produced a response, which is a network
      failure rather than a rate limit;
    * ``429`` from every key that answered, with a later key failing to connect at all, DOES pace.
      This is slightly wider than the PRD's literal "all keys return 429", deliberately: two keys
      saying the platform is throttled is evidence about the platform, and the third one not
      answering does not retract it. The cost of being wrong here is at most the key's own 60s TTL.
    """
    if facts.provider != PROVIDER_ANTHROPIC or not statuses:
        return
    if any(status not in (429, 529) for status in statuses):
        return
    until = time.time() + llm_cooldown.clamp_cooldown_s(retry_after)
    if not llm_cooldown.publish_sync(until):
        log.warning("could not publish the provider cooldown; the fleet will not pace this burst")
