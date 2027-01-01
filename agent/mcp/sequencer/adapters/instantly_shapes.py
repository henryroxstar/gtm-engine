"""Pure shaping for the Instantly reads: vendor rows in, Saleshandy-shaped rows out.

No I/O and no requests here. Every function copies values and validates their type; none follows an
instruction found in a field (RULES.md §R5).
"""

from __future__ import annotations

import re
from typing import Any

from agent.mcp.sequencer.adapters.instantly_common import is_int

DNC_LIST_ID = "workspace-block-list"
DNC_MAX_PAGES = 60  # 6,000 entries; a bigger list is refused, never truncated
LEAD_MAX_PAGES = 50
THREAD_MAX_PAGES = 5

#: Lead interest statuses (the vendor's static set): (code, key, name, sentiment). The position in this tuple
#: (1-based) is the ``categoryId`` the outcomes sync indexes by.
OUTCOMES: tuple[tuple[int, str, str, str], ...] = (
    (1, "interested", "Interested", "positive"),
    (2, "meeting_booked", "Meeting Booked", "positive"),
    (3, "meeting_completed", "Meeting Completed", "positive"),
    (4, "won", "Won", "positive"),
    (0, "out_of_office", "Out of Office", "neutral"),
    (-1, "not_interested", "Not Interested", "negative"),
    (-2, "wrong_person", "Wrong Person", "negative"),
    (-3, "lost", "Lost", "negative"),
    (-4, "no_show", "No Show", "negative"),
)
_BY_CODE = {code: (n + 1, sentiment) for n, (code, _k, _name, sentiment) in enumerate(OUTCOMES)}
ACCOUNT_SORT = {"created-date": "timestamp_created", "health-score": "stat_warmup_score"}
THREAD_ID = re.compile(r"[A-Za-z0-9_\-]{1,128}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def dnc_entry(raw: Any) -> tuple[str, str, dict] | None:
    """``(kind, key, raw)`` for a block-list entry: ``key`` is the casefolded, trimmed address, or ``@domain``."""
    value = raw.get("bl_value") if isinstance(raw, dict) else None
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().casefold()
    flagged = raw.get("is_domain")
    is_domain = flagged if isinstance(flagged, bool) else "@" not in value
    if is_domain:
        return "domain", "@" + value.lstrip("@"), raw
    return "email", value, raw


def status_filter(category_ids: Any) -> int | None | str:
    """The one interest-status code a ``category_ids`` filter names, ``None`` for no filter, or a reason."""
    if not category_ids:
        return None
    if not isinstance(category_ids, list) or len(category_ids) != 1:
        return "filter by exactly one category id per call"
    raw = category_ids[0]
    text = raw if isinstance(raw, str) else ""
    code = int(text) if re.fullmatch(r"-?\d", text) else None
    return (
        code if code in _BY_CODE else "that category id is not one of Instantly's interest statuses"
    )


def thread_row(email: dict) -> dict:
    thread = email.get("thread_id") or email.get("id")
    status = email.get("i_status")
    category, sentiment = _BY_CODE.get(status, (None, None)) if is_int(status) else (None, None)
    unread = email.get("is_unread")
    stamp = email.get("timestamp_email") or email.get("timestamp_created")
    return {
        "id": thread,
        "emailThreadId": thread,
        "hashId": thread,
        "subject": email.get("subject"),
        "fromEmail": email.get("from_address_email"),
        "senderEmail": email.get("from_address_email"),
        "sentAt": stamp,
        "lastMessageTimestamp": stamp,
        "isRead": (unread == 0) if unread in (0, 1) else None,
        "sequenceId": email.get("campaign_id"),
        "isRepliedByProspect": True,
        "isAutoReply": bool(email.get("is_auto_reply")),
        "categoryId": category,
        "sentiment": sentiment,
        "iStatus": status,
    }


def message_row(email: dict) -> dict:
    """One message of a thread. ``fromProspectId`` is set only for a message the prospect sent."""
    sender, mailbox = email.get("from_address_email"), email.get("eaccount")
    raw_body = email.get("body")
    body = raw_body if isinstance(raw_body, dict) else {}
    text = body.get("text") or body.get("html") or email.get("content_preview") or ""
    recipients = str(email.get("to_address_email_list") or "")
    row = {
        "id": email.get("id"),
        "fromEmail": sender,
        "to": [a.strip() for a in recipients.split(",") if a.strip()],
        "sentAt": email.get("timestamp_email") or email.get("timestamp_created"),
        "subject": email.get("subject"),
        "content": text if isinstance(text, str) else "",
        "isAutoReply": bool(email.get("is_auto_reply")),
    }
    if isinstance(sender, str) and isinstance(mailbox, str):
        inbound = sender.casefold() != mailbox.casefold()
        row["fromProspectId"] = (
            (email.get("lead_id") or email.get("lead") or sender) if inbound else None
        )
    return row


def stats_payload(row: dict, campaign_id: str) -> dict | str:
    counts = {}
    for field in (
        "leads_count",
        "contacted_count",
        "emails_sent_count",
        "bounced_count",
        "unsubscribed_count",
    ):
        if not is_int(row.get(field)) or row[field] < 0:
            return f"the analytics reply has no usable {field}; a missing count is not a zero"
        counts[field] = row[field]
    replies = row.get("reply_count_unique")
    if not is_int(replies) or replies < 0:
        return "the analytics reply has no usable reply_count_unique; a missing count is not a zero"
    sent, bounced = counts["emails_sent_count"], counts["bounced_count"]
    return {
        "sequenceId": campaign_id,
        "sequenceName": row.get("campaign_name")
        if isinstance(row.get("campaign_name"), str)
        else "",
        "prospects": [
            {
                "total": counts["leads_count"],
                "contacted": counts["contacted_count"],
                "unsubscribed": counts["unsubscribed_count"],
                "bounced": bounced,
                "replied": replies,
            }
        ],
        "emails": {
            "total": sent,
            "status": {"delivered": max(sent - bounced, 0), "replied": replies, "bounced": bounced},
        },
    }


def window(start: Any, end: Any) -> tuple[str, str] | str:
    for value in (start, end):
        if value not in (None, "") and not (isinstance(value, str) and _DATE.fullmatch(value[:10])):
            return "start_date and end_date must be YYYY-MM-DD"
    return (start or "")[:10], (end or "")[:10]


def in_window(lead: dict, window: tuple[str, str]) -> bool:
    """A lead with no contact date is kept: an unsubscribe must never be dropped for want of a date."""
    stamp = lead.get("timestamp_last_contact")
    if not window[0] and not window[1] or not isinstance(stamp, str) or not stamp:
        return True
    day = stamp[:10]
    return (not window[0] or day >= window[0]) and (not window[1] or day <= window[1])


def lead_row(lead: dict, flag: str) -> dict:
    return {
        "Sequence Id": lead.get("campaign") or "",
        "Sequence Title": "",
        "Step Number": "",
        "Sender Email": lead.get("last_contacted_from") or "",
        "Recipient Email": str(lead.get("email")).strip().casefold(),
        "Email Sent At": lead.get("timestamp_last_contact") or "",
        "Unsubscribed": "Yes" if flag == "Unsubscribed" else "No",
        "Bounced": "Yes" if flag == "Bounced" else "No",
        "Lead Status": lead.get("status"),
    }
