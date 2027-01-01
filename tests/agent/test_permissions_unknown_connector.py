"""Tests for PRD-094 OF-R1: unknown MCP connectors fail closed on write verbs."""

from __future__ import annotations

import pytest

from agent.permissions import classify_tool


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__unknown_crm__send_report",
        "mcp__new__send_email",
        "mcp__new_crm__create_contact",
        "mcp__new_crm__delete_record",
    ],
)
def test_unknown_connector_write_verbs_denied(tool: str) -> None:
    """OF-T1: uncategorised connectors not in ALL_MCP_SERVER_NAMES deny write verbs."""
    assert classify_tool(tool, {}) == "deny"


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__new_crm__list_contacts",
        "mcp__unknown__get_status",
    ],
)
def test_unknown_connector_read_verbs_allowed(tool: str) -> None:
    """OF-T2: read-only leaves on unknown connectors stay allowed."""
    assert classify_tool(tool, {}) == "allow"


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__saleshandy__create_sequence",
        "mcp__sequencer__add_sequence_step",
        "mcp__a84f5f15-b971-4074-8e7c-ca9385bd1cb1__update_sequence_settings",
        "mcp__gmail__create_draft",
        "mcp__scheduled-tasks__create_scheduled_task",
    ],
)
def test_sanctioned_uncategorised_writes_allowed(tool: str) -> None:
    """OF-T3: sanctioned staging/draft/schedule writes stay allowed across server shapes."""
    assert classify_tool(tool, {}) == "allow"


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__saleshandy__send_message",
        "mcp__unknown__reply_to_email",
        "mcp__unknown__activate_sequence",
    ],
)
def test_external_effect_and_send_leaves_stay_denied(tool: str) -> None:
    """OF-T4: mutation/send control leaves remain denied."""
    assert classify_tool(tool, {}) == "deny"
