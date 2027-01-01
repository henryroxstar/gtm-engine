"""The shared sequencer adapter: route allowlist, redaction, retry policy, rate-limit hook, and the
contract every vendor (Instantly, Smartlead, lemlist; Saleshandy last) fills in.

WHY A ROUTE ALLOWLIST. No vendor's API key separates "edit a campaign" from "activate it" (RES §2.1), so
"the tool does not exist" is not enough on its own: a bug in a tool, or a hand-built path, must not be able
to reach an activate, reply, or do-not-contact-remove route. Every request an adapter makes passes
:func:`route_verdict` first. A request outside ``ALLOWED_ROUTES``, or inside ``DENIED_ROUTES``, is refused
**by returning a ``[sequencer-error]`` string** (the dispatchers parse strings; a raise would turn a refusal
into a crash) before any bytes are built. The host is a constant on the adapter class and never an argument,
profile value or env var (outside tests), so the check cannot be steered to another destination.

The deny vocabulary for TOOL NAMES lives in ``gtm_core.sequencer_vocab``; the deny list for HTTP ROUTES lives
here, per adapter, as ``DENIED_ROUTES`` — the one home of that vocabulary (a ``dnc_write_remove`` capability
row set ``true`` would resolve as *granted*, inverting the registry's meaning).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, quote_plus

import httpx

from gtm_core.sequencer_vocab import ERROR_PREFIX, NOT_CONFIGURED

log = logging.getLogger(__name__)
# httpx logs full request URLs at INFO, and Smartlead's key rides in the query string.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

HTTP_TIMEOUT_S = 30.0
MAX_RETRIES = 2
MAX_RETRY_AFTER_S = 10.0
#: Re-asks of the limiter per request before the call is refused (about a minute of waiting).
MAX_BUDGET_WAITS = 7

#: The env var the stdio server reads its single key from. mcp_config sets exactly the active vendor's
#: key here (and nothing for any other vendor), so a server can only ever hold one vendor's credential.
API_KEY_ENV = "GTM_SEQUENCER_API_KEY"
PROVIDER_ENV = "GTM_SEQUENCER_PROVIDER"

#: The only characters an allowed path may contain. No ``%`` (no encoding games), no ``.`` (no ``..``),
#: no ``@``, ``?``, ``#``, ``\\``, whitespace or control characters.
_PATH_CHARS = re.compile(r"/[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-]+)*")
_ID = r"[A-Za-z0-9_\-]+"


def err(detail: str) -> str:
    """A sequencer failure string. Every refusal and failure from this package goes through here."""
    return f"{ERROR_PREFIX} {detail}"


def route(method: str, pattern: str) -> Route:
    """``route("GET", "/campaigns/{id}")`` — ``{id}`` matches one opaque id segment, nothing else."""
    regex = re.escape(pattern).replace(re.escape("{id}"), _ID).replace(re.escape("{id2}"), _ID)
    return Route(method.upper(), re.compile(regex))


@dataclass(frozen=True)
class Route:
    method: str
    pattern: re.Pattern[str]

    def matches(self, method: str, path: str) -> bool:
        return self.method == method and self.pattern.fullmatch(path) is not None


def route_verdict(
    method: str, path: Any, allowed: tuple[Route, ...], denied: tuple[Route, ...]
) -> str | None:
    """``None`` when ``(method, path)`` may be sent; otherwise the reason it may not.

    Hostile input is refused before any pattern is consulted: a non-string, an absolute URL, a path with
    ``//``, ``..``, ``%``, ``\\``, a query or fragment, whitespace or control characters, or a method that is
    not exactly upper-case ``GET``/``POST``/``PUT``/``PATCH``/``DELETE``.
    """
    if not isinstance(method, str) or method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        return "method is not an allowed HTTP method"
    if not isinstance(path, str) or not _PATH_CHARS.fullmatch(path):
        return "path is not a plain relative route"
    if any(r.matches(method, path) for r in denied):
        return "route is on the never-send list"
    if not any(r.matches(method, path) for r in allowed):
        return "route is not on the allowlist"
    return None


def redact(text: str, secrets: list[str]) -> str:
    """Replace every secret, in raw, percent-encoded and plus-encoded form, with ``***``."""
    for secret in secrets:
        if not secret:
            continue
        for form in {secret, quote(secret, safe=""), quote_plus(secret)}:
            text = text.replace(form, "***")
    return text


# ── rate limiting ────────────────────────────────────────────────────────────────────────────────────────


class RateLimiter:
    """The seam a shared limiter plugs into. ``acquire`` returns seconds to wait (0 = go).

    The default is per-process. The backend installs a ``(workspace, provider)`` bucket held in Postgres or
    Redis so every brain session, worker, sweep and verify probe shares one budget (PRD §3.A).
    """

    async def acquire(self, provider: str, cost: int = 1) -> float:  # pragma: no cover - interface
        return 0.0


class InProcessLimiter(RateLimiter):
    """A token bucket. Correct for one process only; see the class above."""

    def __init__(self, per_minute: int) -> None:
        self._capacity = float(per_minute)
        self._tokens = float(per_minute)
        self._rate = per_minute / 60.0
        self._stamp = time.monotonic()

    async def acquire(self, provider: str, cost: int = 1) -> float:
        now = time.monotonic()
        self._tokens = min(self._capacity, self._tokens + (now - self._stamp) * self._rate)
        self._stamp = now
        if self._tokens >= cost:
            self._tokens -= cost
            return 0.0
        return (cost - self._tokens) / self._rate


# ── the contract ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class CampaignState:
    """What a dispatcher needs to decide whether a campaign may be enrolled into."""

    status: Any  # the vendor's raw value, exactly as read (type matters)
    extra: Mapping[str, Any] = field(default_factory=dict)  # e.g. lemlist's ``autoReview``


class SequencerAdapter:
    """One vendor. Subclasses set the class data and implement the methods they support.

    Every tool method returns a JSON **string** in the Saleshandy-shaped envelope the engine's consumers
    already parse (``{"payload": …}``), or a ``[sequencer-error] …`` string — never raises. A vendor that has
    no such concept (e.g. one global block list) still returns the shape (a single list).
    """

    PROVIDER: str = ""
    BASE_URL: str = (
        ""  # https, hardcoded host, no trailing slash. Never configurable outside tests.
    )
    ALLOWED_ROUTES: tuple[Route, ...] = ()
    DENIED_ROUTES: tuple[Route, ...] = ()
    #: Exact-type, exact-value statuses a campaign may have for enrolment to proceed (PRD §2).
    NON_SENDING_STATES: frozenset[Any] = frozenset()
    #: Safety flags sent on every enrol request; the dispatcher refuses an adapter that does not pin them.
    PINNED_ENROLL_FLAGS: Mapping[str, Any] = {}
    #: The tag this vendor replaces with the mailbox signature, or "" when it needs none.
    SIGNATURE_TAG: str = ""
    #: ``(what it is, exact tag)``: wording the vendor sends only where an email carries the tag, so every
    #: live email must carry each one (:meth:`missing_tag`).
    REQUIRED_TAGS: tuple[tuple[str, str], ...] = ()
    REQUESTS_PER_MINUTE = 60
    MAX_ENROLL_ROWS: int = 400
    #: The most values one do-not-contact add may carry.
    MAX_DNC_ADD: int = 500

    @classmethod
    def is_dnc_address(cls, value: Any) -> bool:
        """Whether ``dnc_add`` takes this address and ``dnc_values`` gives it back unchanged. One refused
        value fails its whole batch, so a caller asks first. Lower-case ASCII only: the vendor's values
        are casefolded when they are read, and ``ß`` would come back as ``ss``."""
        return (
            isinstance(value, str)
            and value.isascii()
            and value == value.strip().lower()
            and cls._takes_dnc_address(value)
        )

    @staticmethod
    def _takes_dnc_address(value: str, /) -> bool:
        """This vendor's own address rule, the one its ``dnc_add`` refuses by."""
        return re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) is not None

    def __init__(
        self,
        api_key: str | None = None,
        *,
        limiter: RateLimiter | None = None,
        base_url: str | None = None,
    ) -> None:
        self._key = api_key if api_key is not None else os.environ.get(API_KEY_ENV)
        self.limiter = limiter or InProcessLimiter(self.REQUESTS_PER_MINUTE)
        # ``base_url`` exists for tests that point at a local fake. Production never passes it.
        self._base = (base_url or self.BASE_URL).rstrip("/")

    # -- auth: subclasses override what differs --------------------------------------------------------
    def auth_headers(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}"}

    def auth_params(self, key: str) -> dict[str, str]:
        return {}

    def secrets(self, key: str) -> list[str]:
        return [key]

    # -- the one request path ---------------------------------------------------------------------------
    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        gated: bool = False,
    ) -> tuple[Any, str | None]:
        """Send one request. Returns ``(parsed_json, None)`` or ``(None, "[sequencer-error] …")``.

        ``gated=True`` marks an enrol or do-not-contact-add POST: it is **never retried** (no vendor offers
        an idempotency key, so a repeat could double-send), and a timeout is reported as unknown.
        """
        method = method.upper() if isinstance(method, str) else method
        verdict = route_verdict(method, path, self.ALLOWED_ROUTES, self.DENIED_ROUTES)
        if verdict is not None:
            return None, err(f"refused: {verdict}")
        if not self._key:
            return None, NOT_CONFIGURED
        url = f"{self._base}{path}"
        merged = {**(params or {}), **self.auth_params(self._key)}
        secrets = self.secrets(self._key)
        attempts = 1 if gated else MAX_RETRIES + 1
        for attempt in range(attempts):
            if not await self._wait_for_budget():
                return None, err("rate limited: the shared request budget stayed exhausted")
            try:
                async with httpx.AsyncClient(
                    timeout=HTTP_TIMEOUT_S, follow_redirects=False
                ) as client:
                    resp = await client.request(
                        method,
                        url,
                        params=merged or None,
                        json=json_body,
                        headers={
                            **self.auth_headers(self._key),
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                        },
                    )
            except httpx.HTTPError as exc:
                if method == "GET" and attempt + 1 < attempts:
                    continue
                return None, err(f"request failed: {redact(type(exc).__name__, secrets)}")
            if resp.status_code == 429 and attempt + 1 < attempts:
                wait = _retry_after(resp)
                if wait is not None:
                    await asyncio.sleep(wait)
                    continue
            if not resp.is_success:
                # 3xx lands here too: a redirect is never followed.
                return None, err(f"HTTP {resp.status_code}")
            try:
                return resp.json(), None
            except ValueError:
                return None, err("non-JSON response")
        return None, err(
            "request failed: retries exhausted"
        )  # pragma: no cover - loop always returns

    async def _wait_for_budget(self) -> bool:
        """Ask the limiter until it says go. A shared limiter can ask for longer than one capped sleep, and
        a single capped sleep would let the call through over the vendor's cap; so sleep in capped slices and
        ask again, and give up (a refusal string, never a burst) after about a minute."""
        for _ in range(MAX_BUDGET_WAITS):
            delay = await self.limiter.acquire(self.PROVIDER)
            if delay <= 0:
                return True
            await asyncio.sleep(min(delay, MAX_RETRY_AFTER_S))
        return False

    async def request_json(self, method: str, path: str, **kw: Any) -> str:
        """``request`` for tools that hand the vendor body straight back: a JSON string or an error."""
        data, failure = await self.request(method, path, **kw)
        return failure if failure is not None else json.dumps(data, ensure_ascii=False)

    # -- the gated, Python-only side (NOT tools) --------------------------------------------------------
    async def campaign_state(self, campaign_id: str) -> CampaignState | str:
        raise NotImplementedError

    def is_non_sending(self, state: CampaignState) -> bool:
        """Exact type and exact value: ``False``, ``0.0``, ``"0"`` and a padded or re-cased string are all
        refused where the vendor's documented value is an int or an upper/lower-case string."""
        return any(
            type(state.status) is type(ok) and state.status == ok for ok in self.NON_SENDING_STATES
        )

    def comparable_content(self, content: str) -> str:
        """``content`` as the operator approved it. An adapter that appends something of its own (a signature
        tag, lemlist's unsubscribe footer) overrides this to take it off before the dispatcher compares copy,
        and lists it in ``REQUIRED_TAGS``: once it is taken off, only that check can see it was deleted."""
        return content

    def missing_tag(
        self, steps: list[dict], tags: tuple[tuple[str, str], ...] | None = None
    ) -> str | None:
        """Which live email lacks one of ``tags`` (default ``REQUIRED_TAGS``), in plain words, or ``None``.
        ``steps`` is what ``campaign_copy`` returned; a switched-off variant is never sent, so it is skipped."""
        for number, step in enumerate(steps, start=1):
            for variant in step["variants"]:
                if variant.get("disabled") is True:
                    continue
                for what, tag in self.REQUIRED_TAGS if tags is None else tags:
                    if tag not in variant["content"]:
                        return f"step {number} does not include {what} ({tag})"
        return None

    def signature_gap(self, steps: list[dict]) -> str | None:
        """Why the mailbox signature would not reach every recipient, or ``None`` when it would."""
        if all(v.get("disabled") is True for step in steps for v in step["variants"]):
            return "the campaign has no emails yet"
        bare = self.missing_tag(steps, (("the mailbox signature", self.SIGNATURE_TAG),))
        return bare and f"{bare}, so that email would carry no postal address"

    async def campaign_copy(self, campaign_id: str) -> list[dict] | str:
        """The staged steps as ``[{"step_id", "variants": [{"subject", "content"}]}]``, or an error."""
        raise NotImplementedError

    async def read_settings(self, campaign_id: str) -> dict | str:
        """Normalised compliance settings (PRD §3.B). ``None`` means *not readable* — never a pass."""
        raise NotImplementedError

    async def enroll(self, campaign_id: str, rows: list[dict]) -> str:
        """The ONE enrol request (``gated=True``). Returns the raw JSON string or an error string."""
        raise NotImplementedError

    async def dnc_add(self, values: list[str]) -> str:
        """The ONE do-not-contact add request (``gated=True``)."""
        raise NotImplementedError

    async def dnc_values(self) -> set[str] | str:
        """Every block-list value, casefolded and trimmed, for read-back. An incomplete read is an error."""
        raise NotImplementedError


def not_supported(adapter: SequencerAdapter, what: str) -> str:
    return err(f"{what} is not supported on {adapter.PROVIDER or 'this sequencer'}")


Tool = Callable[..., Awaitable[str]]


#: The brain-facing tool surface, in the Saleshandy names every skill and consumer already uses. A vendor
#: implements the ones it supports; the rest answer "not supported" rather than raising.
TOOL_METHODS: tuple[str, ...] = (
    "list_email_accounts",
    "list_sequences",
    "create_sequence",
    "add_sequence_step",
    "add_step_variant",
    "create_schedule",
    "add_email_accounts_to_sequence",
    "get_sequence_stats",
    "get_consolidated_stats",
    "get_sequence_settings",
    "update_sequence_settings",
    "list_dnc_lists",
    "get_dnc_items",
    "get_unibox_categories",
    "get_outcomes",
    "get_inbox_threads",
    "get_thread",
)


def _unsupported(name: str) -> Callable[..., Awaitable[str]]:
    async def method(self: SequencerAdapter, *_a: Any, **_k: Any) -> str:
        return not_supported(self, name)

    method.__name__ = name
    return method


for _name in TOOL_METHODS:
    setattr(SequencerAdapter, _name, _unsupported(_name))


def _retry_after(resp: httpx.Response) -> float | None:
    """Seconds the vendor asked us to wait on a 429, capped; ``None`` when it did not say (no blind retry)."""
    raw = resp.headers.get("retry-after")
    try:
        seconds = float(raw) if raw is not None else None
    except ValueError:
        return None
    return None if seconds is None or seconds < 0 else min(seconds, MAX_RETRY_AFTER_S)


def enrol_aggregate(
    dispatched: int,
    skipped: int = 0,
    failed: int = 0,
    unknown: int = 0,
    *,
    complete: bool = True,
    extra: dict | None = None,
) -> str:
    """The ONE shape an adapter's ``enroll`` returns on a reply it understands.

    ``{"payload": {"counts": {dispatched, skipped, failed, unknown}, "complete": bool}}`` plus any vendor
    detail under other keys. The dispatcher's classifier reads only ``payload.counts`` and ``complete``
    (``agent.enroll_intents.classify_provider_result``): ``dispatched`` needs the batch complete and at least
    one person enrolled; any ``unknown`` or an incomplete batch that enrolled someone is ``unknown``; a batch
    that enrolled nobody is ``failed``. A reply the adapter cannot read into these counts must NOT go through
    here — it returns ``err("request failed: …")``, which is ``unknown``.
    """
    counts = {"dispatched": dispatched, "skipped": skipped, "failed": failed, "unknown": unknown}
    body = {**(extra or {}), "payload": {"counts": counts, "complete": complete}}
    return json.dumps(body, ensure_ascii=False)
