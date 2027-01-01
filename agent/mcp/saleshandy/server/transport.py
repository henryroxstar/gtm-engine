"""Saleshandy client core: wiring constants, the FastMCP app, workspace key binding,
request helpers, and the single REST call function (``_call``).

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1); every function and constant
is unchanged. The tool modules (``reads``, ``staging``) register against ``mcp`` and
reach ``_call`` through this module (``transport._call``) so a test patch on the module
intercepts every call site.
"""

from __future__ import annotations

import contextvars
import json
import os

import httpx
from mcp.server.fastmcp import FastMCP

__all__ = [
    "NOT_CONFIGURED",
    "SALESHANDY_BASE_URL",
    "_API_KEY_ENV",
    "_BOUND_KEY",
    "_HTTP_TIMEOUT_S",
    "_STEP_TYPE_CODES",
    "_call",
    "_compact",
    "_headers",
    "_step_type_code",
    "bind_key",
    "mcp",
    "unbind_key",
]

# --- Saleshandy wiring -------------------------------------------------------- #
# Base URL confirmed against the official docs (developer.saleshandy.com):
#   "All API requests should be made to: https://open-api.saleshandy.com/v1"
# Host ``open-api.saleshandy.com``, version prefix ``/v1``. Overridable for tests.
# Auth is the ``x-api-key`` header (docs: "Every API request must include your API
# key in the `x-api-key` header"). No secret in this module — the key is read at
# call time from the process env and never logged or returned.
SALESHANDY_BASE_URL = os.getenv("SALESHANDY_BASE_URL", "https://open-api.saleshandy.com/v1").rstrip(
    "/"
)
_API_KEY_ENV = "SALESHANDY_API_KEY"
_HTTP_TIMEOUT_S = 30.0

# "No Saleshandy connector is configured" is a DIFFERENT condition from "the Saleshandy
# API failed", and callers need to tell them apart: the first is an integration the
# operator has not wired (or, as happened here, one whose key never reached the
# container), the second is a real fault worth alerting a human about. Both still fail
# closed to a ``[saleshandy-error] …`` string — no caller can mistake either for data —
# but this exact sentinel lets a scheduled job stay quiet for the former while still
# exiting nonzero for the latter. Compare against it by identity, never by sniffing the
# prose, so re-wording this message can't silently change a caller's behaviour.
NOT_CONFIGURED = f"[saleshandy-error] {_API_KEY_ENV} is not set — wrapper cannot reach Saleshandy."

mcp = FastMCP("saleshandy")


#: A key bound for the current call chain by a PYTHON caller that reads on a workspace's behalf (the backend
#: opt-out poll). ``(key_or_None,)``: a bound ``None`` means "this workspace has no key", which is NOT
#: configured -- it must never fall through to the process env, which holds the operator's own key. Unbound
#: (the default) is the MCP server's behaviour, unchanged: the process env.
_BOUND_KEY: contextvars.ContextVar[tuple[str | None] | None] = contextvars.ContextVar(
    "saleshandy_bound_key", default=None
)


def bind_key(key: str | None) -> contextvars.Token:
    """Bind ``key`` (or its absence) for the calls that follow in this context; undo with ``unbind_key``."""
    return _BOUND_KEY.set((key or None,))


def unbind_key(token: contextvars.Token) -> None:
    _BOUND_KEY.reset(token)


def _headers(key: str) -> dict[str, str]:
    return {"x-api-key": key, "Content-Type": "application/json", "Accept": "application/json"}


def _compact(body: dict) -> dict:
    """Drop keys whose value is ``None`` or an empty string/list/dict.

    Keeps ``0`` and ``False`` (valid filter/flag values). Used for optional request
    fields so the brain can omit them by passing the default without sending blanks.
    """
    return {k: v for k, v in body.items() if v is not None and v != "" and v != [] and v != {}}


# Saleshandy's step ``type`` is an INTEGER channel code, not the channel name (the
# hosted connector accepts names and translates them; the raw REST API does not).
# Confirmed against the Swagger spec + live API (Email=1, payload {subject, content}).
_STEP_TYPE_CODES: dict[str, int] = {
    "Email": 1,
    "LinkedInConnectionRequest": 2,
    "LinkedInMessage": 3,
    "LinkedInInMail": 4,
    "LinkedInViewProfile": 5,
    "LinkedInPostInteraction": 6,
    "Custom": 9,
    "CallIntroduction": 11,
    "CallDemo": 12,
    "CallFollowUp": 13,
    "CallReminder": 14,
    "CallOther": 15,
    "WhatsappMessage": 16,
    "WhatsappVoiceMessage": 17,
    "WhatsappVoiceCall": 18,
}


def _step_type_code(step_type: str) -> int | None:
    """Map a friendly channel name (or a numeric string) to Saleshandy's integer code.

    Returns ``None`` if the name is unknown. Accepts a raw integer string too ("1").
    """
    s = step_type.strip()
    if s in _STEP_TYPE_CODES:
        return _STEP_TYPE_CODES[s]
    if s.isdigit() and int(s) in _STEP_TYPE_CODES.values():
        return int(s)
    return None


async def _call(
    method: str,
    path: str,
    *,
    params: dict | None = None,
    json_body: dict | None = None,
    api_key: str | None = None,
) -> str:
    """Make one Saleshandy REST call and return its JSON body as a string.

    Never raises: a missing key, HTTP error, or non-JSON body maps to a
    ``[saleshandy-error] …`` string. The API key is never echoed — errors carry only
    the HTTP status code or the exception type, never response bodies or headers.

    ``api_key`` defaults to the process env (every ``@mcp.tool()`` wrapper in this file
    resolves it that way — the brain never supplies it). Passing it explicitly is for
    ``agent.email_dispatch``/``backend.email_dispatch`` only: the Python-only enrollment
    dispatcher calls the request-building functions below directly, with the workspace's
    (or the VPS's) already-resolved ``cfg.saleshandy_api_key`` — never through the MCP/brain
    surface at all, so the enrollment tools stay reachable in Python after being denied to
    the brain (``agent/permissions.py``).
    """
    bound = _BOUND_KEY.get()
    if api_key is not None:
        key = api_key
    elif bound is not None:
        key = bound[
            0
        ]  # a Python caller bound a workspace's own key: never fall back to the process env
    else:
        key = os.environ.get(_API_KEY_ENV)
    if not key:
        return NOT_CONFIGURED
    url = f"{SALESHANDY_BASE_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await client.request(
                method, url, params=params, json=json_body, headers=_headers(key)
            )
            resp.raise_for_status()
            body = resp.json()
    except httpx.HTTPStatusError as exc:
        return f"[saleshandy-error] HTTP {exc.response.status_code}"
    except httpx.HTTPError as exc:
        return f"[saleshandy-error] request failed: {type(exc).__name__}"
    except ValueError:
        return "[saleshandy-error] non-JSON response"
    return json.dumps(body, ensure_ascii=False)
