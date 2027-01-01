"""Small shared helpers for the Smartlead adapter: the refusal exception, id and counter parsing, the
response envelope, and the decorator that gives every tool the "never raises, never leaks the key" contract.

A tool body raises :class:`Refuse` (through :func:`refuse`) instead of returning a string at every exit, so
each function stays small and every refusal is built the same way, from :func:`err`. Nothing here ever puts
an exception's message, a request URL or a vendor body into an error: only the exception's type name.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn

from agent.mcp.sequencer.adapter import err, redact

_NUM_RE = re.compile(r"[0-9]{1,18}")
_HTTP_TAIL = re.compile(r"HTTP (\d{3})$")


class Refuse(Exception):
    """Carries a complete ``[sequencer-error] ...`` string out of a helper to the tool wrapper."""

    def __init__(self, message: str) -> None:
        super().__init__("refused")  # the message is read from `.message`, never from str(exc)
        self.message = message


def refuse(detail: str) -> NoReturn:
    raise Refuse(err(detail))


def num_id(value: Any, what: str = "id") -> str:
    """A Smartlead id is a plain integer. Anything else (a path fragment, a negative, a float, a bool) is
    refused before a request is built, so a hostile id never reaches the route matcher."""
    if isinstance(value, bool):
        refuse(f"{what} must be a numeric id")
    text = str(value).strip() if isinstance(value, int | str) else ""
    if not _NUM_RE.fullmatch(text):
        refuse(f"{what} must be a numeric id")
    return text


def count(value: Any) -> int | None:
    """A counter as Smartlead types it: a whole number, or its digits as text. Anything else is not a count."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 15:
        return int(value)
    return None


def ok(payload: Any, message: str = "OK") -> str:
    """The Saleshandy-shaped success envelope the engine's consumers already parse."""
    return json.dumps({"message": message, "payload": payload}, ensure_ascii=False)


def list_of(data: Any, *keys: str) -> list:
    """The list inside a response that the docs show bare, wrapped in ``data``, or wrapped in a named key."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            if isinstance(data.get(key), list):
                return data[key]
    refuse("unexpected response shape from Smartlead")


def shown(value: Any, limit: int = 40) -> str:
    """A vendor value quoted back safely: printable, cut, never a secret (it is the vendor's, not ours)."""
    text = "".join(ch if ch.isprintable() else "?" for ch in str(value))
    return text if len(text) <= limit else text[: limit - 1] + "..."


def tool(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Wrap a tool or Python-side method: a :class:`Refuse` becomes its error string, any other exception
    becomes ``unexpected failure: <TypeName>`` (never the message), and a string result is scrubbed of the
    key in every form before it leaves."""

    @functools.wraps(fn)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            out = await fn(self, *args, **kwargs)
        except Refuse as stop:
            return self.scrub(stop.message)
        except Exception as exc:  # noqa: BLE001 - a tool never raises into the SDK connection
            return err(f"unexpected failure: {type(exc).__name__}")
        return self.scrub(out) if isinstance(out, str) else out

    return wrapper


class Plumbing:
    """The three things every Smartlead tool needs from the base adapter: scrub text, make a request that
    raises :class:`Refuse` on failure, and get a block-list request whose 401/403/404 says what it means."""

    _key: str | None

    def scrub(self, text: str) -> str:
        return redact(text, self.secrets(self._key or ""))  # type: ignore[attr-defined]

    async def _req(self, method: str, path: str, **kw: Any) -> Any:
        data, failure = await self.request(method, path, **kw)  # type: ignore[attr-defined]
        if failure is not None:
            raise Refuse(failure)
        return data

    async def _req_block(self, method: str, path: str, **kw: Any) -> Any:
        """A block-list call. A client-level key may not reach the block list (research doc 3.2); the answer
        is a refusal that says so, never a fallback to an admin key."""
        try:
            return await self._req(method, path, **kw)
        except Refuse as stop:
            hit = _HTTP_TAIL.search(stop.message)
            if hit and hit.group(1) in {"401", "403", "404"}:
                raise Refuse(
                    err(
                        f"HTTP {hit.group(1)} the block list is not reachable with this key "
                        "(a client-level key may not reach it; there is no admin-key fallback)"
                    )
                ) from None
            raise
