"""The read half of the Instantly adapter: mailboxes, campaigns, stats, the block list and reply threads.

Every method returns the Saleshandy-shaped JSON envelope (``{"message", "payload"}``) the engine's consumers
already parse, normalised here, or a ``[sequencer-error] ...`` string. Reads that must be COMPLETE (the block
list, flagged leads, a whole thread) go through :func:`fetch_all`, which returns an error rather than a
partial set. Every field that comes back is untrusted data (RULES.md §R5): this module copies values, it
never follows an instruction found in one.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, cast

from agent.mcp.sequencer.adapter import err
from agent.mcp.sequencer.adapters.instantly_common import (
    cursor_page,
    fetch_all,
    is_int,
    is_uuid,
    ok,
    page_args,
)
from agent.mcp.sequencer.adapters.instantly_shapes import (
    ACCOUNT_SORT,
    DNC_LIST_ID,
    DNC_MAX_PAGES,
    LEAD_MAX_PAGES,
    OUTCOMES,
    THREAD_ID,
    THREAD_MAX_PAGES,
    dnc_entry,
    in_window,
    lead_row,
    message_row,
    stats_payload,
    status_filter,
    thread_row,
    window,
)


class ReadsMixin:
    """Mixed into :class:`InstantlyAdapter`."""

    if TYPE_CHECKING:
        # Host surface: every concrete adapter mixes this into a SequencerAdapter subclass.
        async def request(
            self,
            method: str,
            path: str,
            *,
            params: dict[str, Any] | None = None,
            json_body: Any = None,
            gated: bool = False,
        ) -> tuple[Any, str | None]: ...

    async def list_email_accounts(
        self,
        search: str = "",
        status: int | None = None,
        page: int = 1,
        page_size: int = 25,
        sort_by_key: str = "",
        sort: str = "",
    ) -> str:
        args = page_args(page, page_size)
        if isinstance(args, str):
            return err(args)
        page, limit = args
        if status is not None and not is_int(status):
            return err("status must be a whole number")
        params: dict[str, Any] = {
            "limit": limit,
            "skip": (page - 1) * limit,
            "sort_by": ACCOUNT_SORT.get(sort_by_key, "timestamp_created"),
            "sort_order": "asc" if str(sort).upper() == "ASC" else "desc",
        }
        if search:
            params["search"] = search
        if status is not None:
            params["status"] = status
        data, failure = await self.request("GET", "/accounts", params=params)
        if failure is not None:
            return failure
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or not all(isinstance(a, dict) for a in items):
            return err("unexpected response shape (no list of mailboxes)")
        emails = [
            {
                "id": a.get("email"),
                "fromEmail": a.get("email"),
                "status": a.get("status"),
                "healthScore": a.get("stat_warmup_score"),
                "warmupStatus": a.get("warmup_status"),
                "dailyLimit": a.get("daily_limit"),
            }
            for a in items
        ]
        meta = {"currentPage": page, "itemsPerPage": limit, "itemCount": len(emails)}
        meta["hasMore"] = len(emails) >= limit
        return ok({"emails": emails, "meta": meta})

    async def list_sequences(
        self,
        sequence_name: str = "",
        page: int = 1,
        page_size: int = 100,
        sort: str = "",
        sort_by: str = "",
    ) -> str:
        args = page_args(page, page_size, default_size=100)
        if isinstance(args, str):
            return err(args)
        page, limit = args
        params = {"search": sequence_name} if sequence_name else {}
        items, failure = await cursor_page(self, "/campaigns", params, limit, page)
        if failure is not None:
            return failure
        rows = []
        for camp in items or []:
            if not isinstance(camp, dict) or not is_uuid(camp.get("id")):
                return err("unexpected response shape: a campaign has no readable id")
            seqs = camp.get("sequences")
            steps = (
                seqs[0].get("steps")
                if isinstance(seqs, list) and seqs and isinstance(seqs[0], dict)
                else []
            )
            status = camp.get("status")
            rows.append(
                {
                    "id": camp["id"],
                    "title": camp.get("name"),
                    # Active unless the status is exactly Draft, Paused or Completed: an unknown or odd
                    # status reads as active, the cautious direction for anything that checks "is it paused".
                    "active": not (is_int(status) and status in (0, 2, 3)),
                    "status": status,
                    "steps": [
                        {"id": str(n + 1), "name": f"Step {n + 1}"} for n in range(len(steps or []))
                    ],
                }
            )
        return ok(rows)

    async def get_sequence_stats(self, sequence_id: str) -> str:
        if not is_uuid(sequence_id):
            return err("sequence_id is not a valid Instantly campaign id")
        data, failure = await self.request(
            "GET", "/campaigns/analytics", params={"id": sequence_id}
        )
        if failure is not None:
            return failure
        rows = data if isinstance(data, list) else [data]
        row = next(
            (r for r in rows if isinstance(r, dict) and r.get("campaign_id") == sequence_id), None
        )
        if row is None:
            return err("the analytics reply has no row for this campaign")
        stats = stats_payload(row, sequence_id)
        return err(stats) if isinstance(stats, str) else ok(stats)

    async def get_consolidated_stats(
        self,
        start_date: str = "",
        end_date: str = "",
        sequence_ids: list[str] | None = None,
    ) -> str:
        span = window(start_date, end_date)
        if isinstance(span, str):
            return err(span)
        if sequence_ids is not None and not (
            isinstance(sequence_ids, list) and all(is_uuid(i) for i in sequence_ids)
        ):
            return err("sequence_ids must be a list of Instantly campaign ids")
        rows: list[dict] = []
        no_email = 0
        for campaign in sequence_ids or [None]:
            for filter_name, flag in (
                ("FILTER_VAL_UNSUBSCRIBED", "Unsubscribed"),
                ("FILTER_VAL_BOUNCED", "Bounced"),
            ):
                body: dict[str, Any] = {"filter": filter_name}
                body.update({"campaign": campaign} if campaign else {"in_campaign": True})
                leads, failure = await fetch_all(
                    self, "POST", "/leads/list", body=body, max_pages=LEAD_MAX_PAGES
                )
                if failure is not None:
                    return failure
                for lead in leads or []:
                    if (
                        not isinstance(lead, dict)
                        or not isinstance(lead.get("email"), str)
                        or not lead["email"].strip()
                    ):
                        no_email += 1
                    elif in_window(lead, span):
                        rows.append(lead_row(lead, flag))
        return ok(
            {
                "data": rows,
                "hasMore": False,
                "nextPageNumber": None,
                "scope": "unsubscribed-and-bounced-leads",
                "dateFilterApplied": bool(span[0] or span[1]),
                "skippedNoEmail": no_email,
            }
        )

    # -- the block list ----------------------------------------------------------------------------------
    async def list_dnc_lists(
        self,
        search: str = "",
        page: int = 1,
        page_size: int = 100,
        sort: str = "DESC",
        sort_by: str = "updatedAt",
    ) -> str:
        probe, failure = await self.request("GET", "/block-lists-entries", params={"limit": 1})
        if failure is not None:
            return failure
        if not isinstance(probe, dict) or not isinstance(probe.get("items"), list):
            return err("unexpected response shape (no list of block-list entries)")
        if is_int(page) and page > 1:
            return ok([])
        lists = [
            {
                "id": DNC_LIST_ID,
                "name": "Instantly block list",
                "numberOfItems": None,
                "total": None,
            }
        ]
        return ok(lists)

    async def get_dnc_items(
        self,
        dnc_list_id: str,
        item_type: str = "all",
        search: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> str:
        args = page_args(page, page_size, default_size=100)
        if isinstance(args, str):
            return err(args)
        if dnc_list_id != DNC_LIST_ID or item_type not in ("all", "email", "domain"):
            return err(f"dnc_list_id is {DNC_LIST_ID!r} and item_type is all, email or domain")
        page, limit = args
        entries, failure = await fetch_all(
            self,
            "GET",
            "/block-lists-entries",
            params={"search": search} if search else None,
            max_pages=DNC_MAX_PAGES,
        )
        if failure is not None:
            return failure
        parsed = [dnc_entry(e) for e in entries or []]
        if None in parsed:
            return err("a block-list entry has no readable value; the read is not complete")
        entries_ok = cast("list[tuple[str, str, dict]]", parsed)  # None-free, checked just above
        rows = [
            {
                "id": raw.get("id"),
                "value": key.lstrip("@") if kind == "domain" else key,
                "type": kind,
                "createdAt": raw.get("timestamp_created"),
                "addedBy": None,
            }
            for kind, key, raw in entries_ok
            if item_type in ("all", kind)
        ]
        shown = rows[(page - 1) * limit : page * limit]
        meta = {
            "totalItems": len(rows),
            "currentPage": page,
            "itemsPerPage": limit,
            "totalPages": max(1, math.ceil(len(rows) / limit)),
            "itemCount": len(shown),
        }
        return ok({"dncListDetails": shown, "meta": meta})

    # -- inbox ---------------------------------------------------------------------------------------------
    async def get_unibox_categories(self) -> str:
        items = [
            {"id": str(code), "key": key, "name": name, "isDefault": True, "sentiment": sentiment}
            for code, key, name, sentiment in OUTCOMES
        ]
        return ok({"items": items})

    async def get_outcomes(self) -> str:
        items = [
            {"id": str(code), "name": name, "isDefault": True, "sentiment": sentiment}
            for code, _key, name, sentiment in OUTCOMES
        ]
        return ok({"items": items})

    async def get_inbox_threads(
        self,
        search: str = "",
        unread_only: bool = False,
        page: int = 1,
        page_size: int = 25,
        category_ids: list[str] | None = None,
    ) -> str:
        args = page_args(page, page_size)
        status = status_filter(category_ids)
        if isinstance(args, str) or isinstance(status, str):
            return err(args if isinstance(args, str) else str(status))
        page, limit = args
        params: dict[str, Any] = {
            "email_type": "received",
            "latest_of_thread": True,
            "sort_order": "desc",
        }
        if search:
            params["search"] = search
        if unread_only is True:
            params["is_unread"] = True
        if status is not None:
            params["i_status"] = status
        items, failure = await cursor_page(self, "/emails", params, limit, page)
        if failure is not None:
            return failure
        if not all(isinstance(e, dict) for e in items or []):
            return err("unexpected response shape: an inbox item is not an object")
        # One row per email, none dropped or merged: a full page is how the sweep knows to read the next.
        rows = [thread_row(e) for e in items or []]
        return ok(
            {
                "items": rows,
                "meta": {"currentPage": page, "itemsPerPage": limit, "itemCount": len(rows)},
            }
        )

    async def get_thread(self, thread_id: str) -> str:
        if not isinstance(thread_id, str) or not THREAD_ID.fullmatch(thread_id):
            return err("thread_id is not a valid Instantly thread id")
        params = {"search": f"thread:{thread_id}", "sort_order": "asc"}
        emails, failure = await fetch_all(
            self, "GET", "/emails", params=params, max_pages=THREAD_MAX_PAGES
        )
        if failure is not None:
            return failure
        mine = [e for e in emails or [] if isinstance(e, dict) and e.get("thread_id") == thread_id]
        if not mine or len(mine) != len(emails or []):
            return err("no readable messages were found for this thread")
        emails = mine
        return ok(
            {
                "threadId": thread_id,
                "subject": emails[0].get("subject") or "",
                "messages": [message_row(e) for e in emails],
            }
        )
