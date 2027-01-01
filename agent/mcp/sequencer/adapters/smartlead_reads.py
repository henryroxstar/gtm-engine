"""Smartlead's read tools and the Python-side reads the dispatchers use, as a mixin for ``SmartleadAdapter``.

Every method returns the Saleshandy-shaped JSON envelope (``{message, payload}``) or a
``[sequencer-error] ...`` string through :func:`tool`; none raises. A paged read proves it is complete or
refuses: Smartlead pages by ``offset`` and does not state a total, so a page is the last one only when the
NEXT request comes back empty (a short page proves nothing if the vendor silently caps ``limit``).
"""

from __future__ import annotations

import re
from typing import Any

from agent.mcp.sequencer.adapter import CampaignState
from agent.mcp.sequencer.adapters.smartlead_common import (
    Plumbing,
    count,
    list_of,
    num_id,
    ok,
    refuse,
    tool,
)
from agent.mcp.sequencer.adapters.smartlead_normalise import (
    account_row,
    campaign_row,
    category_row,
    first_str,
    inbox_item,
    stat_rows,
    stats_payload,
    thread_payload,
    unsubscribed_keys,
)
from agent.mcp.sequencer.adapters.smartlead_shapes import (
    campaign_obj,
    campaign_status,
    copy_of,
    parse_steps,
)

BLOCK_LIST_ID = "global"
INBOX_LIMIT = 20  # Smartlead's maximum page for the master inbox
MAX_PAGES = 100
MAX_CAMPAIGNS_PER_READ = 100
_STAT_PAGE = 1000
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?)?")


def _page(page: Any, size: Any, biggest: int) -> tuple[int, int]:
    ints = all(isinstance(v, int) and not isinstance(v, bool) for v in (page, size))
    if not ints or page < 1 or not 1 <= size <= biggest:
        refuse(f"page must be 1 or more and page_size from 1 to {biggest}")
    return page, size


def _dates(start: Any, end: Any) -> dict[str, str]:
    out = {}
    for name, value in (("sent_time_start_date", start), ("sent_time_end_date", end)):
        if value in ("", None):
            continue
        if not isinstance(value, str) or not _DATE_RE.fullmatch(value.strip()):
            refuse("dates must be ISO format, such as 2026-10-01 or 2026-10-01T00:00:00Z")
        out[name] = value.strip()
    return out


class ReadsMixin(Plumbing):
    # -- mailboxes and campaigns -------------------------------------------------------------------------
    @tool
    async def list_email_accounts(
        self,
        search: str = "",
        status: int | None = None,
        page: int = 1,
        page_size: int = 25,
        sort_by_key: str = "",
        sort: str = "",
    ) -> str:
        if status is not None:
            refuse("a status filter is not supported on Smartlead")
        page, size = _page(page, page_size, 100)
        params: dict[str, Any] = {"offset": (page - 1) * size, "limit": size}
        if search.strip():
            params["username"] = search.strip()[:254]
        rows = [
            account_row(a)
            for a in list_of(await self._req("GET", "/email-accounts", params=params), "data")
        ]
        meta = {"currentPage": page, "itemsPerPage": size, "itemCount": len(rows)}
        return ok({"emails": rows, "meta": meta})

    @tool
    async def list_sequences(
        self,
        sequence_name: str = "",
        page: int = 1,
        page_size: int = 100,
        sort: str = "",
        sort_by: str = "",
    ) -> str:
        page, size = _page(page, page_size, 1000)
        items = list_of(await self._req("GET", "/campaigns"), "campaigns", "data")
        rows = [campaign_row(c) for c in items]
        needle = sequence_name.strip().casefold()
        rows = [r for r in rows if needle in r["title"].casefold()] if needle else rows
        return ok(rows[(page - 1) * size : page * size])

    async def _campaign_titles(self, sequence_ids: list[str] | None) -> dict[str, str]:
        listed = list_of(await self._req("GET", "/campaigns"), "campaigns", "data")
        titles = {r["id"]: r["title"] for r in map(campaign_row, listed)}
        if sequence_ids:
            return {
                num_id(i, "sequence id"): titles.get(num_id(i, "sequence id"), "")
                for i in sequence_ids
            }
        if len(titles) > MAX_CAMPAIGNS_PER_READ:
            refuse(
                f"more than {MAX_CAMPAIGNS_PER_READ} campaigns - pass sequence_ids to narrow the read"
            )
        return titles

    @tool
    async def get_sequence_stats(self, sequence_id: str) -> str:
        cid = num_id(sequence_id, "sequence_id")
        return ok(stats_payload(cid, await self._req("GET", f"/campaigns/{cid}/analytics")))

    async def _stat_pages(self, cid: str, extra: dict[str, str]) -> list:
        """Every per-email statistics row for a campaign, or a refusal. Ends on an empty page, or on the
        vendor's own ``total_stats`` once the rows collected reach it."""
        items: list = []
        for _ in range(MAX_PAGES):
            params = {**extra, "offset": len(items), "limit": _STAT_PAGE}
            data = await self._req("GET", f"/campaigns/{cid}/statistics", params=params)
            batch = list_of(data, "data", "stats")
            if not batch:
                return items
            items += batch
            total = count(data.get("total_stats")) if isinstance(data, dict) else None
            if total is not None and len(items) >= total:
                return items
        refuse("statistics for one campaign exceed the page cap - narrow the dates")

    @tool
    async def get_consolidated_stats(
        self, start_date: str = "", end_date: str = "", sequence_ids: list[str] | None = None
    ) -> str:
        window = _dates(start_date, end_date)
        rows: list = []
        for cid, title in (await self._campaign_titles(sequence_ids)).items():
            items = await self._stat_pages(cid, window)
            marked = unsubscribed_keys(
                await self._stat_pages(cid, {**window, "email_status": "unsubscribed"})
            )
            rows += stat_rows(items, cid, title, marked)
        return ok({"data": rows, "hasMore": False, "nextPageNumber": None})

    @tool
    async def get_sequence_settings(self, sequence_id: str, code: int | None = None) -> str:
        if code is not None:
            refuse("numeric setting codes are Saleshandy's; read the whole campaign instead")
        cid = num_id(sequence_id, "sequence_id")
        return ok(campaign_obj(await self._req("GET", f"/campaigns/{cid}")))

    # -- the global block list (read side) --------------------------------------------------------------
    async def _block_entries(self, search: str = "") -> list[dict]:
        """Every block-list entry, or a refusal. Pages on the entries RECEIVED (never on the limit asked for),
        ends on an empty page, and refuses if a page adds nothing new (the vendor ignoring ``offset``)."""
        seen: set[str] = set()
        entries: list[dict] = []
        received = 0
        for _ in range(MAX_PAGES):
            params: dict[str, Any] = {"offset": received, "limit": 1000}
            if search:
                params["filter_email_or_domain"] = search
            page = list_of(
                await self._req_block("GET", "/leads/get-domain-block-list", params=params), "data"
            )
            if not page:
                return entries
            received += len(page)
            fresh = 0
            for item in page:
                value = first_str(item.get("email_or_domain") if isinstance(item, dict) else None)
                if not value:
                    refuse("a block-list entry has no email_or_domain")
                key = f"{item.get('id')}|{value.casefold()}"
                if key not in seen:
                    seen.add(key)
                    entries.append({"id": item.get("id"), "value": value.casefold()})
                    fresh += 1
            if not fresh:
                refuse("the block list did not advance between pages, so it cannot be read in full")
        refuse("the block list is too large to read in full")

    @tool
    async def dnc_values(self) -> set[str]:
        """Every block-list value, casefolded and trimmed. An incomplete read is an error string, never a
        partial set. Domain rows come back as stored (``example.org``)."""
        return {e["value"] for e in await self._block_entries()}

    @tool
    async def list_dnc_lists(
        self,
        search: str = "",
        page: int = 1,
        page_size: int = 100,
        sort: str = "DESC",
        sort_by: str = "updatedAt",
    ) -> str:
        """Smartlead has ONE global block list, so this returns that single list."""
        return ok([{"id": BLOCK_LIST_ID, "name": "Smartlead global block list"}])

    @tool
    async def get_dnc_items(
        self,
        dnc_list_id: str,
        item_type: str = "all",
        search: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> str:
        if dnc_list_id != BLOCK_LIST_ID:
            refuse(f"the only block list is {BLOCK_LIST_ID!r}")
        if item_type not in {"all", "email", "domain"}:
            refuse("item_type must be all, email or domain")
        page, size = _page(page, page_size, 1000)
        rows = [
            {"id": e["id"], "value": e["value"], "type": "email" if "@" in e["value"] else "domain"}
            for e in await self._block_entries(search.strip()[:254])
        ]
        rows = [r for r in rows if item_type in {"all", r["type"]}]
        pages = max(1, -(-len(rows) // size))
        meta = {
            "totalItems": len(rows),
            "currentPage": page,
            "itemsPerPage": size,
            "totalPages": pages,
        }
        window = rows[(page - 1) * size : page * size]
        return ok({"dncListDetails": window, "meta": {**meta, "itemCount": len(window)}})

    # -- replies ------------------------------------------------------------------------------------------
    async def _definitions(self) -> list[dict]:
        listed = list_of(await self._req("GET", "/leads/fetch-categories"), "data", "categories")
        return [category_row(c) for c in listed]

    @tool
    async def get_unibox_categories(self) -> str:
        return ok({"items": await self._definitions()})

    @tool
    async def get_outcomes(self) -> str:
        return ok({"items": await self._definitions()})

    async def _inbox_window(
        self, start: int, wanted: int, filters: dict
    ) -> tuple[list, int | None]:
        """``wanted`` replies from ``start``, fetched in the vendor's pages of at most 20. Advances by what
        arrived and ends on an empty page, so a caller asking for 100 is never handed 20 that look final."""
        got: list = []
        total: int | None = None
        while len(got) < wanted:
            body = {
                "offset": start + len(got),
                "limit": min(INBOX_LIMIT, wanted - len(got)),
                "filters": filters,
                "sortBy": "REPLY_TIME_DESC",
            }
            data = await self._req(
                "POST",
                "/master-inbox/inbox-replies",
                params={"fetch_message_history": "false"},
                json_body=body,
            )
            batch = list_of(data, "messages", "data", "items", "replies")
            total = count(data.get("total_count")) if isinstance(data, dict) else total
            if not batch:
                break
            got += batch
        return got[:wanted], total

    @tool
    async def get_inbox_threads(
        self,
        search: str = "",
        unread_only: bool = False,
        page: int = 1,
        page_size: int = 25,
        category_ids: list[str] | None = None,
    ) -> str:
        if unread_only:
            refuse("an unread-only inbox read is not supported on Smartlead")
        page, size = _page(page, page_size, 100)
        filters: dict[str, Any] = {}
        if search.strip():
            filters["search"] = search.strip()[:30]
        if category_ids:
            filters["leadCategories"] = {
                "categoryIdsIn": [int(num_id(i, "category id")) for i in category_ids[:10]]
            }
        raw, total = await self._inbox_window((page - 1) * size, size, filters)
        items = [inbox_item(m) for m in raw]
        if len({i["id"] for i in items}) != len(items):
            refuse("the inbox repeated a thread between pages, so it cannot be read in full")
        meta: dict[str, Any] = {"currentPage": page, "itemsPerPage": size, "itemCount": len(items)}
        if total is not None:
            meta |= {"totalItems": total, "totalPages": max(1, -(-total // size))}
        return ok({"items": items, "meta": meta})

    @tool
    async def get_thread(self, thread_id: str) -> str:
        tid = num_id(thread_id, "thread_id")
        return ok(thread_payload(tid, await self._req("GET", f"/master-inbox/{tid}")))

    # -- Python-side reads for the dispatchers -----------------------------------------------------------
    @tool
    async def campaign_state(self, campaign_id: str) -> CampaignState:
        cid = num_id(campaign_id, "campaign id")
        return CampaignState(status=campaign_status(await self._req("GET", f"/campaigns/{cid}")))

    @tool
    async def campaign_copy(self, campaign_id: str) -> list[dict]:
        cid = num_id(campaign_id, "campaign id")
        return copy_of(parse_steps(await self._req("GET", f"/campaigns/{cid}/sequences")))

    @tool
    async def read_settings(self, campaign_id: str) -> dict:
        """PRD 3.B settings. ``None`` is "not readable", never a pass: only ``REPLY_TO_AN_EMAIL`` reads as
        stop-on-reply, and the unsubscribe header and postal addresses are not exposed by the API."""
        cid = num_id(campaign_id, "campaign id")
        obj = campaign_obj(await self._req("GET", f"/campaigns/{cid}"))
        stop = obj.get("stop_lead_settings")
        text = obj.get("unsubscribe_text")
        mailboxes = list_of(await self._req("GET", f"/campaigns/{cid}/email-accounts"), "data")
        return {
            "stop_on_reply": True
            if stop == "REPLY_TO_AN_EMAIL"
            else False
            if stop == "NEVER"
            else None,
            "unsubscribe_header": None,
            "unsubscribe_present": bool(text.strip()) if isinstance(text, str) else None,
            "mailbox_postal_address": {
                num_id(m.get("id") if isinstance(m, dict) else None, "a mailbox id"): None
                for m in mailboxes
            },
        }
