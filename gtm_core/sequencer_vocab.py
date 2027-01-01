"""The sequencer vocabulary, stated once: which providers exist, what a sequencer tool may
never be called, how a sequencer error looks, and the words the operator reads for each vendor.

Every surface that needs one of these imports it from here — `agent/permissions.py`,
`scripts/generate_send_leaves.py` (the OSS hook files and the IDE guard are generated from
it), `gtm_core/mcp_categories.py`, the dispatchers and the stdio server. A second copy of any
list in this module is the drift that let a categorised connector admit `remove_dnc_items`.

The HTTP-level deny list (which `(host, method, path)` an adapter may never send) lives in each
adapter's ``DENIED_ROUTES``; this module holds the TOOL-NAME vocabulary, which also has to cover
vendor-hosted MCP servers we never wire but an operator might connect by hand.
"""

from __future__ import annotations

#: The closed set of sequencers the engine can drive. ``email_tool`` values outside it take the
#: manual path; a provider outside it is refused by every dispatcher, router and sweep.
PROVIDERS: tuple[str, ...] = ("saleshandy", "instantly", "smartlead", "lemlist")

# ── Tool-name deny vocabulary (matched on the LEAF, on every connector) ──────────────────────
# A prefix list, not an exact-leaf list, because a vendor-hosted MCP names its verbs however it
# likes and its server segment is an opaque UUID — nothing but the leaf identifies the verb.

#: Puts a campaign into a sending state. Denied in every context: a person activates in the
#: vendor's own UI.
SEND_STATE_PREFIXES: tuple[str, ...] = (
    "activate_",
    "resume_",
    "activate",
    "resume",
    "enable_campaign",
    "enable_sequence",
    "update_sequence_status",
    "start_campaign",
    "start_sequence",
    "launch_campaign",
    "launch_sequence",
    "update_campaign_status",
)
# Narrower than the bare `start_` / `launch_` the PRD names (S12.1): the interactive send-guard hook and
# the IDE guard read these prefixes too, and a bare `start_` would deny the desktop app's own
# `start_session`. A vendor verb that does not begin with one of these is caught by the route
# allowlist (the adapter cannot send it) and by L13's dated hosted-`tools/list` fixture.

#: Pushes a person into a campaign. Denied to the brain; only the Python enroll dispatcher calls
#: the exact leaves it is built for, inside ``email_context()``.
ENROLL_PREFIXES: tuple[str, ...] = (
    "add_leads_",
    "import_prospects_",
    "add_lead_",
    "add_lead",
    "add_leads",
    "import_leads",
    "upload_leads",
    "create_lead",
    "review_lead",
)

#: Takes a person OFF a do-not-contact list. Denied in every context, with no admitting context:
#: nothing here may un-suppress someone who asked to be left alone.
DNC_REMOVE_PREFIXES: tuple[str, ...] = (
    "delete_dnc",
    "remove_dnc",
    "resubscribe",
    "delete_blocklist",
    "remove_blocklist",
    "delete_block_list",
    "remove_block_list",
    "remove_from_blocklist",
    "remove_from_block_list",
    "delete_unsubscribe",
    "remove_unsubscribe",
    "delete_suppression",
    "remove_suppression",
)

#: Sends a message to a prospect. Denied in every context (the reply path has its own gate and
#: does not run through a sequencer tool).
REPLY_SEND_PREFIXES: tuple[str, ...] = (
    "reply_to_email",
    "send_reply",
    "forward_email",
)

#: A generic passthrough to the vendor's whole API (lemlist's hosted MCP has one). Denied in
#: every context: it can reach every route above.
PASSTHROUGH_PREFIXES: tuple[str, ...] = ("call_api",)

#: Every prefix above, for callers that only need "is this a sequencer external-effect verb".
ALL_DENIED_PREFIXES: tuple[str, ...] = (
    SEND_STATE_PREFIXES
    + ENROLL_PREFIXES
    + DNC_REMOVE_PREFIXES
    + REPLY_SEND_PREFIXES
    + PASSTHROUGH_PREFIXES
)

#: A vendor's own MCP names the do-not-contact list in its own words (block list, unsubscribes,
#: suppression), so a removal is also recognised by SHAPE: a removing verb at the start of the leaf and one of
#: these nouns anywhere in it. Prefix lists alone missed `delete_block_list_entry` for exactly that reason.
_REMOVAL_VERBS: tuple[str, ...] = ("delete", "remove", "clear", "purge", "revoke", "resubscribe")
_SUPPRESSION_NOUNS: tuple[str, ...] = (
    "dnc",
    "blocklist",
    "block_list",
    "unsubscribe",
    "suppress",
    "do_not_contact",
)

#: Vendor names a hosted MCP may put in front of a verb (`instantly_activate_campaign`).
_VENDOR_PREFIXES: tuple[str, ...] = (*PROVIDERS, "sequencer")


def normalise_leaf(leaf: str) -> str:
    """Lower-cased, trimmed, hyphens as underscores, and a leading vendor name taken off — so spelling and
    a vendor prefix cannot slip a verb past a prefix match."""
    name = str(leaf).strip().lower().replace("-", "_")
    for vendor in _VENDOR_PREFIXES:
        if name.startswith(vendor + "_"):
            return name[len(vendor) + 1 :]
    return name


def denied_by_vocabulary(leaf: str) -> bool:
    """True when a tool leaf is a send-state, enrol, do-not-contact-removal, reply-send or passthrough verb
    by prefix or by shape. Case and vendor prefix are normalised first. Does NOT decide the enrol leaves
    that an approved dispatch may call: the caller checks those exact names before asking this."""
    name = normalise_leaf(leaf)
    if name.startswith(ALL_DENIED_PREFIXES):
        return True
    return name.startswith(_REMOVAL_VERBS) and any(noun in name for noun in _SUPPRESSION_NOUNS)


# ── Error contract ───────────────────────────────────────────────────────────────────────────

#: Every refusal or failure from the `sequencer` stdio server starts with this. Tools never
#: raise; a caller tells data from failure by this prefix alone.
ERROR_PREFIX = "[sequencer-error]"

#: Prefixes still produced by code that has not moved behind the shared adapter. Classified
#: exactly like ``ERROR_PREFIX`` until Saleshandy moves (PRD S0b), then removed.
LEGACY_ERROR_PREFIXES: tuple[str, ...] = ("[saleshandy-error]",)

ERROR_PREFIXES: tuple[str, ...] = (ERROR_PREFIX, *LEGACY_ERROR_PREFIXES)

NOT_CONFIGURED = f"{ERROR_PREFIX} no API key for the active sequencer — the server cannot reach it."


def is_error(raw: str) -> bool:
    """True when ``raw`` is a sequencer refusal or failure string (either prefix)."""
    return isinstance(raw, str) and raw.startswith(ERROR_PREFIXES)


def error_tail(raw: str) -> str:
    """The text after the error prefix, stripped; ``""`` when ``raw`` is not an error."""
    for prefix in ERROR_PREFIXES:
        if isinstance(raw, str) and raw.startswith(prefix):
            return raw[len(prefix) :].strip()
    return ""


# ── Operator copy (PRD §6) ───────────────────────────────────────────────────────────────────
# Every refusal, alert and success line names the ACTIVE vendor through this table and nothing
# else. Saleshandy's entry is the wording the engine used before this table existed.

PHRASES: dict[str, dict[str, str]] = {
    "saleshandy": {
        "noun": "Saleshandy",
        "campaign": "sequence",
        "dnc_list_name": "Do Not Contact list",
        "dnc_ui_path": "Saleshandy → Settings → Do Not Contact",
    },
    "instantly": {
        "noun": "Instantly",
        "campaign": "campaign",
        "dnc_list_name": "Blocklist",
        "dnc_ui_path": "Instantly → Settings → Blocklist",
    },
    "smartlead": {
        "noun": "Smartlead",
        "campaign": "campaign",
        "dnc_list_name": "Global Block List",
        "dnc_ui_path": "Smartlead → Settings → Global Block List",
    },
    "lemlist": {
        "noun": "lemlist",
        "campaign": "campaign",
        "dnc_list_name": "unsubscribe list",
        "dnc_ui_path": "lemlist → Settings → Unsubscribes",
    },
}

_GENERIC = {
    "noun": "your sequencer",
    "campaign": "sequence",
    "dnc_list_name": "do-not-contact list",
    "dnc_ui_path": "your sequencer's do-not-contact settings",
}


def phrase(provider: str | None, key: str) -> str:
    """The operator-facing word ``key`` for ``provider``; a neutral phrase for an unknown one.

    Never raises on an unknown provider — copy must render even when the provider is the thing
    that is wrong — but an unknown ``key`` is a programming error and raises ``KeyError``.
    """
    table = PHRASES.get((provider or "").strip().casefold(), _GENERIC)
    return table[key]
