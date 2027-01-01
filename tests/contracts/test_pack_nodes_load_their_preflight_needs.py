"""Every pack step loads a provider for each capability its skill's preflight says it needs (#415).

Preflight is told which MCP servers the step loads (``GTM_STAGE_MCP_SERVERS``) and reports a capability none of
them provides as "not loaded in this step (used later)", never as missing. That is right for a capability a
LATER step uses (the sequencer in a prospect step) and wrong for one this step needs. The check lives in
``gtm_core.packs.needs`` and also guards a tenant override that narrows a step (tests/contracts/test_pack_tenant.py).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core.packs.loader import load_pack_graph
from gtm_core.packs.needs import skill_needs, unmet_needs

REPO = Path(__file__).resolve().parents[2]


def _steps():
    for graph_file in sorted((REPO / "packs").glob("*/graphs/*.toml")):
        graph = load_pack_graph(graph_file)
        for node in graph.nodes:
            if node.mcp_servers is not None and skill_needs(node.skill):
                yield pytest.param(graph_file, node, id=f"{graph.pack}/{graph.variant}:{node.id}")


def test_the_prospect_skill_declares_its_needs():
    """The parser must find something, or every case below passes vacuously."""
    assert skill_needs("prospect") == {"discovery", "intent", "contacts"}


@pytest.mark.parametrize(("graph_file", "node"), list(_steps()))
def test_a_step_loads_a_provider_for_every_capability_its_skill_needs(graph_file, node):
    assert unmet_needs(node.skill, node.mcp_servers) == {}, (
        f"{graph_file.relative_to(REPO)} step {node.id!r} runs {node.skill!r} but loads "
        f"{sorted(node.mcp_servers)}"
    )
