"""Helpers shared by the Instantly adapter's staging, read and gated halves.

Nothing here builds an HTTP call: every request goes through ``adapter.request`` (route check, key check,
rate limiter, retry policy, redaction, no redirects). These functions only shape what is sent and parse what
comes back, and they never raise: a failure is a ``[sequencer-error] ...`` string.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Protocol, TypeGuard

from agent.mcp.sequencer.adapter import err

PAGE_LIMIT = 100  # the vendor's maximum page size for every list route used here
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]+")
_STEP_UNITS = ("minutes", "hours", "days")
_END = "\x00end"  # a cursor-cache marker: there is no page after the one before it
_MAX_CURSOR_KEYS = 256
#: PI-R2.4 (PRD-101): a cold deep page (or a vendor that never stops handing out cursors) must not
#: walk forever. Bound the per-call cursor walk; nothing partial is returned past the ceiling.
_MAX_CURSOR_WALK_PAGES = 200
_CURSORS: dict[tuple, dict[int, str | None]] = {}


#: Instantly sends a mailbox's signature only where the email carries this exact tag (help article 8278149, read
#: 2026-12-24). UNVERIFIED until the live contract test sees it rendered in a sent message.
SIGNATURE_TAG = "{{accountSignature}}"
SIGNATURE_BLOCK = f"<div>{SIGNATURE_TAG}</div>"


def with_signature(body: str) -> str:
    """``body`` with the signature tag appended unless it already carries it."""
    return body if SIGNATURE_TAG in body else f"{body}{SIGNATURE_BLOCK}"


def strip_signature(body: str) -> str:
    """``body`` without the block :func:`with_signature` appended: that exact block, only at the end."""
    return body.removesuffix(SIGNATURE_BLOCK)


def ok(payload: Any, message: str = "Success") -> str:
    """The Saleshandy-shaped envelope every consumer already parses."""
    return json.dumps({"message": message, "payload": payload}, ensure_ascii=False)


def is_uuid(value: Any) -> bool:
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def is_email(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= 254
        and value == value.strip()
        and _EMAIL.fullmatch(value) is not None
    )


def is_int(value: Any) -> TypeGuard[int]:
    """A real integer: ``True`` and ``1.0`` are not."""
    return type(value) is int


class CampaignHost(Protocol):
    """The request surface of :class:`SequencerAdapter` these helpers need.

    A Protocol so the read/staging mixins can pass ``self`` without subclassing the adapter.
    """

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        gated: bool = False,
    ) -> tuple[Any, str | None]: ...


def key_hash(key: str | None) -> str:
    """A short, one-way tag for keying in-process caches. Never returned to a caller."""
    return hashlib.sha256((key or "").encode()).hexdigest()[:12]


def page_args(page: Any, page_size: Any, default_size: int = 25) -> tuple[int, int] | str:
    """``(page, limit)`` or a plain reason the arguments are unusable."""
    if not is_int(page) or page < 1 or page > 200:
        return "page must be a whole number from 1 to 200"
    size = default_size if page_size in (None, "") else page_size
    if not is_int(size) or size < 1:
        return "page_size must be a whole number of 1 or more"
    return page, min(size, PAGE_LIMIT)


# ── campaigns ────────────────────────────────────────────────────────────────────────────────────────────


async def read_campaign(adapter: CampaignHost, campaign_id: Any) -> dict | str:
    """``GET /campaigns/{id}`` as a dict, or an error string. The id must be a UUID (the vendor's form)."""
    if not is_uuid(campaign_id):
        return err("campaign id is not a valid Instantly campaign id")
    data, failure = await adapter.request("GET", f"/campaigns/{campaign_id}")
    if failure is not None:
        return failure
    if not isinstance(data, dict):
        return err("unexpected response shape from the campaign read")
    return data


async def patch_campaign(adapter: CampaignHost, campaign_id: str, body: dict) -> dict | str:
    """``PATCH /campaigns/{id}``. The body never carries ``status`` (the vendor schema has no such field)."""
    data, failure = await adapter.request("PATCH", f"/campaigns/{campaign_id}", json_body=body)
    if failure is not None:
        return failure
    return (
        data
        if isinstance(data, dict)
        else err("unexpected response shape from the campaign update")
    )


def raw_steps(campaign: dict) -> list | str:
    """The first sequence's steps (the vendor sends only the first element), or a reason it cannot be read."""
    sequences = campaign.get("sequences")
    if sequences is None or sequences == []:
        return []
    first = sequences[0] if isinstance(sequences, list) else None
    steps = first.get("steps") if isinstance(first, dict) else None
    if not isinstance(steps, list):
        return err("unexpected response shape: the campaign's steps could not be read")
    return steps


def clean_steps(steps: list) -> list[dict] | str:
    """Re-build existing steps from the fields the PATCH schema accepts. Anything unexpected refuses: a
    rewrite must not drop or change something it did not understand."""
    out: list[dict] = []
    for step in steps:
        variants = step.get("variants") if isinstance(step, dict) else None
        delay = step.get("delay") if isinstance(step, dict) else None
        unit = step.get("delay_unit", "days") if isinstance(step, dict) else None
        if (
            not isinstance(step, dict)
            or step.get("type") != "email"
            or not isinstance(variants, list)
            or isinstance(delay, bool)
            or not isinstance(delay, int | float)
            or unit not in _STEP_UNITS
        ):
            return err(
                "refusing to rewrite: the campaign has a step this adapter does not understand"
            )
        clean_variants = []
        for variant in variants:
            subject = variant.get("subject") if isinstance(variant, dict) else None
            body = variant.get("body") if isinstance(variant, dict) else None
            if not isinstance(subject, str) or not isinstance(body, str):
                return err("refusing to rewrite: a variant has no readable subject and body")
            item: dict[str, str | bool] = {"subject": subject, "body": body}
            if variant.get("v_disabled") is True:
                item["v_disabled"] = True
            clean_variants.append(item)
        out.append(
            {"type": "email", "delay": delay, "delay_unit": unit, "variants": clean_variants}
        )
    return out


# ── complete reads and page-number reads over a cursor API ───────────────────────────────────────────────


async def fetch_all(
    adapter: CampaignHost,
    method: str,
    path: str,
    *,
    params: dict | None = None,
    body: dict | None = None,
    limit: int = PAGE_LIMIT,
    max_pages: int = 50,
) -> tuple[list | None, str | None]:
    """Every item of a cursor-paged list, or an error: never a partial set.

    Complete means the vendor stopped giving a cursor on a page shorter than ``limit``. A FULL page with no
    cursor cannot prove the end, so one more page is read from the last item's id; only an empty or short
    answer ends the read. A missing list, a repeated cursor or the page cap is an error.
    """
    items: list = []
    seen: set[str] = set()
    cursor: str | None = None
    for _ in range(max_pages):
        query = dict(params or {})
        payload = dict(body) if body is not None else None
        target = payload if payload is not None else query
        target["limit"] = limit
        if cursor:
            target["starting_after"] = cursor
        data, failure = await adapter.request(method, path, params=query or None, json_body=payload)
        if failure is not None:
            return None, failure
        page = data.get("items") if isinstance(data, dict) else None
        if not isinstance(page, list):
            return None, err(
                "unexpected response shape (no list of items); the read is not complete"
            )
        items.extend(page)
        nxt = data.get("next_starting_after")
        if not nxt:
            if len(page) < limit:
                return items, None
            last = page[-1].get("id") if isinstance(page[-1], dict) else None
            if not isinstance(last, str) or not last:
                return None, err("cannot prove the read is complete: a full page had no cursor")
            nxt = last
        if not isinstance(nxt, str) or nxt in seen:
            return None, err("cannot prove the read is complete: the page cursor did not advance")
        seen.add(nxt)
        cursor = nxt
    return None, err(f"more than {max_pages} pages; narrow the query. Nothing partial is returned")


async def cursor_page(
    adapter: CampaignHost, path: str, params: dict, limit: int, page: int
) -> tuple[list | None, str | None]:
    """Page ``page`` (1-based) of a cursor-only GET list.

    The vendor pages by cursor, the engine by number. The cursor that opens each page is remembered per key
    and query in this process, so a sweep that reads pages 1, 2, 3 ... costs one request per page. A page
    asked for cold is reached by walking from the nearest known page. ``[]`` means "no such page".
    """
    fingerprint = json.dumps(params, sort_keys=True, default=str)
    cache_key = (key_hash(getattr(adapter, "_key", None)), path, fingerprint, limit)
    if len(_CURSORS) >= _MAX_CURSOR_KEYS and cache_key not in _CURSORS:
        _CURSORS.clear()
    cursors = _CURSORS.setdefault(cache_key, {1: None})
    position = max(p for p in cursors if p <= page)
    walked = 0
    while True:
        if walked >= _MAX_CURSOR_WALK_PAGES:
            return None, err("pagination ceiling exceeded")
        walked += 1
        cursor = cursors[position]
        if cursor == _END:
            return [], None
        query = {**params, "limit": limit}
        if cursor:
            query["starting_after"] = cursor
        data, failure = await adapter.request("GET", path, params=query)
        if failure is not None:
            return None, failure
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return None, err("unexpected response shape (no list of items)")
        nxt = data.get("next_starting_after")
        if not nxt and len(items) >= limit and isinstance(items[-1], dict):
            nxt = items[-1].get("id")  # a full page: the next request proves whether more exists
        cursors[position + 1] = nxt if isinstance(nxt, str) and nxt else _END
        if position == page:
            return items, None
        position += 1
