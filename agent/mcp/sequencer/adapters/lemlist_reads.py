"""lemlist read tools, normalised to the Saleshandy-shaped envelopes the engine's consumers parse.

A mixin for :class:`~agent.mcp.sequencer.adapters.lemlist.LemlistAdapter`. Every method returns a JSON
string or a ``[sequencer-error] …`` string and never raises. Anything a consumer joins on is checked, and a
row that lacks it makes the whole read an error: a read that silently returns fewer rows reports a confident
answer about a smaller world.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from agent.mcp.sequencer.adapter import err
from agent.mcp.sequencer.adapters.lemlist_common import (
    DNC_LIST_ID,
    campaign_settings,
    envelope,
    valid_date,
    valid_id,
)

_MAX_PAGE = 100
#: Bounded loops: a vendor that never ends a list must end in an error, not a hang.
MAX_READ_PAGES = 200
_STATS_FROM = "2018-01-01T00:00:00.000Z"


def _paging(page: Any, page_size: Any) -> tuple[int, int] | str:
    """``(page, size)`` or an error. ``size`` is capped at the vendor's maximum of 100."""
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return err("page must be a whole number from 1")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        return err("page_size must be a whole number from 1")
    return page, min(page_size, _MAX_PAGE)


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class LemlistReads:
    """Methods assume ``self.request`` (the shared gated path) and ``self.PROVIDER``."""

    request: Any

    # -- campaigns ---------------------------------------------------------------------------------------
    async def list_sequences(
        self,
        sequence_name: str = "",
        page: int = 1,
        page_size: int = 100,
        sort: str = "",
        sort_by: str = "",
    ) -> str:
        """``{payload:[{id, title, active, status, steps}]}``. ``active`` is False only for a state that
        cannot be sending (draft, paused, ended, archived); anything else, including ``errors`` or a state
        we do not know, reads as possibly active."""
        paged = _paging(page, page_size)
        if isinstance(paged, str):
            return paged
        page, size = paged
        params: dict[str, Any] = {"version": "v2", "limit": size, "offset": (page - 1) * size}
        data, failure = await self.request("GET", "/campaigns", params=params)
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return err("unexpected response shape from the campaign list")
        needle = (sequence_name or "").strip().casefold()
        rows: list[dict] = []
        for item in data:
            cid = valid_id(item.get("_id")) if isinstance(item, dict) else None
            if cid is None:
                return err("a campaign in the list has no usable _id")
            status = item.get("status")
            raw_title = item.get("name")
            title = raw_title if isinstance(raw_title, str) else ""
            if needle and needle not in title.casefold():
                continue
            quiet = isinstance(status, str) and status in {"draft", "paused", "ended", "archived"}
            rows.append(
                {"id": cid, "title": title, "active": not quiet, "status": status, "steps": []}
            )
        return envelope(rows)

    async def get_sequence_settings(self, sequence_id: str, code: int | None = None) -> str:
        """The campaign's settings object as lemlist reports it. ``code`` is Saleshandy's integer
        setting code and has no meaning here."""
        if code is not None:
            return err("setting codes are Saleshandy-only; lemlist settings are read by name")
        cid = valid_id(sequence_id)
        if cid is None:
            return err("sequence_id is required (a lemlist campaign id)")
        data, failure = await campaign_settings(self.request, cid)
        return envelope(data) if data is not None else failure or err("no settings")

    async def get_sequence_stats(self, sequence_id: str) -> str:
        """``{payload:{sequenceId, sequenceName, prospects:[{…}], emails:{total, status:{…}}}}``.

        A counter lemlist does not return is omitted, never written as zero: the consumers refuse a missing
        count, which is the point."""
        cid = valid_id(sequence_id)
        if cid is None:
            return err("sequence_id is required (a lemlist campaign id)")
        camp, failure = await self.request("GET", f"/campaigns/{cid}")
        if failure is not None:
            return failure
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        stats, failure = await self.request(
            "GET", f"/v2/campaigns/{cid}/stats", params={"startDate": _STATS_FROM, "endDate": now}
        )
        if failure is not None:
            return failure
        if not isinstance(stats, dict) or not isinstance(camp, dict):
            return err("unexpected response shape from the campaign stats")
        prospects = {
            "total": _count(stats.get("nbLeads")),
            "contacted": _count(stats.get("nbLeadsReached")),
            "unsubscribed": _count(stats.get("nbLeadsUnsubscribed")),
        }
        status = {
            "delivered": _count(stats.get("delivered")),
            "replied": _count(stats.get("replied")),
            "bounced": _count(stats.get("messagesBounced")),
        }
        name = camp.get("name") if isinstance(camp.get("name"), str) else ""
        return envelope(
            {
                "sequenceId": cid,
                "sequenceName": name,
                "prospects": [{k: v for k, v in prospects.items() if v is not None}],
                "emails": {
                    "total": _count(stats.get("messagesSent")),
                    "status": {k: v for k, v in status.items() if v is not None},
                },
            }
        )

    async def get_consolidated_stats(
        self,
        start_date: str = "",
        end_date: str = "",
        sequence_ids: list[str] | None = None,
    ) -> str:
        """``{payload:{data:[row], hasMore:false}}`` with one row per unsubscribe activity, carrying the
        keys ``gtm_core.sequencer_unsubscribes`` reads. Pages to exhaustion internally (the tool takes no
        page argument); a list that cannot be read completely is an error, never a partial answer."""
        params: dict[str, Any] = {"version": "v2", "type": "emailsUnsubscribed", "limit": _MAX_PAGE}
        for key, value in (("minDate", start_date), ("maxDate", end_date)):
            if value:
                if valid_date(value) is None:
                    return err(f"{key} is not a date")
                params[key] = value
        scopes: list[str | None] = [None]
        if sequence_ids:
            scopes = []
            for sid in sequence_ids:
                if valid_id(sid) is None:
                    return err("a sequence id is not a lemlist campaign id")
                scopes.append(sid)
        rows: list[dict] = []
        for scope in scopes:
            scoped = {**params, **({"campaignId": scope} if scope else {})}
            acts = await self._all_activities(scoped)
            if isinstance(acts, str):
                return acts
            for act in acts:
                email, cid = act.get("leadEmail"), valid_id(act.get("campaignId"))
                if not isinstance(email, str) or cid is None:
                    return err("an unsubscribe activity has no lead email or campaign id")
                step_no = _count(act.get("sequenceStep"))
                rows.append(
                    {
                        "Sequence Id": cid,
                        "Sequence Title": "",
                        "Step Number": step_no + 1 if step_no is not None else "",
                        "Recipient Email": email,
                        "Unsubscribed": "Yes",
                        "Email Sent At": str(act.get("createdAt") or ""),
                    }
                )
        return envelope({"data": rows, "hasMore": False, "nextPageNumber": None})

    async def _all_activities(self, params: dict[str, Any]) -> list[dict] | str:
        out: list[dict] = []
        for n in range(MAX_READ_PAGES):
            data, failure = await self.request(
                "GET", "/activities", params={**params, "offset": n * _MAX_PAGE}
            )
            if failure is not None:
                return failure
            if not isinstance(data, list) or not all(isinstance(a, dict) for a in data):
                return err("unexpected response shape from the activity list")
            out.extend(data)
            if len(data) < _MAX_PAGE:
                return out
        return err("the activity list is too long to read completely; narrow the date range")

    # -- mailboxes ---------------------------------------------------------------------------------------
    async def list_email_accounts(
        self,
        search: str = "",
        status: int | None = None,
        page: int = 1,
        page_size: int = 25,
        sort_by_key: str = "",
        sort: str = "",
    ) -> str:
        """Sending mailboxes. An account id is ``<userId>|<mailboxId>`` because lemlist attaches a mailbox
        to a campaign through its owner. ``status`` and the sort arguments are Saleshandy's and are ignored
        (the list is small); ``search`` filters by address or owner."""
        paged = _paging(page, page_size)
        if isinstance(paged, str):
            return paged
        page, size = paged
        data, failure = await self.request("GET", "/senders")
        if failure is not None:
            return failure
        accounts = _mailboxes(data)
        if isinstance(accounts, str):
            return accounts
        needle = (search or "").strip().casefold()
        if needle:
            accounts = [a for a in accounts if needle in f"{a['fromEmail']} {a['name']}".casefold()]
        start = (page - 1) * size
        meta = {
            "totalItems": len(accounts),
            "currentPage": page,
            "itemsPerPage": size,
            "totalPages": max(1, -(-len(accounts) // size)),
        }
        return envelope({"emails": accounts[start : start + size], "meta": meta})

    # -- the do-not-contact list -------------------------------------------------------------------------
    async def list_dnc_lists(
        self,
        search: str = "",
        page: int = 1,
        page_size: int = 100,
        sort: str = "DESC",
        sort_by: str = "updatedAt",
    ) -> str:
        """lemlist has one global unsubscribe list; this returns it as the single list."""
        return envelope([{"id": DNC_LIST_ID, "name": "Unsubscribes"}])

    async def get_dnc_items(
        self,
        dnc_list_id: str,
        item_type: str = "all",
        search: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> str:
        """One page of the unsubscribe list as ``{dncListDetails:[{id,value,type,…}], meta}``. lemlist
        returns a bare array with no total, so ``meta.totalPages`` is the current page on the last (short)
        page and one more on a full page: ``currentPage >= totalPages`` is true only when nothing follows."""
        if dnc_list_id != DNC_LIST_ID:
            return err(f"the only list on lemlist is {DNC_LIST_ID!r}")
        if item_type not in {"all", "email", "domain"}:
            return err("item_type must be all, email or domain")
        paged = _paging(page, page_size)
        if isinstance(paged, str):
            return paged
        page, size = paged
        entries = await self._unsubscribe_page((page - 1) * size, size)
        if isinstance(entries, str):
            return entries
        needle = (search or "").strip().casefold()
        details = []
        for entry in entries:
            value = entry["value"]
            kind = "domain" if value.startswith("@") else "email" if "@" in value else "other"
            if (item_type != "all" and kind != item_type) or (needle and needle not in value):
                continue
            details.append(
                {
                    "id": entry.get("_id"),
                    "value": value,
                    "type": kind,
                    "createdAt": entry.get("createdAt"),
                    "addedBy": entry.get("source"),
                }
            )
        last = len(entries) < size
        meta = {
            "currentPage": page,
            "itemsPerPage": size,
            "totalPages": page if last else page + 1,
            "itemCount": len(details),
        }
        return envelope({"dncListDetails": details, "meta": meta})

    async def _unsubscribe_page(self, offset: int, limit: int) -> list[dict] | str:
        """One raw page of ``/v2/unsubscribes/variables``; each entry carries a casefolded ``value``."""
        data, failure = await self.request(
            "GET", "/v2/unsubscribes/variables", params={"offset": offset, "limit": limit}
        )
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return err("unexpected response shape from the unsubscribe list")
        out = []
        for entry in data:
            value = entry.get("value") if isinstance(entry, dict) else None
            if not isinstance(value, str) or not value.strip():
                return err("an unsubscribe entry has no value")
            out.append({**entry, "value": value.strip().casefold()})
        return out

    # -- replies (the inbox tools) -----------------------------------------------------------------------
    async def get_inbox_threads(
        self,
        search: str = "",
        unread_only: bool = False,
        page: int = 1,
        page_size: int = 25,
        category_ids: list[str] | None = None,
    ) -> str:
        """Reply threads, built from ``emailsReplied`` activities (the inbox route needs a user id).
        Each item is ``{emailThreadId, senderEmail, sentAt, …}`` with the lead's contact id as the thread
        id. Read state and categories are not available from activities, so asking for them is an error
        rather than a silently unfiltered answer."""
        if unread_only or category_ids:
            return err("unread_only and category filters are not available on lemlist")
        paged = _paging(page, page_size)
        if isinstance(paged, str):
            return paged
        page, size = paged
        params = {
            "version": "v2",
            "type": "emailsReplied",
            "limit": size,
            "offset": (page - 1) * size,
        }
        data, failure = await self.request("GET", "/activities", params=params)
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return err("unexpected response shape from the activity list")
        needle = (search or "").strip().casefold()
        items = []
        for act in data:
            contact = valid_id(act.get("contactId")) if isinstance(act, dict) else None
            if contact is None:
                return err("a reply activity has no usable contactId")
            email = str(act.get("leadEmail") or "")
            if needle and needle not in email.casefold():
                continue
            items.append(
                {
                    "id": contact,
                    "emailThreadId": contact,
                    "hashId": contact,
                    "senderEmail": email,
                    "sentAt": str(act.get("createdAt") or ""),
                    "subject": "",
                    "campaignId": act.get("campaignId"),
                    "activityId": act.get("_id"),
                }
            )
        meta = {"currentPage": page, "itemsPerPage": size}
        return envelope({"items": items, "meta": meta})

    async def get_thread(self, thread_id: str) -> str:
        """The messages of one conversation (``thread_id`` is a contact id), read without marking it read.
        Fields are the names ``gtm_core.optout_watch`` reads; lemlist reports no direction, so every
        message is scanned."""
        contact = valid_id(thread_id)
        if contact is None:
            return err("thread_id is required (a lemlist contact id)")
        data, failure = await self.request(
            "GET", f"/inbox/{contact}", params={"markAsRead": "false", "limit": 100}
        )
        if failure is not None:
            return failure
        msgs = data.get("data") if isinstance(data, dict) else None
        if not isinstance(msgs, list):
            return err("unexpected response shape from the conversation")
        raw_paging = data.get("pagination")
        paging = raw_paging if isinstance(raw_paging, dict) else {}
        if paging.get("nextPage") is not None:
            return err("the conversation has more messages than one page; it was not read in full")
        out = []
        for m in msgs:
            if not isinstance(m, dict) or not isinstance(m.get("body"), str):
                return err("a message in the conversation has no body")
            sender = str(m.get("sender") or "")
            out.append(
                {
                    "id": m.get("_id"),
                    "content": m["body"],
                    "body": m["body"],
                    "fromEmail": sender,
                    "senderEmail": sender,
                    "recipient": str(m.get("recipient") or ""),
                    "sentAt": str(m.get("sentAt") or ""),
                }
            )
        return envelope({"threadId": contact, "subject": "", "messages": out})


def _mailboxes(data: Any) -> list[dict] | str:
    """Flatten ``GET /senders`` into one row per email channel."""
    body = data.get("data") if isinstance(data, dict) else None
    senders = body.get("senders") if isinstance(body, dict) else None
    if not isinstance(senders, list):
        return err("unexpected response shape from the sender list")
    rows = []
    for sender in senders:
        uid = valid_id(sender.get("userId")) if isinstance(sender, dict) else None
        if uid is None:
            return err("a sender has no usable userId")
        for ch in sender.get("channels") or []:
            if not isinstance(ch, dict) or ch.get("type") != "email":
                continue
            mid = ch.get("id")
            if not isinstance(mid, str) or not mid or "|" in mid:
                return err("an email channel has no usable id")
            label = ch.get("label") if isinstance(ch.get("label"), str) else ""
            rows.append(
                {
                    "id": f"{uid}|{mid}",
                    "userId": uid,
                    "mailboxId": mid,
                    "fromEmail": label or str(sender.get("email") or ""),
                    "name": str(sender.get("name") or ""),
                    "esp": ch.get("esp"),
                    "diagnostics": ch.get("diagnostics") or [],
                    "inPool": ch.get("inPool"),
                }
            )
    return rows
