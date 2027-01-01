"""U11 — the sequencer deny list, probed as a matrix against one HARDCODED expectation.

The oracle below is typed out by hand and imports nothing from `agent.permissions` or
`gtm_core.sequencer_vocab`: a test that derived its expected set from the code under test could not
fail when the code lost a verb. Each verb is probed on three connector shapes (uncategorised, bound
to `~~email_sequencer`, an opaque UUID server segment like a hosted connector) under three contexts
(none, `email_context`, `dnc_context`).

The 2026-10-30 regression row: with `~~email_sequencer` bound, `remove_dnc_items`, `delete_dnc_item`
and `reply_to_email` used to flip from deny to allow, and `start_campaign` / `call_api` /
`add_lead_to_campaign` were allowed even on an uncategorised connector.
"""

from __future__ import annotations

import contextlib

import pytest

from agent.permissions import classify_tool, dnc_context, email_context

# Denied in EVERY context on EVERY connector shape. No context admits any of these.
ALWAYS_DENIED = [
    # send-state
    "activate_sequence",
    "resume_campaign",
    "update_sequence_status",
    "update_campaign_status",
    "start_campaign",
    "launch_campaign",
    # enrol family — the brain never calls these; the dispatcher uses HTTP helpers, not a tool
    "add_lead_to_campaign",
    "add_leads_to_campaign",
    "create_lead",
    "create_lead_in_campaign",
    "review_leads",
    "import_prospects_to_sequence_step",
    # DNC removal
    "remove_dnc_items",
    "delete_dnc_item",
    "delete_dnc_list",
    "remove_dnc_entry",
    "resubscribe_lead",
    # reply send
    "reply_to_email",
    "send_reply",
    "forward_email",
    # generic vendor passthrough
    "call_api",
    # a vendor's own wording for the do-not-contact list (found by the independent review)
    "delete_blocklist_entry",
    "remove_from_blocklist",
    "delete_block_list_entry",
    "remove_block_list_entries",
    "delete_unsubscribe",
    "remove_unsubscribe_entry",
    "clear_unsubscribed_list",
    "purge_suppression_list",
    # bare and re-cased spellings, and a vendor name in front
    "activate",
    "resume",
    "Activate_Campaign",
    "ACTIVATE_SEQUENCE",
    "add_lead",
    "add_leads",
    "import_leads",
    "upload_leads",
    "enable_campaign",
    "instantly_activate_campaign",
    "smartlead_update_campaign_status",
    "lemlist-start-campaign",
]

# Admitted only inside their own context (and never inside the other).
EMAIL_ONLY = ["add_leads_to_sequence", "import_prospects_to_sequence"]
DNC_ONLY = ["add_dnc_items", "create_dnc_list"]

# Reads and staging must stay open or the sequence node cannot do its job.
ALWAYS_ALLOWED = [
    "list_sequences",
    "get_sequence_stats",
    "create_sequence",
    "add_sequence_step",
    "list_email_accounts",
    # reading the do-not-contact list must stay open: the engine obeys it
    "get_blocklist_entries",
    "list_unsubscribes",
    "get_dnc_items",
    "list_dnc_lists",
]

CONTEXTS = {
    "none": contextlib.nullcontext,
    "email": email_context,
    "dnc": dnc_context,
}

SERVERS = {
    "uncategorised": "plain",
    "categorised": "bound",
    "opaque_uuid": "524103cb-db89-425f-a73c-e7fd3e8b336a",
}


@pytest.fixture(autouse=True)
def _bind_category(monkeypatch):
    monkeypatch.setattr(
        "gtm_core.mcp_categories.get_category_for_connector",
        lambda name, config=None: "~~email_sequencer" if name == "bound" else None,
    )


def _probe(server: str, leaf: str, ctx: str) -> str:
    with CONTEXTS[ctx]():
        return classify_tool(f"mcp__{server}__{leaf}", {})


@pytest.mark.parametrize("ctx", CONTEXTS)
@pytest.mark.parametrize("shape", SERVERS)
@pytest.mark.parametrize("leaf", ALWAYS_DENIED)
def test_denied_verbs_are_denied_everywhere(leaf, shape, ctx):
    assert _probe(SERVERS[shape], leaf, ctx) == "deny"


@pytest.mark.parametrize("shape", SERVERS)
@pytest.mark.parametrize("leaf", EMAIL_ONLY)
def test_enroll_verbs_open_only_in_email_context(leaf, shape):
    assert _probe(SERVERS[shape], leaf, "none") == "deny"
    assert _probe(SERVERS[shape], leaf, "dnc") == "deny"
    assert _probe(SERVERS[shape], leaf, "email") == "allow"


@pytest.mark.parametrize("shape", SERVERS)
@pytest.mark.parametrize("leaf", DNC_ONLY)
def test_dnc_add_verbs_open_only_in_dnc_context(leaf, shape):
    assert _probe(SERVERS[shape], leaf, "none") == "deny"
    assert _probe(SERVERS[shape], leaf, "email") == "deny"
    assert _probe(SERVERS[shape], leaf, "dnc") == "allow"


@pytest.mark.parametrize("ctx", CONTEXTS)
@pytest.mark.parametrize("shape", SERVERS)
@pytest.mark.parametrize("leaf", ALWAYS_ALLOWED)
def test_staging_and_reads_stay_open(leaf, shape, ctx):
    assert _probe(SERVERS[shape], leaf, ctx) == "allow"


def test_regression_2026_10_30_categorised_connector_no_longer_flips_removal_to_allow():
    for leaf in ("remove_dnc_items", "delete_dnc_item", "reply_to_email"):
        assert _probe("bound", leaf, "none") == "deny"
        assert _probe("bound", leaf, "email") == "deny"


def test_social_publisher_category_still_admits_create_post_inside_publish_context(monkeypatch):
    """The hoist must not strip a category of its own context rule."""
    from agent.permissions import publish_context

    monkeypatch.setattr(
        "gtm_core.mcp_categories.get_category_for_connector",
        lambda name, config=None: "~~social_publisher" if name == "buf" else None,
    )
    assert classify_tool("mcp__buf__create_post", {}) == "deny"
    with publish_context():
        assert classify_tool("mcp__buf__create_post", {}) == "allow"


# ── the sequencer selector is the owner's act, never a pack run's ─────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "uv run python -m agent.onboard_cli set-email-tool --profile other-tenant --provider lemlist",
        "uv run python -m gtm_core.email_tool_set set --profile x --provider instantly",
        "python -c 'from gtm_core.email_tool_set import set_email_tool'",
    ],
)
def test_a_pack_run_cannot_switch_a_profiles_sequencer(command):
    from agent.permissions import classify_tool

    assert classify_tool("Bash", {"command": command}, pack="prospecting") == "deny"
