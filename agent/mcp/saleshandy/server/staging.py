"""Saleshandy staging tools (FastMCP registrations), the Python-only enrollment request
functions, and the two always-refusing enrollment wrappers.

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1); tool bodies, docstrings,
refusal copy and the PII-egress invariant comments are unchanged. Every call goes
through ``transport._call`` so a patch on that module intercepts all staging writes.
"""

from __future__ import annotations

from urllib.parse import quote

from gtm_core.refusal_copy import Refusal

from . import transport
from .transport import _STEP_TYPE_CODES, _compact, _step_type_code, mcp

__all__ = [
    "_ENROL_REFUSAL",
    "_add_leads_to_sequence_request",
    "_get_step_variants_request",
    "_import_prospects_to_sequence_request",
    "_list_fields_request",
    "_list_sequences_page_request",
    "add_email_accounts_to_sequence",
    "add_leads_to_sequence",
    "add_sequence_step",
    "add_step_variant",
    "create_schedule",
    "create_sequence",
    "import_prospects_to_sequence",
    "update_sequence_settings",
]

#: What the two enrolment wrappers answer, always. Built once from the house refusal copy so the
#: wording is the same plain-words shape every other stop in the engine uses. Carries no key and
#: no recipient — it is returned to whatever agent asked, in any harness, whether or not that
#: harness runs ``agent/permissions.py``. The ``[saleshandy-error]`` prefix keeps the module's
#: "every failure is a string with this prefix" contract for callers that sniff for it.
_ENROL_REFUSAL = (
    "[saleshandy-error] "
    + Refusal(
        what="I haven't loaded anyone.",
        why="loading people into a sequence only happens after you approve the exact list at the "
        "send-cards review, and this tool would skip that review and the checks behind it",
        next_step="approve the list at the review, and the engine loads it for you",
        alternative="load it yourself in the Saleshandy screen",
        cost="Nothing was loaded and nothing was spent.",
    ).render()
)


@mcp.tool()
async def update_sequence_settings(
    sequence_id: str,
    settings: list[dict],
    schedule_id: str = "",
) -> str:
    """Update a sequence's configuration (staging — does NOT send).

    Set CC / BCC, toggle open/click tracking, set an unsubscribe link/text or enable
    the one-click List-Unsubscribe header, switch text-only mode, or assign a schedule.
    **None of these settings send email** — sending stays gated on a human resuming the
    sequence in the Saleshandy UI.

    Args:
        sequence_id: The hashed sequence ID.
        settings: A list of ``{code, value}`` entries (see ``get_sequence_settings`` for
            codes). ALL values are STRINGS: ``"0"``/``"1"`` for toggles; a JSON-encoded
            ARRAY STRING for cc (code 8) and bcc (code 7), e.g. ``'["a@x.com"]'``; an
            HTML string containing ``{{link}}`` for unsubscribe-link (code 1).
        schedule_id: Optional hashed schedule ID to assign (top-level, not a code).

    Recipes: set CC → ``[{"code": 8, "value": '["you@work.com"]'}]``; BCC a CRM logging
    address → ``[{"code": 7, "value": '["12345@bcc.hubspot.com"]'}]``; enable one-click
    unsubscribe → ``[{"code": 13, "value": "1"}]``.

    NOTE: CC/BCC values are per-operator PII (a work email, a CRM address) — pass them at
    call time; never hardcode them into committed config.

    Returns a JSON string, or a ``[saleshandy-error] …`` string.
    """
    if not sequence_id.strip():
        return "[saleshandy-error] sequence_id is required."
    has_settings = isinstance(settings, list) and len(settings) > 0
    if not has_settings and not schedule_id.strip():
        return "[saleshandy-error] provide a non-empty `settings` list and/or a schedule_id."
    body: dict = {}
    if has_settings:
        body["settings"] = settings
    if schedule_id.strip():
        body["scheduleId"] = schedule_id.strip()
    return await transport._call(
        "PATCH", f"/sequences/{sequence_id.strip()}/settings", json_body=body
    )


# --- Staging tools (build only — a built sequence is inert until a human resumes it) - #


@mcp.tool()
async def create_sequence(
    title: str,
    email_account_ids: list[str] | None = None,
    schedule_id: str = "",
) -> str:
    """Create a new, INERT email sequence (staging — it cannot send).

    The created sequence is paused by construction; nothing goes out until a human
    resumes it in the Saleshandy UI (not possible from this wrapper by design). You may
    optionally attach sending mailboxes and a schedule at creation time.

    Args:
        title: Sequence title (1–255 chars).
        email_account_ids: Optional hashed email-account IDs to attach as senders
            (from ``list_email_accounts``).
        schedule_id: Optional hashed schedule ID to assign (from ``create_schedule``).

    Returns a JSON string ``{message, payload:{sequenceId, title, …}}`` — use
    ``sequenceId`` with the other staging tools. On failure returns a
    ``[saleshandy-error] …`` string.
    """
    if not title.strip():
        return "[saleshandy-error] title is required (1-255 chars)."
    body = _compact(
        {
            "title": title.strip(),
            "emailAccountIds": email_account_ids,
            "scheduleId": schedule_id,
        }
    )
    return await transport._call("POST", "/sequences", json_body=body)


@mcp.tool()
async def add_sequence_step(
    sequence_id: str,
    step_type: str,
    absolute_days: int,
    variants: list[dict],
    priority: str = "",
    assignee_id: str = "",
) -> str:
    """Add a step to a sequence (staging — does not send).

    Each step defines an action taken on a given day of the sequence. Sending stays
    gated on a human resuming the sequence.

    Args:
        sequence_id: The hashed sequence ID.
        step_type: One of "Email", "LinkedInConnectionRequest", "LinkedInMessage",
            "LinkedInInMail", "LinkedInViewProfile", "LinkedInPostInteraction",
            "Custom", "CallIntroduction", "CallDemo", "CallFollowUp", "CallReminder",
            "CallOther", "WhatsappMessage", "WhatsappVoiceMessage", "WhatsappVoiceCall".
        absolute_days: Day number in the sequence when this step runs (1–999).
        step_type: A friendly channel name (mapped to Saleshandy's integer code
            internally) — "Email", "LinkedInMessage", "CallFollowUp", etc.
        variants: Array with (usually) one variant object. An Email variant's
            ``payload`` carries ``{subject, content}`` — ``content`` is the HTML body
            (NOT ``body``); optional ``preheader``. For Call / LinkedInViewProfile /
            LinkedInPostInteraction use an empty ``payload`` of ``{}`` and put any note
            in a top-level ``taskNote`` on the variant (never inside ``payload``).
            ``payload`` is passed through verbatim.
        priority: Optional task priority — "Urgent", "High", "Normal", "Low".
        assignee_id: Optional user ID to assign non-email tasks to.

    Returns a JSON string with the created step, or a ``[saleshandy-error] …`` string.
    """
    if not sequence_id.strip():
        return "[saleshandy-error] sequence_id is required."
    if not step_type.strip():
        return "[saleshandy-error] step_type is required."
    if not isinstance(variants, list) or not variants:
        return "[saleshandy-error] `variants` must be a non-empty list of variant objects."
    type_code = _step_type_code(step_type)
    if type_code is None:
        return f"[saleshandy-error] unknown step_type {step_type!r}; use one of: {', '.join(_STEP_TYPE_CODES)}."
    body = {"type": type_code, "absoluteDays": absolute_days, "variants": variants}
    body.update(_compact({"priority": priority, "assigneeId": assignee_id}))
    return await transport._call("POST", f"/sequences/{sequence_id.strip()}/steps", json_body=body)


@mcp.tool()
async def add_step_variant(
    sequence_id: str,
    step_id: str,
    step_type: str,
    payload: dict,
    attachment_ids: list[str] | None = None,
    task_note: str = "",
    absolute_days: int | None = None,
    assignee_id: str = "",
    priority: str = "",
) -> str:
    """Add an A/B variant to an existing sequence step (staging — does not send).

    The variant's channel (``step_type``) must match the parent step. Max 26 variants
    per step.

    Args:
        sequence_id: The hashed sequence ID.
        step_id: The hashed step ID (from ``list_sequences`` / the step's step list).
        step_type: Channel — must match the parent step (same values as
            ``add_sequence_step``).
        payload: Per-channel content, passed through verbatim. Email: ``{subject,
            content}`` (``content`` = HTML body, optional ``preheader``). For Call /
            LinkedInViewProfile / LinkedInPostInteraction use ``{}``.
        attachment_ids: Optional hashed attachment IDs (Email variants only).
        task_note: Optional note for non-Email variants (≤3000 chars).
        absolute_days: Optional override of the step's day number (1–999).
        assignee_id: Optional override of the step assignee.
        priority: Optional "Urgent", "High", "Normal", or "Low".

    Returns a JSON string with the new variant ID, or a ``[saleshandy-error] …`` string.
    """
    if not sequence_id.strip() or not step_id.strip():
        return "[saleshandy-error] sequence_id and step_id are required."
    if not step_type.strip():
        return "[saleshandy-error] step_type is required."
    type_code = _step_type_code(step_type)
    if type_code is None:
        return f"[saleshandy-error] unknown step_type {step_type!r}; use one of: {', '.join(_STEP_TYPE_CODES)}."
    body: dict = {"type": type_code, "payload": payload if payload is not None else {}}
    body.update(
        _compact(
            {
                "attachmentIds": attachment_ids,
                "taskNote": task_note,
                "absoluteDays": absolute_days,
                "assigneeId": assignee_id,
                "priority": priority,
            }
        )
    )
    return await transport._call(
        "POST",
        f"/sequences/{sequence_id.strip()}/steps/{step_id.strip()}/variants",
        json_body=body,
    )


@mcp.tool()
async def create_schedule(
    name: str,
    timezone: str,
    time_slots: list[dict],
    is_default: bool = False,
) -> str:
    """Create a reusable sending schedule (staging — a schedule alone sends nothing).

    Args:
        name: Human-readable label (e.g. "Weekdays 9-5 EST").
        timezone: IANA timezone identifier (e.g. "America/New_York", "Asia/Kolkata",
            "UTC").
        time_slots: Exactly 7 entries, one per day-of-week (0=Sunday … 6=Saturday).
            Each entry is ``{day, slots}`` where ``slots`` is a list of active windows,
            each ``{start:{hour,minute}, end:{hour,minute}}``; use ``slots: []`` for
            inactive days. Passed through verbatim.
        is_default: If true, mark this as the account's default schedule.

    Returns a JSON string ``{message, payload:{id, name, timezone, …}}`` — use ``id``
    as ``schedule_id`` for ``create_sequence``. On failure returns a
    ``[saleshandy-error] …`` string.
    """
    if not name.strip():
        return "[saleshandy-error] name is required."
    if not timezone.strip():
        return "[saleshandy-error] timezone is required (IANA identifier)."
    if not isinstance(time_slots, list) or len(time_slots) != 7:
        return "[saleshandy-error] time_slots must be exactly 7 entries (one per day-of-week)."
    body: dict = {"name": name.strip(), "timezone": timezone.strip(), "timeSlots": time_slots}
    if is_default:
        body["isDefault"] = True
    return await transport._call("POST", "/schedules", json_body=body)


@mcp.tool()
async def add_email_accounts_to_sequence(sequence_id: str, email_account_ids: list[str]) -> str:
    """Attach sending mailboxes to a sequence (staging — attaching sends nothing).

    Args:
        sequence_id: The hashed sequence ID.
        email_account_ids: Hashed email-account IDs to attach (from
            ``list_email_accounts``). Must be active and not already attached.

    Returns a JSON string with the API's confirmation message, or a
    ``[saleshandy-error] …`` string.
    """
    if not sequence_id.strip():
        return "[saleshandy-error] sequence_id is required."
    if not isinstance(email_account_ids, list) or not email_account_ids:
        return "[saleshandy-error] `email_account_ids` must be a non-empty list of account IDs."
    return await transport._call(
        "POST",
        f"/sequences/{sequence_id.strip()}/email-accounts/add",
        json_body={"emailAccountIds": email_account_ids},
    )


# --- Enrollment request logic (shared by the MCP tool and the Python-only dispatcher) ----- #
#
# CRITICAL: these two request functions are the actual PII egress. The @mcp.tool() wrappers
# further down REFUSE ALWAYS (A4, 2026-10-02), so nothing an agent can call reaches them. The
# ONLY caller that may reach a Saleshandy enrollment endpoint is agent/email_dispatch.py's
# dispatch_approved_enrollment(), which imports _add_leads_to_sequence_request/
# _import_prospects_to_sequence_request directly and supplies an explicit api_key — never
# through the MCP/tool-call surface, so the brain never initiates this call under any
# circumstance. tests/agent/test_saleshandy_enrol_refusal.py pins both halves.


async def _add_leads_to_sequence_request(
    api_key: str,
    lead_ids: list[int],
    sequence_id: str,
    step_id: str,
    tag_ids: list[str] | None = None,
    new_tags: list[str] | None = None,
) -> str:
    """Enroll Saleshandy Lead Finder leads into a sequence step (staging — does not send).

    Enrolling leads into a sequence does not itself send anything: the sequence must
    still be resumed by a human before any email goes out. Use
    ``_import_prospects_to_sequence_request`` instead when enrolling raw email
    prospects (not Lead Finder lead IDs).

    Args:
        api_key: Saleshandy API key, resolved by the caller (never read from env here).
        lead_ids: Saleshandy Lead Finder lead IDs (numeric). Max 10000 per call.
        sequence_id: The hashed destination sequence ID (from ``list_sequences``).
        step_id: The hashed step ID to enroll the leads into (from the sequence's
            step list).
        tag_ids: Optional hashed IDs of existing tags to assign.
        new_tags: Optional names of new tags to create and assign.

    Returns a JSON string with the enrollment result, or a ``[saleshandy-error] …``
    string.
    """
    if not sequence_id.strip() or not step_id.strip():
        return "[saleshandy-error] sequence_id and step_id are required."
    if not isinstance(lead_ids, list) or not lead_ids:
        return "[saleshandy-error] `lead_ids` must be a non-empty list of Lead Finder lead IDs."
    body = _compact(
        {
            "leadIds": lead_ids,
            "sequenceId": sequence_id.strip(),
            "stepId": step_id.strip(),
            "tagIds": tag_ids,
            "newTags": new_tags,
        }
    )
    # Path and body match the public API reference (read 2026-12-24). NOT exercised live: a
    # call enrolls real people, so the first approved enrollment is its live test.
    return await transport._call(
        "POST", "/leads/bulk-actions/add-to-sequence", json_body=body, api_key=api_key
    )


async def _import_prospects_to_sequence_request(
    api_key: str,
    prospect_list: list[dict],
    step_id: str = "",
    verify_prospects: bool = False,
    conflict_action: str = "",
) -> str:
    """Import raw email prospects and enroll them at a sequence step (staging — no send).

    The prospect-import counterpart to ``_add_leads_to_sequence_request`` (which needs
    Lead Finder lead IDs): use this to enroll prospects already held as email records.
    Importing does not send — the sequence stays gated on a human resume.

    Args:
        api_key: Saleshandy API key, resolved by the caller (never read from env here).
        prospect_list: Prospects in the documented import shape — each one a
            ``{"fields": [{"id": <field id>, "value": …}, …]}`` — passed through verbatim.
            ``agent.email_dispatch`` builds these from approved rows keyed by field label.
        step_id: Optional step to enroll the imported prospects into.
        verify_prospects: If true, run Saleshandy email verification on import.
        conflict_action: How to handle prospects that already exist (per the API's
            conflict-action values).

    Returns a JSON string ``{message, payload: [{email, status}]}``, or a
    ``[saleshandy-error] …`` string. A 201 does not mean anyone was added: ``status`` is a code
    per person, judged by ``agent.enroll_intents.classify_provider_result``.
    """
    if not isinstance(prospect_list, list) or not prospect_list:
        return "[saleshandy-error] `prospect_list` must be a non-empty list of prospect objects."
    body: dict = {"prospectList": prospect_list}
    body.update(_compact({"stepId": step_id, "conflictAction": conflict_action}))
    if verify_prospects:
        body["verifyProspects"] = True
    # Shape from the public API reference (re-read 2026-12-24). It types stepId as a number but
    # its own example sends the hashed id, which is what we send. NOT exercised live here.
    return await transport._call("POST", "/prospects/import", json_body=body, api_key=api_key)


# --- Pre-enrollment read-back (Python-only, never MCP tools) --------------------- #
# agent.email_dispatch reads the paused sequence back before enrolling anyone, so the
# approved copy is the copy in Saleshandy (client issue #244). All three reads below were
# VERIFIED LIVE 2026-12-24 (paths and response shapes).


async def _list_sequences_page_request(api_key: str, page: int, page_size: int) -> str:
    """One page of ``GET /sequences``: ``{payload: [{id, title, steps: [{id, name}]}]}``."""
    params = {"page": page, "pageSize": page_size}
    return await transport._call("GET", "/sequences", params=params, api_key=api_key)


async def _get_step_variants_request(api_key: str, sequence_id: str, step_id: str) -> str:
    """``GET /sequences/{sequenceId}/steps/{stepId}``: the step's variants, documented as a
    bare array of ``{id, payload: {subject, content, preheader, …}, status, type}``."""
    path = f"/sequences/{quote(sequence_id, safe='')}/steps/{quote(step_id, safe='')}"
    return await transport._call("GET", path, api_key=api_key)


async def _list_fields_request(api_key: str) -> str:
    """``GET /fields?systemFields=true``: every prospect field's ``id`` and ``label``,
    system (First Name, Email…) and custom (e.g. Why Now)."""
    return await transport._call("GET", "/fields", params={"systemFields": "true"}, api_key=api_key)


@mcp.tool()
async def add_leads_to_sequence(
    lead_ids: list[int],
    sequence_id: str,
    step_id: str,
    tag_ids: list[str] | None = None,
    new_tags: list[str] | None = None,
) -> str:
    """REFUSES ALWAYS. Loading people into a sequence is not something an agent does.

    People are loaded only after the operator approves the exact list at the send-cards
    review; the engine's own dispatcher (``agent.email_dispatch``) then makes the call. This
    tool stays registered only so an agent that tries it gets that explanation instead of
    "unknown tool". It never reaches Saleshandy, with or without a key configured.
    """
    return _ENROL_REFUSAL


@mcp.tool()
async def import_prospects_to_sequence(
    prospect_list: list[dict],
    step_id: str = "",
    verify_prospects: bool = False,
    conflict_action: str = "",
) -> str:
    """REFUSES ALWAYS. Loading people into a sequence is not something an agent does.

    People are loaded only after the operator approves the exact list at the send-cards
    review; the engine's own dispatcher (``agent.email_dispatch``) then makes the call. This
    tool stays registered only so an agent that tries it gets that explanation instead of
    "unknown tool". It never reaches Saleshandy, with or without a key configured.
    """
    return _ENROL_REFUSAL
