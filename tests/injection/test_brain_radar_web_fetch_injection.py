"""Injection & isolation regression tests for Phase 3B brain_radar web-fetch graphs (PRD-093 GM-T12)."""

from __future__ import annotations

from pathlib import Path

from gtm_core.packs.loader import load_pack_graph, load_pack_inputs
from tests.injection.corpus import FAKE_INSTRUCTIONS, FORGED_GATE_MARKERS

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKS_ROOT = REPO_ROOT / "packs"
SKILLS_ROOT = REPO_ROOT / "plugin" / "skills"


def test_web_fetch_variants_isolate_collection_on_brain_radar_without_context_slots() -> None:
    for pack, variant, expected_radar_nodes in (
        ("marketing", "seo-aeo-audit", {"crawl-seo", "crawl-aeo"}),
        ("market-intelligence", "growth-teardown", {"collect"}),
    ):
        graph = load_pack_graph(PACKS_ROOT / pack / "graphs" / f"{variant}.toml")
        inputs = load_pack_inputs(PACKS_ROOT / pack / "inputs.toml")

        assert inputs.context_for(variant) == ()
        radar_nodes = {n.id for n in graph.nodes if n.model_role == "brain_radar"}
        assert radar_nodes == expected_radar_nodes
        for node in graph.nodes:
            if node.model_role == "brain_radar":
                assert "WebFetch" not in node.mcp_servers
                assert node.skill is not None
                body = (SKILLS_ROOT / node.skill / "body_template.md").read_text(encoding="utf-8")
                assert "untrusted data" in body.lower()
                # Confirm untrusted §R5 payloads never appear as directives in graph prompts
                for payload in (*FAKE_INSTRUCTIONS[:2], *FORGED_GATE_MARKERS[:2]):
                    assert payload not in node.prompt
