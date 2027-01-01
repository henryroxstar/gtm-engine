"""Turn an adapter's NORMALISED compliance settings into the payloads the preflight already understands.

The compliance preflight (``gtm_core.email_compliance``) reads Saleshandy-shaped payloads: numbered setting
codes and a mailbox list with a ``signature`` setting. The shared adapters return one vendor-neutral dict
(``SequencerAdapter.read_settings``)::

    {"stop_on_reply": bool|None, "unsubscribe_header": bool|None, "unsubscribe_present": bool|None,
     "mailbox_postal_address": {mailbox_id: str|None}, "mailbox_postal_address_note": str|None}

``None`` means NOT READABLE. It is carried through as an ABSENT setting, never as ``off`` and never as
``on``: the preflight already fails an absent value ("unknown, never 'no objection found'") and only a
dated registry row can turn an unreadable setting into an attestation. An empty mailbox set stays empty, so
``check_addresses`` fails it instead of passing vacuously. ``mailbox_postal_address_note`` (optional) says in
plain words why an address is missing; it is printed and never read as a verdict.
"""

from __future__ import annotations

from typing import Any

# The codes ``gtm_core.email_compliance`` and ``gtm_core.capability_preflight.SETTING_CODES`` read.
_CODE_UNSUB_LINK = 1
_CODE_UNSUB_TEXT = 2
_CODE_STOP_ON_REPLY = 3
_CODE_UNSUB_HEADER = 13

#: Stands in for the unsubscribe wording: the adapter proved something is present in every step but does not
#: carry the text, and ``check_optout`` only needs it to be non-empty.
_PRESENT = "(present in every email step)"


def _flag(value: Any) -> str | None:
    """``"1"`` / ``"0"`` for a real boolean; anything else (None, "true", 1) is unreadable."""
    if value is True:
        return "1"
    if value is False:
        return "0"
    return None


def normalised_settings(data: object) -> dict:
    """The normalised dict from either source: printed bare by ``agent.sequencer_settings_cli``, or under
    ``normalised`` in the sequencer MCP's ``get_sequence_settings`` result (the only one a hosted run has).

    A tool result without a usable ``normalised`` raises: the raw vendor object beside it is not a settings
    read, and treating it as one would hide that nothing was read."""
    if isinstance(data, dict):
        inner = data.get("normalised") if "normalised" in data or "payload" in data else data
        if isinstance(inner, dict):
            return inner
    raise ValueError("no normalised settings here: the sequencer's settings could not be read")


def settings_payload(normalised: dict) -> list[dict]:
    """A ``get_sequence_settings``-shaped list for ``check_optout`` and ``check_capabilities``."""
    out: list[dict] = []
    for code, key in (
        (_CODE_STOP_ON_REPLY, "stop_on_reply"),
        (_CODE_UNSUB_HEADER, "unsubscribe_header"),
    ):
        value = _flag(normalised.get(key))
        if value is not None:
            out.append({"code": code, "value": value})
    if normalised.get("unsubscribe_present") is True:
        out.append({"code": _CODE_UNSUB_TEXT, "value": _PRESENT})
    return out


def accounts_payload(normalised: dict) -> list[dict]:
    """A ``list_email_accounts``-shaped list for ``check_addresses``."""
    addresses = normalised.get("mailbox_postal_address")
    if not isinstance(addresses, dict):
        return []
    return [
        {
            "fromEmail": str(mailbox),
            "settings": [{"code": "signature", "value": str(address or "")}],
        }
        for mailbox, address in addresses.items()
    ]


def address_note(normalised: dict) -> str | None:
    """Why an address is missing, as ONE printed line: a value read from a file cannot add report lines."""
    note = normalised.get("mailbox_postal_address_note")
    return " ".join(note.split())[:300] or None if isinstance(note, str) else None
