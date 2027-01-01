"""lemlist: the route tables, pinned values and small helpers shared by the adapter modules.

Everything here is data or a pure function. The allow/deny lists are the safety case, so they are stated
once, here, and the adapter and its tests both read them.

Docs read 2026-10-30 against the vendor's OpenAPI document (157 paths) and developer.lemlist.com. The campaign
read, its settings route and campaign create were re-read 2026-12-24: ``autoReview``, ``sequenceId`` and the
stop-on-reply rule are documented only on ``GET /campaigns/{id}/settings`` (Email Pro plan; 402 without it).
The user-signature read was added from the same docs on that date.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from agent.mcp.sequencer.adapter import Route, err, route

BASE_URL = "https://api.lemlist.com/api"

#: lemlist allows 20 requests per 2 seconds per key. 600 a minute is the same rate; a gated enrol is one
#: request per lead and is paced by the limiter like any other request.
REQUESTS_PER_MINUTE = 600

#: Exact lowercase strings. A campaign is only enrollable while it is one of these AND ``autoReview`` is the
#: boolean ``False`` (checked in ``LemlistAdapter.is_non_sending``).
NON_SENDING_STATES = frozenset({"draft", "paused"})

#: The query flags every enrol request carries. lemlist reads these from the QUERY string, not the body (a
#: body key would be stored on the lead as a custom variable). ``deduplicate`` makes a lead that already sits
#: in another campaign come back as 409 instead of being added twice; the four enrichment flags are the ones
#: that spend credits or contact third parties, so they are pinned off.
PINNED_ENROLL_FLAGS: dict[str, Any] = {
    "deduplicate": True,
    "findEmail": False,
    "verifyEmail": False,
    "findPhone": False,
    "linkedinEnrichment": False,
}

#: The one placeholder lemlist resolves to a recipient's unsubscribe link. lemlist does NOT add an unsubscribe
#: link by itself (RES §3.3, R14), so the adapter puts this in every email body it stages and
#: ``campaign_copy`` hands it back so the preflight can read it. UNVERIFIED token spelling: the live
#: contract test must confirm a sent message renders a working link (open question in the build report).
UNSUBSCRIBE_PLACEHOLDER = "{{unsubscribeUrl}}"
UNSUBSCRIBE_FOOTER = f'<p><a href="{UNSUBSCRIBE_PLACEHOLDER}">Unsubscribe</a></p>'

#: lemlist sends the mailbox owner's HTML signature only where an email sent as HTML carries this exact tag. An
#: email sent as plain text needs ``{{plainTextSignature}}`` instead, and no documented campaign setting says
#: which mode a campaign uses: UNVERIFIED until the live contract test sees the address in a sent message.
SIGNATURE_TAG = "{{signature}}"
SIGNATURE_BLOCK = f"<div>{SIGNATURE_TAG}</div>"

#: lemlist has one global unsubscribe list. The single "list" the DNC tools expose carries this id.
DNC_LIST_ID = "global"

#: Safe to edit on a campaign through ``update_sequence_settings``. Everything else (autoReview, AI
#: interest scoring, sender pool, status) is refused: the first would launch enrolled leads, the second
#: writes an irreversible interest mark (R13).
SETTABLE_CAMPAIGN_FLAGS = frozenset(
    {
        "stopOnEmailReplied",
        "stopOnMeetingBooked",
        "stopOnLinkClicked",
        "disableTrackOpen",
        "disableTrackClick",
        "disableTrackReply",
    }
)

# ── routes ───────────────────────────────────────────────────────────────────────────────────────────────
# ``{id}`` / ``{id2}`` match ONE opaque segment ([A-Za-z0-9_-]+): no email, no dot, no slash. That is why
# enrol is ``POST /campaigns/{id}/leads`` with the email in the BODY, and why the unsubscribe add is the bulk
# route (a single-value route puts the address in the path). lemlist documents a trailing slash on the
# enrol route; the matcher refuses one, so the adapter sends the slash-less form (open question: the live
# test must confirm lemlist treats them the same).

ALLOWED_ROUTES: tuple[Route, ...] = (
    # reads
    route("GET", "/campaigns"),
    route("GET", "/campaigns/{id}"),
    route("GET", "/campaigns/{id}/settings"),
    route("GET", "/campaigns/{id}/sequences"),
    route("GET", "/senders"),
    # The postal address lives in the signature; changing one is denied below.
    route("GET", "/users/{id}/signature"),
    route("GET", "/v2/campaigns/{id}/stats"),
    route("GET", "/v2/unsubscribes/variables"),
    route("GET", "/activities"),
    route("GET", "/inbox/{id}"),
    route("GET", "/sequences/{id}/steps/{id2}/ab-test"),
    # staging (a campaign created here is draft/paused and cannot send; leads wait in review)
    route("POST", "/campaigns"),
    route("PATCH", "/campaigns/{id}"),
    route("POST", "/campaigns/{id}/pause"),
    route("POST", "/sequences/{id}/steps"),
    route("POST", "/sequences/{id}/steps/{id2}/ab-test"),
    route("PATCH", "/sequences/{id}/steps/{id2}/ab-test"),
    route("POST", "/schedules"),
    route("POST", "/campaigns/{id}/schedules/{id2}"),
    route("POST", "/campaigns/{id}/senders"),
    # gated writes (enrol is one request per lead; the unsubscribe add is one bulk request)
    route("POST", "/campaigns/{id}/leads"),
    route("POST", "/v2/unsubscribes/variables"),
    # webhook registration: account-level (never `campaignId`), one hook per event type, Python-only.
    # `GET /hooks` lists every hook, disabled ones included (they still count toward the 200 cap).
    route("GET", "/hooks"),
    route("POST", "/hooks"),  # the ONE gated create; DELETE /hooks/{id} stays denied below
)

DENIED_ROUTES: tuple[Route, ...] = (
    # launch / resume / review: anything that makes a campaign or a lead send
    route("POST", "/campaigns/{id}/start"),
    route("PATCH", "/campaigns/{id}/settings"),  # can switch autoReview on, which launches leads
    route("POST", "/leads/review/{id}"),
    route("POST", "/leads/start/{id}"),
    route("POST", "/leads/pause/{id}"),
    route("POST", "/lemwarm/{id}/start"),
    route("POST", "/campaigns/{id}/duplicate"),
    route("POST", "/campaigns/{id}/abm-leads"),
    route("POST", "/campaigns/{id}/leads/import"),
    route("POST", "/campaigns/{id}/triggers/watch-lists"),
    route("POST", "/campaigns/{id}/steps/{id2}/skip"),
    # re-subscribe: nothing here may un-suppress someone who asked to be left alone
    route("DELETE", "/v2/unsubscribes/variables/{id}"),
    route("DELETE", "/v2/unsubscribes/contacts/{id}"),
    route("DELETE", "/unsubscribes/{id}"),
    # legacy unsubscribe routes, sunset 2026-11-01: never built on
    route("GET", "/unsubscribes"),
    route("GET", "/unsubscribes/{id}"),
    route("POST", "/unsubscribes/{id}"),
    route("GET", "/unsubs/export"),
    # deletes
    route("DELETE", "/campaigns/{id}"),
    route("DELETE", "/campaigns/{id}/leads"),
    route("DELETE", "/campaigns/{id}/leads/{id2}"),
    route("DELETE", "/sequences/{id}/steps/{id2}"),
    route("DELETE", "/contacts/{id}"),
    route("DELETE", "/schedules/{id}"),
    route("DELETE", "/hooks/{id}"),
    # the irreversible AI interest mark (R13)
    route("POST", "/leads/interested/{id}"),
    route("POST", "/leads/notinterested/{id}"),
    route("POST", "/campaigns/{id}/leads/{id2}/interested"),
    route("POST", "/campaigns/{id}/leads/{id2}/notinterested"),
    # sending a message to a person, on every channel
    route("POST", "/inbox/email"),
    route("POST", "/inbox/linkedin"),
    route("POST", "/inbox/whatsapp"),
    route("POST", "/inbox/sms"),
    route("POST", "/inbox/{id}/drafts"),
    # mailbox / key surface
    route("POST", "/user/email-accounts"),
    route("DELETE", "/user/email-accounts/{id}"),
    route("PATCH", "/users/{id}/signature"),  # a signature is a person's to change, in lemlist
)

# ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────

_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_DOMAIN_RE = re.compile(r"@[^@\s]+\.[^@\s]+")
_DATE_RE = re.compile(r"[0-9A-Za-z:.+\-]{1,40}")


def valid_id(value: Any) -> str | None:
    """The id as a string when it is one opaque path segment, else ``None``."""
    return value if isinstance(value, str) and _ID_RE.fullmatch(value) else None


def valid_date(value: Any) -> str | None:
    return value if isinstance(value, str) and _DATE_RE.fullmatch(value) else None


def is_email(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 254 and _EMAIL_RE.fullmatch(value) is not None


def is_domain_entry(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 254 and _DOMAIN_RE.fullmatch(value) is not None


def envelope(payload: Any, message: str = "") -> str:
    """The Saleshandy-shaped success envelope every tool returns."""
    return json.dumps({"message": message, "payload": payload}, ensure_ascii=False)


async def campaign_settings(
    request: Callable[..., Awaitable[tuple]], campaign_id: str
) -> tuple[dict | None, str | None]:
    """``(settings, None)`` or ``(None, error)`` from ``GET /campaigns/{id}/settings``."""
    data, failure = await request("GET", f"/campaigns/{campaign_id}/settings")
    if failure is not None:
        if http_status(failure) == 402:
            failure = err(
                "HTTP 402 - lemlist only shows campaign settings on the Email Pro plan or above, and "
                "without them a campaign cannot be proven safe"
            )
        return None, failure
    if not isinstance(data, dict):
        return None, err("unexpected response shape from the campaign settings")
    return data, None


def with_footers(body: str) -> str:
    """``body``, then the signature tag, then the unsubscribe footer; each only if ``body`` lacks it."""
    if SIGNATURE_TAG not in body:
        body = f"{body}{SIGNATURE_BLOCK}"
    return body if UNSUBSCRIBE_PLACEHOLDER in body else f"{body}{UNSUBSCRIBE_FOOTER}"


def strip_footers(body: str) -> str:
    """``body`` without what :func:`with_footers` appended, so a dispatcher can compare live copy to the
    approved copy. Removes only those exact blocks, and only from the end."""
    return body.removesuffix(UNSUBSCRIBE_FOOTER).removesuffix(SIGNATURE_BLOCK)


def http_status(failure: str) -> int | None:
    """The status in a ``[sequencer-error] HTTP 409`` string, else ``None``."""
    match = re.search(r"\bHTTP (\d{3})\b", failure)
    return int(match.group(1)) if match else None
