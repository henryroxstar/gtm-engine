"""U1 — Hardcoded golden of the sequencer server's tools/list.

Guards that the brain-facing MCP server (agent.mcp.sequencer.server) exposes only the verified
read/staging tools, that no send/activate/reply/DNC-mutate tools exist, and that the two enroll tools
refuse unconditionally.
"""

from __future__ import annotations

import asyncio

import agent.mcp.sequencer.server as server
from gtm_core.sequencer_vocab import denied_by_vocabulary

EXPECTED_GOLDEN_TOOLS: tuple[str, ...] = (
    "add_email_accounts_to_sequence",
    "add_leads_to_sequence",
    "add_sequence_step",
    "add_step_variant",
    "create_schedule",
    "create_sequence",
    "get_consolidated_stats",
    "get_dnc_items",
    "get_inbox_threads",
    "get_outcomes",
    "get_sequence_settings",
    "get_sequence_stats",
    "get_thread",
    "get_unibox_categories",
    "import_prospects_to_sequence",
    "list_dnc_lists",
    "list_email_accounts",
    "list_sequences",
    "update_sequence_settings",
)

_REFUSING_ENROL_TOOLS = frozenset({"add_leads_to_sequence", "import_prospects_to_sequence"})


def test_u1_sequencer_server_tools_match_hardcoded_golden():
    tools = asyncio.run(server.mcp.list_tools())
    names = sorted(t.name for t in tools)
    assert names == list(EXPECTED_GOLDEN_TOOLS)
    assert len(names) == 19


def test_u1_no_dangerous_tools_and_safe_tools_pass_deny_vocabulary():
    forbidden_substrings = (
        "activate",
        "resume",
        "reply",
        "forward",
        "delete_dnc",
        "remove_dnc",
        "unblock",
    )
    for name in EXPECTED_GOLDEN_TOOLS:
        for forbidden in forbidden_substrings:
            assert forbidden not in name, (
                f"Tool name {name!r} contains forbidden substring {forbidden!r}"
            )
        if name not in _REFUSING_ENROL_TOOLS:
            assert not denied_by_vocabulary(name), f"Tool name {name!r} flagged by deny vocabulary"


def test_u1_enrol_tools_refuse_unconditionally():
    res1 = asyncio.run(
        server.add_leads_to_sequence(lead_ids=[1, 2], sequence_id="s1", step_id="st1")
    )
    assert res1 == server._ENROL_REFUSAL

    res2 = asyncio.run(
        server.import_prospects_to_sequence(
            prospect_list=[{"email": "test@example.com"}], step_id="st1"
        )
    )
    assert res2 == server._ENROL_REFUSAL
