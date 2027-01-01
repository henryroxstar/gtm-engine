"""Smartlead's route allowlist and deny list, as data. ``smartlead.py`` builds ``ALLOWED_ROUTES`` and
``DENIED_ROUTES`` from these specs; the tests read the specs to instantiate concrete paths.

**Reading the lists.** ``ALLOWED_SPECS`` holds only routes the adapter actually calls. ``DENIED_SPECS`` holds
every Smartlead route found in the API reference (``api.smartlead.ai`` llms-full, read 2026-10-30) and the
help centre that could: start/pause/stop/archive a campaign, resume a paused lead, send/reply/forward/test
email, remove or alter anything on the block list, unsubscribe a lead from every campaign, delete a
campaign/lead/mailbox, push leads into a campaign or subsequence, change mailboxes' connection or warmup,
mint or rotate API keys, and mutate webhooks. A route is in exactly one list.

**Why every method.** The docs disagree on the verb for several writes (the status write is POST in the
reference and PATCH in the help centre and ``llms.txt``), so a state-changing path is denied for ALL methods
rather than for the one the docs happen to name this week.

**Why nothing denies ``POST /campaigns/{id}``.** ``{id}`` matches any one path segment, and ``create`` is one
(``POST /campaigns/create`` is allowed). No such route exists in the API, so there is nothing to deny; an
unlisted route is refused by the allowlist anyway.
"""

from __future__ import annotations

from agent.mcp.sequencer.adapter import Route, route

_ALL = ("GET", "POST", "PUT", "PATCH", "DELETE")
_WRITES = ("POST", "PUT", "PATCH", "DELETE")

ALLOWED_SPECS: tuple[tuple[str, str], ...] = (
    ("POST", "/campaigns/create"),
    ("GET", "/campaigns"),
    ("GET", "/campaigns/{id}"),
    ("POST", "/campaigns/{id}/sequences"),
    ("GET", "/campaigns/{id}/sequences"),
    ("POST", "/campaigns/{id}/schedule"),
    ("POST", "/campaigns/{id}/settings"),
    ("POST", "/campaigns/{id}/email-accounts"),
    ("GET", "/campaigns/{id}/email-accounts"),
    ("POST", "/campaigns/{id}/leads"),  # the gated enrol; only Python reaches it
    ("GET", "/campaigns/{id}/analytics"),
    ("GET", "/campaigns/{id}/statistics"),
    ("GET", "/email-accounts"),
    ("GET", "/leads/get-domain-block-list"),
    ("POST", "/leads/add-domain-block-list"),  # the gated DNC add; only Python reaches it
    ("POST", "/master-inbox/inbox-replies"),  # a read, though it is a POST
    ("GET", "/master-inbox/{id}"),
    ("GET", "/leads/fetch-categories"),
    # The ONE webhook route: an account-level ("user" association) create, gated, never retried. Smartlead
    # documents no account-level LIST (only a per-campaign one, which this adapter never uses because a
    # hook per campaign is exactly what the planner avoids), so hooks are tracked by the ledger alone.
    ("POST", "/webhook/create"),
)


def _spec(methods: tuple[str, ...], *patterns: str) -> list[tuple[str, str]]:
    return [(m, p) for p in patterns for m in methods]


DENIED_SPECS: tuple[tuple[str, str], ...] = tuple(
    # -- start / pause / stop / archive / delete a campaign (status verb is POST or PATCH by page) ---------
    _spec(_ALL, "/campaigns/{id}/status")
    + _spec(("PUT", "PATCH", "DELETE"), "/campaigns/{id}")
    + _spec(("POST",), "/campaigns/{id}/duplicate")
    + _spec(_ALL, "/campaigns/{id}/reallocate-mailboxes")
    + _spec(("PUT", "PATCH", "DELETE"), "/campaigns/{id}/email-accounts")
    + _spec(("POST",), "/campaigns/create-subsequence")
    + _spec(("POST",), "/campaigns/update-lead-email-account")
    + _spec(("POST",), "/campaigns/assign-client")
    # -- lead-level reversals and writes: resume, per-campaign unsubscribe, delete, category, filter ------
    + _spec(("PUT", "PATCH", "DELETE"), "/campaigns/{id}/leads")
    + _spec(_ALL, "/campaigns/{id}/leads/{id2}")
    + _spec(
        _ALL,
        "/campaigns/{id}/leads/{id2}/pause",
        "/campaigns/{id}/leads/{id2}/resume",
        "/campaigns/{id}/leads/{id2}/unsubscribe",
        "/campaigns/{id}/leads/{id2}/category",
        "/campaigns/{id}/leads/{id2}/manual-complete",
    )
    + _spec(_ALL, "/leads/{id}/unsubscribe")  # global, irreversible
    + _spec(_ALL, "/leads/push-to-campaign", "/leads/leads/push-between-lists")
    + _spec(_WRITES, "/lead-list", "/lead-list/{id}", "/lead-list/{id}/import")
    + _spec(_WRITES, "/lead-list/assign-tags", "/leads/categories", "/leads/categories/{id}")
    # -- reply / forward / send a message to a prospect ----------------------------------------------------
    + _spec(
        _ALL,
        "/campaigns/{id}/reply-email-thread",
        "/campaigns/{id}/forward-email",
        "/campaigns/{id}/send-test-email",
        "/send-email/initiate",
    )
    + _spec(_ALL, "/master-inbox/push-to-subsequence", "/master-inbox/resume-lead")
    + _spec(_ALL, "/master-inbox/update-category", "/master-inbox/block-domains")
    + _spec(_WRITES, "/master-inbox/untracked-replies/associate-to-lead")
    # -- the block list: nothing leaves it, and there is exactly one way in (the gated route) -------------
    + _spec(_ALL, "/leads/delete-domain-block-list", "/leads/block-list")
    + _spec(("POST", "PUT", "PATCH", "DELETE"), "/leads/get-domain-block-list")
    + _spec(("PUT", "PATCH", "DELETE"), "/leads/add-domain-block-list")
    # -- mailboxes: connect, reconnect, suspend, warmup, one-time-password, bulk config -------------------
    + _spec(
        _ALL,
        "/email-accounts/save",
        "/email-accounts/save-oauth",
        "/email-accounts/reconnect-failed-email-accounts",
        "/email-accounts/bulk-update-email-account-config",
        "/email-accounts/tag-mapping",
        "/email-accounts/tag-manager",
        "/email-accounts/tag-list",
    )
    + _spec(_WRITES, "/email-accounts/{id}")
    + _spec(_ALL, "/email-accounts/suspend/{id}", "/email-accounts/unsuspend/{id}")
    + _spec(
        _ALL,
        "/email-accounts/{id}/warmup",
        "/email-accounts/{id}/send-otp-email",
        "/email-accounts/{id}/verify-otp",
    )
    # -- api keys, clients and the workspace itself ---------------------------------------------------------
    + _spec(
        _ALL,
        "/client/api-key",
        "/client/api-key/{id}",
        "/client/api-key/reset/{id}",
        "/client/save",
        "/client/{id}/code-integrations",
    )
    + _spec(_WRITES, "/client", "/client/{id}")
    # -- webhooks: update, delete, retrigger stay denied; ONLY the account-level create is allowed --------
    # A hook the vendor stops is turned back on by a person in Smartlead's UI. `/webhook/{id}` is denied
    # for PUT, PATCH and DELETE only: `{id}` matches any one segment, `create` is one, and a POST deny on
    # it would refuse the allowed create. No such POST route exists in the API, so nothing is lost.
    + _spec(
        _WRITES,
        "/webhook/delete",
        "/webhook/update/{id}",
        "/webhooks",
        "/webhooks/{id}",
        "/campaigns/{id}/webhooks",
        "/campaigns/{id}/webhooks/{id2}",
    )
    + _spec(("PUT", "PATCH", "DELETE"), "/webhook/{id}")
)

ALLOWED_ROUTES: tuple[Route, ...] = tuple(route(m, p) for m, p in ALLOWED_SPECS)
DENIED_ROUTES: tuple[Route, ...] = tuple(route(m, p) for m, p in DENIED_SPECS)


def concrete(pattern: str) -> str:
    """A concrete, valid-looking path for a spec: ``{id}`` -> ``123``, ``{id2}`` -> ``456``."""
    return pattern.replace("{id2}", "456").replace("{id}", "123")
