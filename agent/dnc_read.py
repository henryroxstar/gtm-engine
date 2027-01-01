"""One strict read of a sequencer's Do Not Contact list, for whichever sequencer a profile uses.

Used by the scheduled mirror (:mod:`agent.dnc_sync`), the refresh at the start of a hosted run and the
check before an approved enrolment. ``ok`` means every reply had the shape it should have, so an ``ok``
read with no entries is a list that really is empty. Anything else, including a reply with one entry
that cannot be read, is ``error``: a partial list looks exactly like a shorter one.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from agent.sequencer_tools import ReadTools
from gtm_core.errors import GtmError
from gtm_core.sequencer_vocab import is_error
from gtm_core.suppression.model import _norm_addr, _norm_domain

log = logging.getLogger(__name__)

#: Bounds a provider that never stops paging. A caller with a deadline sets its own time limit.
MAX_PAGES = 1000
PAGE_SIZE = 100


@dataclass(frozen=True)
class DncRead:
    status: str  # "ok" | "not_configured" | "error"
    emails: frozenset[str] = frozenset()
    domains: frozenset[str] = frozenset()


class _Unreadable(GtmError):
    """A reply that is not the list it should be."""

    def __init__(self, reason: str) -> None:
        super().__init__("dnc_list_unreadable", reason)


class _NotConfigured(GtmError):
    """No key reached this process."""

    default_code = "dnc_not_configured"


def split_values(values: Iterable[object]) -> tuple[frozenset[str], frozenset[str]]:
    """``(emails, domains)`` from a mixed list. A domain comes as ``example.org`` or ``@example.org``."""
    emails: set[str] = set()
    domains: set[str] = set()
    for raw in values:
        value = _norm_addr(raw)
        if "@" in value[1:]:
            emails.add(value)
        elif domain := _norm_domain(value):
            domains.add(domain)
    return frozenset(emails), frozenset(domains)


async def read_provider_dnc(tools: ReadTools) -> DncRead:
    """Read the whole list. Never raises: a read that failed for any reason is ``error``."""
    try:
        values = await (
            _all_values(tools.dnc_values, tools.not_configured)
            if tools.dnc_values
            else _paged_values(tools)
        )
    except _NotConfigured:
        return DncRead("not_configured")
    except Exception as exc:  # noqa: BLE001 — any failed read is an unreadable list, never an empty one
        log.error(
            "could not read the Do Not Contact list on %s: %s",
            tools.provider,
            exc if isinstance(exc, _Unreadable) else type(exc).__name__,
        )
        return DncRead("error")
    return DncRead("ok", *split_values(values))


async def _all_values(read: Callable[[], Awaitable[object]], not_configured: str) -> set[str]:
    """The adapters read their whole list in one call: a set, or a sentence saying why not."""
    values = await read()
    if values == not_configured:
        raise _NotConfigured
    if not isinstance(values, (set, frozenset)):
        raise _Unreadable("the read did not complete")
    return set(values)


async def _paged_values(tools: ReadTools) -> set[str]:
    values: set[str] = set()
    for list_id in await _list_ids(tools):
        values |= await _list_values(tools, list_id)
    return values


def _reply(tools: ReadTools, raw: str) -> object:
    """The parsed reply with its ``payload`` wrappers taken off."""
    if raw == tools.not_configured:
        raise _NotConfigured
    if is_error(raw):
        raise _Unreadable("the provider answered with an error")
    try:
        node = json.loads(raw)
    except ValueError:
        raise _Unreadable("a reply is not JSON") from None
    while isinstance(node, dict) and "dncListDetails" not in node and "payload" in node:
        node = node["payload"]
    return node


async def _list_ids(tools: ReadTools) -> list[str]:
    ids: dict[str, None] = {}
    for page in range(1, MAX_PAGES + 1):
        node = _reply(tools, await tools.list_dnc_lists(page=page, page_size=PAGE_SIZE))
        lists = node.get("items") if isinstance(node, dict) else node
        if not isinstance(lists, list):
            raise _Unreadable("the list of lists has an unexpected shape")
        found = [str(entry.get("id") or "") if isinstance(entry, dict) else "" for entry in lists]
        if "" in found:
            raise _Unreadable("a list has no id")
        # This reply carries no page count, so a page with nothing new is the end.
        if ids.keys() >= set(found):
            if len(found) >= PAGE_SIZE:
                raise _Unreadable("a full page of lists repeats, so there may be more")
            return list(ids)
        ids.update(dict.fromkeys(found))
    raise _Unreadable("there are too many lists to read completely")


def _item_value(item: object) -> str:
    """One entry as :func:`split_values` reads it, or :class:`_Unreadable`."""
    raw = item.get("value") if isinstance(item, dict) else None
    value = _norm_addr(raw) if isinstance(raw, str) else ""
    if isinstance(item, dict) and _norm_addr(item.get("type")) == "domain":
        value = f"@{_norm_domain(value)}"
    if not value.strip("@"):
        raise _Unreadable("an entry has no readable value")
    return value


async def _list_values(tools: ReadTools, list_id: str) -> set[str]:
    values: set[str] = set()
    most = 0
    for page in range(1, MAX_PAGES + 1):
        raw = await tools.get_dnc_items(dnc_list_id=list_id, page=page, page_size=PAGE_SIZE)
        reply = _reply(tools, raw)
        node = reply if isinstance(reply, dict) else {}
        items = node.get("dncListDetails")
        if not isinstance(items, list):
            raise _Unreadable("a page of entries has an unexpected shape")
        meta = node.get("meta")
        current, total = (
            (meta.get("currentPage"), meta.get("totalPages"))
            if isinstance(meta, dict)
            else (None, None)
        )
        # ``type`` and not ``isinstance``: a JSON ``true`` is not a page number.
        if type(current) is not int or type(total) is not int:
            raise _Unreadable("a page does not say how many pages the list has")
        if items and (current != page or total < 1):
            raise _Unreadable("the page numbers do not match the page that was asked for")
        # The most pages any reply has claimed, so a later page cannot make the list shorter.
        most = max(most, total)
        if not items and most > 1:
            raise _Unreadable("a page of a longer list is empty")
        values |= {_item_value(item) for item in items}
        if page >= most:
            return values
    raise _Unreadable("the list is too long to read completely")
