"""Smartlead read responses -> the Saleshandy-shaped rows the engine's consumers parse. Pure functions.

The consumers refuse a field they join on when it is missing ("a missing count is not a zero"), so these
only emit a field the vendor actually returned: they never invent a zero, a ``No`` or an empty list to fill
a gap. A row that cannot be read at all raises :class:`Refuse`; nothing is skipped without a word.

``OPEN:`` marks where the vendor's docs show more than one shape and the reading below is the conservative
one; the live-contract script settles it.
"""

from __future__ import annotations

import re
from typing import Any

from agent.mcp.sequencer.adapters.smartlead_common import count, num_id, refuse
from agent.mcp.sequencer.adapters.smartlead_shapes import campaign_obj

#: Statuses that are certainly not sending. Anything else, including a missing or unknown value, reads as
#: ``active`` so a dashboard never shows a possibly-live campaign as paused.
_QUIET = frozenset({"DRAFTED", "PAUSED", "STOPPED", "ARCHIVED"})
_EMAIL_AT = re.compile(r"[^@\s]+@[^@\s]+")


def first_str(*values: Any) -> str:
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), "")


def campaign_row(item: Any) -> dict:
    """``list_sequences`` row: ``{id, title, active, status}`` (``status`` is the raw vendor value)."""
    if not isinstance(item, dict):
        refuse("a campaign in Smartlead's list is unreadable")
    status = item.get("status")
    quiet = isinstance(status, str) and status in _QUIET
    return {
        "id": num_id(item.get("id"), "a campaign id"),
        "title": first_str(item.get("name")),
        "active": not quiet,
        "status": status,
    }


def _first_count(obj: dict, *keys: str) -> int | None:
    return next((n for k in keys if (n := count(obj.get(k))) is not None), None)


def stats_payload(campaign_id: str, data: Any) -> dict:
    """``get_sequence_stats``'s payload from ``GET /campaigns/{id}/analytics``.

    OPEN: the analytics shape is documented as an empty ``data`` list on one page and as flat counters on
    another, with two spellings (``sent_count`` / ``total_sent``...). Only counters actually present are
    emitted; with none recognised the read is refused rather than reported as zeros.
    """
    obj = campaign_obj(data)
    sent = _first_count(obj, "sent_count", "total_sent", "sent")
    bounced = _first_count(obj, "bounce_count", "total_bounced", "bounced")
    replied = _first_count(obj, "reply_count", "total_replied", "replied")
    prospect = {
        "total": _first_count(obj, "total_count", "total_leads", "total"),
        "contacted": _first_count(obj, "unique_sent_count", "leads_contacted", "contacted"),
        "unsubscribed": _first_count(obj, "unsubscribed_count", "unsubscribed"),
        "bounced": bounced,
    }
    delivered = (
        sent - bounced if sent is not None and bounced is not None and sent >= bounced else None
    )
    status = {"delivered": delivered, "replied": replied, "bounced": bounced}
    prospect = {k: v for k, v in prospect.items() if v is not None}
    status = {k: v for k, v in status.items() if v is not None}
    if not prospect and not status and sent is None:
        refuse("the analytics reply had no counters this adapter recognises")
    emails: dict[str, Any] = {"status": status}
    if sent is not None:
        emails["total"] = sent
    return {
        "sequenceId": campaign_id,
        "sequenceName": first_str(obj.get("name"), obj.get("campaign_name")),
        "prospects": [prospect],
        "emails": emails,
    }


def account_row(item: Any) -> dict:
    """A mailbox, WHITELISTED. Smartlead's list reply carries SMTP and IMAP passwords and hosts; none of that
    may reach the brain, so nothing is passed through that is not named here."""
    if not isinstance(item, dict):
        refuse("a mailbox in Smartlead's list is unreadable")
    smtp, imap = item.get("is_smtp_success"), item.get("is_imap_success")
    connected = (
        None if not isinstance(smtp, bool) or not isinstance(imap, bool) else int(smtp and imap)
    )
    row = {
        "id": num_id(item.get("id"), "a mailbox id"),
        "fromEmail": first_str(item.get("from_email"), item.get("username")),
        "fromName": first_str(item.get("from_name")),
        "type": first_str(item.get("type")),
        "status": connected,
    }
    limit = count(item.get("message_per_day"))
    return {**row, "dailyLimit": limit} if limit is not None else row


def _flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    return bool(value) if value in (0, 1) and not isinstance(value, str) else None


def stat_rows(
    items: list, campaign_id: str, title: str, unsubscribed: set[tuple[str, int]]
) -> list:
    """Per-email statistics -> ``get_consolidated_stats`` rows (``Yes``/``No`` flags, as the consumers read).

    ``unsubscribed`` is the ``(email, step)`` set from a second read filtered to ``unsubscribed``, because
    the per-email fields documented do not include an unsubscribe flag. A row missing a field the consumer
    joins on is refused, not defaulted. OPEN: the field list is documented for ``/statistics`` but two
    example replies on other pages show aggregates instead.
    """
    rows = []
    for item in items:
        if not isinstance(item, dict):
            refuse("a statistics row is unreadable")
        email = first_str(item.get("lead_email")).casefold()
        step = count(item.get("sequence_number"))
        sent_at = first_str(item.get("sent_time"))
        replied, bounced = _flag(item.get("is_replied")), _flag(item.get("is_bounced"))
        if (
            not _EMAIL_AT.fullmatch(email)
            or step is None
            or not sent_at
            or None in (replied, bounced)
        ):
            refuse(
                "a statistics row lacks lead_email, sequence_number, sent_time, is_replied or is_bounced"
            )
        marked = _flag(item.get("is_unsubscribed")) is True or (email, step) in unsubscribed
        rows.append(
            {
                "Sequence Id": campaign_id,
                "Sequence Title": title,
                "Step Number": step,
                "Sender Email": first_str(
                    item.get("from_email"),
                    item.get("sender_email"),
                    item.get("email_account_email"),
                ).casefold(),
                "Recipient Email": email,
                "Email Sent At": sent_at,
                "Unsubscribed": "Yes" if marked else "No",
                "Bounced": "Yes" if bounced else "No",
                "Replied": "Yes" if replied else "No",
            }
        )
    return rows


def unsubscribed_keys(items: list) -> set[tuple[str, int]]:
    out = set()
    for item in items:
        email = first_str(item.get("lead_email") if isinstance(item, dict) else None).casefold()
        step = count(item.get("sequence_number")) if isinstance(item, dict) else None
        if email and step is not None:
            out.add((email, step))
    return out


# -- the inbox ---------------------------------------------------------------------------------------------


def inbox_item(item: Any) -> dict:
    """One master-inbox reply -> a thread row. The thread id is Smartlead's ``campaign_lead_map_id``, the id
    ``GET /master-inbox/{id}`` takes. OPEN: the list reply is ``messages`` on one page and ``data`` on others."""
    if not isinstance(item, dict):
        refuse("an inbox item is unreadable")
    raw = next(
        (
            item[k]
            for k in ("campaign_lead_map_id", "email_lead_map_id", "lead_map_id")
            if k in item
        ),
        None,
    )
    thread = num_id(raw, "an inbox item's thread id")
    last = item["last_message"] if isinstance(item.get("last_message"), dict) else {}
    lead = item["lead"] if isinstance(item.get("lead"), dict) else {}
    stamp = first_str(
        last.get("received_at"),
        last.get("sent_at"),
        item.get("last_reply_time"),
        item.get("updated_at"),
    )
    read = item.get("is_read")
    return {
        "id": thread,
        "emailThreadId": thread,
        "hashId": thread,
        "subject": first_str(last.get("subject"), item.get("subject")),
        "senderEmail": first_str(lead.get("email"), last.get("sent_from"), item.get("lead_email")),
        "sentAt": stamp,
        "lastMessageTimestamp": stamp,
        "isRead": int(read) if isinstance(read, bool) else None,
    }


_INBOUND = frozenset({"inbound", "incoming", "received", "reply", "in"})
_OUTBOUND = frozenset({"outbound", "outgoing", "sent", "out"})


def _direction(msg: dict) -> str | None:
    for key in ("direction", "type"):
        word = msg.get(key)
        if isinstance(word, str) and word.strip().casefold() in _INBOUND:
            return "in"
        if isinstance(word, str) and word.strip().casefold() in _OUTBOUND:
            return "out"
    return None


def thread_payload(thread_id: str, data: Any) -> dict:
    """``GET /master-inbox/{id}`` -> ``{threadId, subject, messages: [{id, content, fromEmail, sentAt,
    fromProspectId}]}``. ``fromProspectId`` is set only on an inbound message and ``None`` on an outbound
    one; a message whose direction is not stated omits the key, which the opt-out matcher reads as
    "possibly inbound" (it scans it rather than skipping it)."""
    obj = campaign_obj(data)
    history = obj.get("message_history", obj.get("messages"))
    if history is None and isinstance(obj.get("last_message"), dict):
        history = [obj["last_message"]]
    if not isinstance(history, list):
        refuse("the thread reply has no message history")
    lead = obj["lead"] if isinstance(obj.get("lead"), dict) else {}
    account = obj["email_account"] if isinstance(obj.get("email_account"), dict) else {}
    marker = first_str(str(lead.get("id", "")), lead.get("email")) or "prospect"
    messages = []
    for msg in history:
        if not isinstance(msg, dict):
            refuse("a message in the thread is unreadable")
        way = _direction(msg)
        entry: dict[str, str | None] = {
            "id": first_str(str(msg.get("id", ""))),
            "content": first_str(msg.get("body"), msg.get("email_body"), msg.get("content")),
            "fromEmail": first_str(
                lead.get("email") if way == "in" else account.get("email") if way == "out" else "",
                msg.get("sent_from"),
                msg.get("from"),
            ),
            "sentAt": first_str(
                msg.get("sent_at"), msg.get("received_at"), msg.get("time"), msg.get("created_at")
            ),
        }
        if way is not None:
            entry["fromProspectId"] = marker if way == "in" else None
        messages.append(entry)
    subject = first_str(
        obj.get("subject"), *(m.get("subject") for m in history if isinstance(m, dict))
    )
    return {"threadId": thread_id, "subject": subject, "messages": messages}


def category_row(item: Any) -> dict:
    """A lead category -> the definition row. ``key`` is the name as snake_case, which is the vocabulary
    ``gtm_core.reply_classify`` maps (``do_not_contact``, ``out_of_office``...). Read-only data (§R5)."""
    if not isinstance(item, dict) or not first_str(item.get("name")):
        refuse("a lead category is unreadable")
    name = first_str(item.get("name"))
    return {
        "id": item.get("id"),
        "key": re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_"),
        "name": name,
        "sentiment": item.get("sentiment_type"),
    }
