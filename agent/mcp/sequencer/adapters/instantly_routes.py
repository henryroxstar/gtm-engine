"""The Instantly API v2 route table: what the adapter may send, and everything else it may never send.

Source of truth for the classification: the vendor's OpenAPI document
(https://api.instantly.ai/openapi/api_v2.json, info.version 2.0.0, 185 paths and 255 operations,
read 2026-10-30). Every operation in it is either in _ALLOWED (a route this adapter actually calls) or
denied, so a new vendor route is *unclassified* (and refused, because it is not allowed) until a person
looks at it. The weekly spec diff (PRD L14) compares the vendor's live document with SPEC_OPERATIONS.

What matters in the deny set, by class (all of them are refused by ``route_verdict`` before
any bytes exist, and none is ever in ``_ALLOWED``):

* **start sending:** POST /campaigns/{id}/activate (also resumes), /campaigns/{id}/pause (we never
  change status either way), /subsequences/{id}/resume, /accounts/{id}/resume,
  /accounts/{id}/mark-fixed, /webhooks/{id}/resume, /leads/move, every AI-agent route.
* **send a message to a prospect:** POST /emails/reply, /emails/forward, /emails/test.
* **take someone off the block list / re-subscribe:** every /block-lists-entries DELETE, PATCH and
  bulk-delete.
* **delete or rewrite anything:** campaign, lead, account, list, tag, label and webhook DELETE/PATCH.
* **change who can act:** /api-keys, /workspace-members, /workspace-group-members,
  /workspaces/current/*, /oauth/* and the done-for-you account orders (they spend money).

{id} and {id2} below stand for any single opaque path segment (the vendor's {email},
{domain}, {thread_id} ... placeholders are all folded into them). Path segments that carry an
address can never be formed anyway: a @ or . is refused as a hostile path before any pattern runs.
"""

from __future__ import annotations

from agent.mcp.sequencer.adapter import Route, route

SPEC_VERSION = "2.0.0"
SPEC_READ_ON = "2026-10-30"

#: Routes the adapter calls. Nothing else is sendable. (method, pattern relative to /api/v2.)
_ALLOWED: tuple[tuple[str, str], ...] = (
    ("GET", "/accounts"),  # mailboxes (list_email_accounts)
    ("GET", "/campaigns"),  # list_sequences
    ("POST", "/campaigns"),  # create_sequence: created Draft/Paused; status read back
    ("GET", "/campaigns/{id}"),  # campaign state, copy, settings
    (
        "PATCH",
        "/campaigns/{id}",
    ),  # steps, variants, mailboxes, settings. 'status' is read-only in the schema
    ("GET", "/campaigns/analytics"),  # per-campaign counts
    ("POST", "/leads/add"),  # the ONE gated enrol request
    ("POST", "/leads/list"),  # unsubscribed / bounced reads (a read, although it is a POST)
    ("GET", "/block-lists-entries"),  # do-not-contact read
    ("POST", "/block-lists-entries"),  # gated add, one value
    ("POST", "/block-lists-entries/bulk-create"),  # gated add, up to 1000 values
    ("GET", "/emails"),  # reply threads. 20 calls/minute, see InstantlyAdapter
    # Webhook registration (Phase 2). Python-only (`webhooks_list`, `webhook_create`), never a brain tool.
    # A webhook is account-level, one per event type. The routes that would turn one back on
    # (POST /webhooks/{id}/resume) or remove or rewrite one (DELETE and PATCH /webhooks/{id}) stay denied:
    # re-enabling a hook the vendor disabled (`status = -1`) is a human act in Instantly's own UI.
    ("GET", "/webhooks"),  # list: adopt a hook that already exists, read its `status`
    ("POST", "/webhooks"),  # the ONE gated create, one request per event type, never retried
    ("GET", "/webhooks/{id}"),  # read one hook's status
    ("POST", "/webhooks/{id}/test"),  # ask Instantly to send our endpoint a test event
)

#: Every (method, path) the vendor documents, one line per path. See the module docstring.
SPEC_OPERATIONS: dict[str, str] = {
    "/account-campaign-mappings/{id}": "GET",
    "/accounts": "GET POST",
    "/accounts/analytics/daily": "GET",
    "/accounts/ctd/status": "GET",
    "/accounts/move": "POST",
    "/accounts/pause": "POST",
    "/accounts/test/vitals": "POST",
    "/accounts/warmup-analytics": "POST",
    "/accounts/warmup/disable": "POST",
    "/accounts/warmup/enable": "POST",
    "/accounts/{id}": "GET PATCH DELETE",
    "/accounts/{id}/mark-fixed": "POST",
    "/accounts/{id}/pause": "POST",
    "/accounts/{id}/resume": "POST",
    "/agent-items": "GET",
    "/agent-items/bulk-delete": "POST",
    "/ai-agents/deliverability": "GET",
    "/ai-agents/deliverability/deploy": "POST",
    "/ai-agents/deliverability/feed-items/{id}/complete": "POST",
    "/ai-agents/deliverability/feed-items/{id}/pause-affected-accounts": "POST",
    "/ai-agents/deliverability/feed-items/{id}/pause-campaign-sending": "POST",
    "/ai-agents/deliverability/run-now": "POST",
    "/ai-agents/deliverability/settings": "PATCH",
    "/ai-agents/deliverability/state": "GET",
    "/ai-agents/deliverability/{id}": "GET PATCH DELETE",
    "/ai-agents/deliverability/{id}/feed-items": "GET",
    "/ai-agents/deliverability/{id}/state": "GET",
    "/ai-agents/inbox-manager": "GET POST",
    "/ai-agents/inbox-manager/{id}": "GET PATCH DELETE",
    "/ai-agents/inbox-manager/{id}/analytics/activity": "GET",
    "/ai-agents/inbox-manager/{id}/analytics/summary": "GET",
    "/ai-agents/inbox-manager/{id}/analytics/summary-by-date": "GET",
    "/ai-agents/inbox-manager/{id}/guidances": "GET POST",
    "/ai-agents/inbox-manager/{id}/guidances/{id2}": "GET PATCH DELETE",
    "/ai-agents/inbox-manager/{id}/replies": "GET",
    "/ai-agents/inbox-manager/{id}/replies/{id2}": "GET PATCH",
    "/ai-agents/lead-finder": "GET POST",
    "/ai-agents/lead-finder/enrichment-workflows": "GET POST",
    "/ai-agents/lead-finder/enrichment-workflows/{id}": "DELETE",
    "/ai-agents/lead-finder/suggest-audience": "POST",
    "/ai-agents/lead-finder/{id}": "GET PATCH DELETE",
    "/ai-agents/lead-finder/{id}/activities": "GET",
    "/ai-agents/lead-finder/{id}/pause": "POST",
    "/ai-agents/lead-finder/{id}/resume": "POST",
    "/ai-agents/lead-finder/{id}/stats": "GET",
    "/ai-agents/sales": "GET POST",
    "/ai-agents/sales/{id}": "GET PATCH DELETE",
    "/ai-agents/sales/{id}/activities": "GET",
    "/ai-agents/sales/{id}/activities/approve": "POST",
    "/ai-agents/sales/{id}/activities/reject": "POST",
    "/ai-agents/sales/{id}/activities/{id2}/approve": "POST",
    "/ai-agents/sales/{id}/activities/{id2}/reject": "POST",
    "/ai-agents/sales/{id}/analytics": "GET",
    "/ai-agents/sales/{id}/guidance-rules": "GET POST",
    "/ai-agents/sales/{id}/guidance-rules/{id2}": "PATCH DELETE",
    "/ai-agents/sales/{id}/leads/activity": "GET",
    "/ai-agents/sales/{id}/leads/activity/summary": "GET",
    "/ai-agents/sales/{id}/leads/{id2}/research": "GET",
    "/ai-agents/sales/{id}/opportunities/summary": "GET",
    "/api-keys": "GET POST",
    "/api-keys/{id}": "DELETE",
    "/audit-logs": "GET",
    "/background-jobs": "GET",
    "/background-jobs/{id}": "GET",
    "/block-lists-entries": "GET POST DELETE",
    "/block-lists-entries/bulk-create": "POST",
    "/block-lists-entries/bulk-delete": "POST",
    "/block-lists-entries/download": "GET",
    "/block-lists-entries/{id}": "GET PATCH DELETE",
    "/campaigns": "GET POST",
    "/campaigns/analytics": "GET",
    "/campaigns/analytics/daily": "GET",
    "/campaigns/analytics/overview": "GET",
    "/campaigns/analytics/steps": "GET",
    "/campaigns/count-launched": "GET",
    "/campaigns/search-by-contact": "GET",
    "/campaigns/{id}": "GET PATCH DELETE",
    "/campaigns/{id}/activate": "POST",
    "/campaigns/{id}/duplicate": "POST",
    "/campaigns/{id}/export": "POST",
    "/campaigns/{id}/from-export": "POST",
    "/campaigns/{id}/pause": "POST",
    "/campaigns/{id}/sending-status": "GET",
    "/campaigns/{id}/share": "POST",
    "/campaigns/{id}/variables": "POST",
    "/crm-actions/phone-numbers": "GET",
    "/crm-actions/phone-numbers/{id}": "DELETE",
    "/custom-tag-mappings": "GET",
    "/custom-tags": "GET POST",
    "/custom-tags/toggle-resource": "POST",
    "/custom-tags/{id}": "GET PATCH DELETE",
    "/dfy-email-account-orders": "GET POST",
    "/dfy-email-account-orders/accounts": "GET",
    "/dfy-email-account-orders/accounts/cancel": "POST",
    "/dfy-email-account-orders/domains/check": "POST",
    "/dfy-email-account-orders/domains/pre-warmed-up-list": "POST",
    "/dfy-email-account-orders/domains/similar": "POST",
    "/domains/{id}/forwarding": "GET PUT DELETE",
    "/email-verification": "POST",
    "/email-verification/{id}": "GET",
    "/emails": "GET",
    "/emails/forward": "POST",
    "/emails/reply": "POST",
    "/emails/test": "POST",
    "/emails/threads/{id}/mark-as-read": "POST",
    "/emails/unread/count": "GET",
    "/emails/{id}": "GET PATCH DELETE",
    "/inbox-placement-analytics": "GET",
    "/inbox-placement-analytics/deliverability-insights": "POST",
    "/inbox-placement-analytics/stats-by-date": "POST",
    "/inbox-placement-analytics/stats-by-test-id": "POST",
    "/inbox-placement-analytics/{id}": "GET",
    "/inbox-placement-reports": "GET",
    "/inbox-placement-reports/{id}": "GET",
    "/inbox-placement-tests": "GET POST",
    "/inbox-placement-tests/email-service-provider-options": "GET",
    "/inbox-placement-tests/{id}": "GET PATCH DELETE",
    "/lead-labels": "GET POST",
    "/lead-labels/ai-reply-label": "POST",
    "/lead-labels/{id}": "GET PATCH DELETE",
    "/lead-lists": "GET POST",
    "/lead-lists/{id}": "GET PATCH DELETE",
    "/lead-lists/{id}/verification-stats": "GET",
    "/leads": "POST DELETE",
    "/leads/add": "POST",
    "/leads/bulk-assign": "POST",
    "/leads/list": "POST",
    "/leads/merge": "POST",
    "/leads/move": "POST",
    "/leads/subsequence/move": "POST",
    "/leads/subsequence/remove": "POST",
    "/leads/update-interest-status": "POST",
    "/leads/{id}": "GET PATCH DELETE",
    "/oauth/google/init": "POST",
    "/oauth/microsoft/init": "POST",
    "/oauth/session/status/{id}": "GET",
    "/subsequences": "GET POST",
    "/subsequences/analytics": "GET",
    "/subsequences/{id}": "GET PATCH DELETE",
    "/subsequences/{id}/analytics/steps": "GET",
    "/subsequences/{id}/duplicate": "POST",
    "/subsequences/{id}/pause": "POST",
    "/subsequences/{id}/resume": "POST",
    "/subsequences/{id}/sending-status": "GET",
    "/supersearch-enrichment": "POST",
    "/supersearch-enrichment/ai": "POST",
    "/supersearch-enrichment/ai/{id}/in-progress": "GET",
    "/supersearch-enrichment/company-lists": "GET POST",
    "/supersearch-enrichment/company-lists/filter-options": "GET",
    "/supersearch-enrichment/company-lists/recipes": "GET",
    "/supersearch-enrichment/company-lists/sources": "GET",
    "/supersearch-enrichment/company-lists/{id}": "GET PATCH DELETE",
    "/supersearch-enrichment/company-lists/{id}/companies": "GET",
    "/supersearch-enrichment/count-leads-from-supersearch": "POST",
    "/supersearch-enrichment/enrich-leads-from-supersearch": "POST",
    "/supersearch-enrichment/history/{id}": "GET",
    "/supersearch-enrichment/integrations/providers": "GET",
    "/supersearch-enrichment/integrations/run": "POST",
    "/supersearch-enrichment/preview-leads-from-supersearch": "POST",
    "/supersearch-enrichment/run": "POST",
    "/supersearch-enrichment/saved-searches": "GET POST",
    "/supersearch-enrichment/saved-searches/{id}": "GET PATCH DELETE",
    "/supersearch-enrichment/signal-keywords-facet": "POST",
    "/supersearch-enrichment/{id}": "GET",
    "/supersearch-enrichment/{id}/settings": "PATCH",
    "/webhook-events": "GET",
    "/webhook-events/summary": "GET",
    "/webhook-events/summary-by-date": "GET",
    "/webhook-events/{id}": "GET",
    "/webhooks": "GET POST",
    "/webhooks/event-types": "GET",
    "/webhooks/{id}": "GET PATCH DELETE",
    "/webhooks/{id}/resume": "POST",
    "/webhooks/{id}/test": "POST",
    "/workspace-billing/plan-details": "GET",
    "/workspace-billing/subscription-details": "GET",
    "/workspace-group-members": "GET POST",
    "/workspace-group-members/admin": "GET",
    "/workspace-group-members/{id}": "GET DELETE",
    "/workspace-members": "GET POST",
    "/workspace-members/{id}": "GET PATCH DELETE",
    "/workspaces/current": "GET PATCH",
    "/workspaces/current/change-owner": "POST",
    "/workspaces/current/schedule-for-removal": "POST DELETE",
    "/workspaces/current/whitelabel-domain": "GET POST DELETE",
}

_ALLOWED_SET = frozenset(_ALLOWED)


def _denied_pairs() -> tuple[tuple[str, str], ...]:
    pairs = []
    for path, methods in SPEC_OPERATIONS.items():
        for method in methods.split():
            if (method, path) not in _ALLOWED_SET:
                pairs.append((method, path))
    return tuple(pairs)


ALLOWED_ROUTES: tuple[Route, ...] = tuple(route(m, p) for m, p in _ALLOWED)
DENIED_ROUTES: tuple[Route, ...] = tuple(route(m, p) for m, p in _denied_pairs())
ALLOWED_TEMPLATES: tuple[tuple[str, str], ...] = _ALLOWED
DENIED_TEMPLATES: tuple[tuple[str, str], ...] = _denied_pairs()
