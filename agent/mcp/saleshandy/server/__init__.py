"""The Saleshandy worker MCP server (FastMCP, stdio).

A thin wrapper over the Saleshandy REST API for the ``email-sequence`` skill: it lets
the brain **stage** a cold-email sequence — create the sequence, add steps and A/B
variants, define a sending schedule, and attach sending mailboxes — plus read back the
account's mailboxes, sequences, per-sequence stats, and (read-only) the unified-inbox
reply threads that feed the ``inbound-triage`` skill.

CRITICAL SECURITY INVARIANT — this wrapper makes it **structurally impossible for the
brain to cause Saleshandy to send email OR to enroll a lead.** Sending is the email
analogue of the publish gate: *build is a capability, send is not — and send is not
even representable in this tool surface.* In Saleshandy, actual sending is triggered by
**resuming/activating** a sequence; that capability simply does not exist here. There
is deliberately NO tool that activates, resumes, starts, launches, pauses, or otherwise
changes a sequence's status (no ``update_sequence_status``, no "resume", no
"activate"), and NO delete/revoke/destructive tool.

Enrollment (``add_leads_to_sequence`` / ``import_prospects_to_sequence``) — a PII
egress into a real, if paused, sequence — is a SECOND gate (A11), structurally
different from send. The two tools stay *registered* so an agent that tries one gets a
plain-words explanation, but since 2026-10-02 (agent-surface load guards, A4) they
**refuse unconditionally**: they never read the key and never reach Saleshandy. Before
that, only ``agent/permissions.py`` stopped them, and that is a Claude Agent SDK
callback which Antigravity, Cursor and Codex do not run. The only real path to an
enrollment call is Python — ``agent.email_dispatch.dispatch_approved_enrollment``,
which imports the request functions (``_add_leads_to_sequence_request`` /
``_import_prospects_to_sequence_request``) directly and calls them with an
explicitly-resolved key, entirely outside the MCP/tool surface — invoked only after an
operator approves the pack graph's `sequence` gate.

The inbox tools (``get_inbox_threads`` / ``get_thread``) are **read-only** — there is
deliberately NO reply/send tool: a reply is drafted into a ``⟦GATE:reply⟧`` artifact
the operator approves, and the send is performed by gated Python (or the human in the
Saleshandy UI), never by a tool the brain can call. The DNC tools (``list_dnc_lists`` /
``get_dnc_items``) are likewise **read-only**: suppression is a control the brain
*reads and obeys*, never one it edits — there is deliberately NO ``add_dnc_items`` /
remove / clear tool, so the brain cannot un-suppress a contact someone opted out. A
sequence built through this wrapper is **inert**: even once a human approves
enrollment, it cannot send until a human deliberately resumes it in the Saleshandy UI.
Staging is safe; enrollment needs an operator's gate approval; sending is deliberately
unrepresentable.

Boundary (§R6 — all external I/O via MCP): the brain passes parameters in and gets
structured data back; it never sees ``SALESHANDY_API_KEY`` and never makes the HTTP
call. The key is read from the process env (Doppler-injected at spawn), never on the
command line, never echoed into a tool result, a log, or an error message.

No cost metering: Saleshandy is a flat subscription with no per-call finite unit, so —
unlike the RocketReach worker — this server writes NO cost ledger record. The
``GTM_CONTENT_ROOT`` / ``GTM_PROFILES_ROOT`` / ``GTM_PROFILE`` env vars are accepted for
spawn parity and otherwise ignored.

Robustness contract: every tool returns a string. On any failure (no key, HTTP error,
malformed body) it returns a ``[saleshandy-error] …`` string rather than raising — so
the brain gets a tool result it can react to, and the SDK ↔ MCP connection never breaks.

Run it with::

    python -m agent.mcp.saleshandy --transport stdio

PRD-101 PI-R4.1: the pre-split ``server.py`` monolith became this package; every
name it exposed is re-exported here, so ``from agent.mcp.saleshandy.server import X``
and ``python -m agent.mcp.saleshandy`` are unchanged.
"""

from __future__ import annotations

import httpx as httpx

from .reads import (
    get_dnc_items as get_dnc_items,
)
from .reads import (
    get_inbox_threads as get_inbox_threads,
)
from .reads import (
    get_outcomes as get_outcomes,
)
from .reads import (
    get_sequence_settings as get_sequence_settings,
)
from .reads import (
    get_sequence_stats as get_sequence_stats,
)
from .reads import (
    get_thread as get_thread,
)
from .reads import (
    get_unibox_categories as get_unibox_categories,
)
from .reads import (
    list_dnc_lists as list_dnc_lists,
)
from .reads import (
    list_email_accounts as list_email_accounts,
)
from .reads import (
    list_sequences as list_sequences,
)
from .staging import (
    _ENROL_REFUSAL as _ENROL_REFUSAL,
)
from .staging import (
    _add_leads_to_sequence_request as _add_leads_to_sequence_request,
)
from .staging import (
    _get_step_variants_request as _get_step_variants_request,
)
from .staging import (
    _import_prospects_to_sequence_request as _import_prospects_to_sequence_request,
)
from .staging import (
    _list_fields_request as _list_fields_request,
)
from .staging import (
    _list_sequences_page_request as _list_sequences_page_request,
)
from .staging import (
    add_email_accounts_to_sequence as add_email_accounts_to_sequence,
)
from .staging import (
    add_leads_to_sequence as add_leads_to_sequence,
)
from .staging import (
    add_sequence_step as add_sequence_step,
)
from .staging import (
    add_step_variant as add_step_variant,
)
from .staging import (
    create_schedule as create_schedule,
)
from .staging import (
    create_sequence as create_sequence,
)
from .staging import (
    import_prospects_to_sequence as import_prospects_to_sequence,
)
from .staging import (
    update_sequence_settings as update_sequence_settings,
)
from .transport import (
    _API_KEY_ENV as _API_KEY_ENV,
)
from .transport import (
    _BOUND_KEY as _BOUND_KEY,
)
from .transport import (
    _HTTP_TIMEOUT_S as _HTTP_TIMEOUT_S,
)
from .transport import (
    _STEP_TYPE_CODES as _STEP_TYPE_CODES,
)
from .transport import (
    NOT_CONFIGURED as NOT_CONFIGURED,
)
from .transport import (
    SALESHANDY_BASE_URL as SALESHANDY_BASE_URL,
)
from .transport import (
    _call as _call,
)
from .transport import (
    _compact as _compact,
)
from .transport import (
    _headers as _headers,
)
from .transport import (
    _step_type_code as _step_type_code,
)
from .transport import (
    bind_key as bind_key,
)
from .transport import (
    mcp as mcp,
)
from .transport import (
    unbind_key as unbind_key,
)

__all__ = [
    "NOT_CONFIGURED",
    "SALESHANDY_BASE_URL",
    "_API_KEY_ENV",
    "_BOUND_KEY",
    "_ENROL_REFUSAL",
    "_HTTP_TIMEOUT_S",
    "_STEP_TYPE_CODES",
    "_add_leads_to_sequence_request",
    "_call",
    "_compact",
    "_get_step_variants_request",
    "_headers",
    "_import_prospects_to_sequence_request",
    "_list_fields_request",
    "_list_sequences_page_request",
    "_step_type_code",
    "add_email_accounts_to_sequence",
    "add_leads_to_sequence",
    "add_sequence_step",
    "add_step_variant",
    "bind_key",
    "create_schedule",
    "create_sequence",
    "get_dnc_items",
    "get_inbox_threads",
    "get_outcomes",
    "get_sequence_settings",
    "get_sequence_stats",
    "get_thread",
    "get_unibox_categories",
    "httpx",
    "import_prospects_to_sequence",
    "list_dnc_lists",
    "list_email_accounts",
    "list_sequences",
    "mcp",
    "unbind_key",
    "update_sequence_settings",
]
