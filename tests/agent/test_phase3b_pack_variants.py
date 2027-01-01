"""Phase 3B pack variant DAG, parallel fan-out, and output contract tests (PRD-093 GM-T17)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from agent.packs import pack_graph_to_engine_graph
from agent.pipeline import FAILED, OK, PipelineRunner, StageOutcome, terminal_status
from agent.pipeline_executor import _outputs_missing
from gtm_core.packs.loader import load_pack_graph

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKS_ROOT = REPO_ROOT / "packs"

PHASE3B_VARIANTS = (
    ("marketing", "seo-aeo-audit"),
    ("marketing", "web-copy-sprint"),
    ("marketing", "comparison-page"),
    ("marketing", "creator-partnerships"),
    ("planning", "product-launch"),
    ("planning", "offer-design"),
    ("market-intelligence", "growth-teardown"),
)


def _make_cfg(tmp_path: Path) -> SimpleNamespace:
    profiles_root = tmp_path / "profiles"
    content_root = tmp_path / "content"
    (profiles_root / "acme").mkdir(parents=True, exist_ok=True)
    content_root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(
        profiles_root=profiles_root,
        content_root=content_root,
        profile_name="acme",
        node_time_limit_s=60.0,
    )


def test_phase3b_variants_metadata_gates_and_dynamic_outputs(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    for pack, variant in PHASE3B_VARIANTS:
        graph = load_pack_graph(PACKS_ROOT / pack / "graphs" / f"{variant}.toml")
        assert graph.title and graph.title.strip()
        assert graph.description and graph.description.strip()
        for node in graph.nodes:
            assert node.external_effect is None
            assert isinstance(node.mcp_servers, tuple)
            assert node.outputs == ()
            assert _outputs_missing(cfg, "acme", node.outputs, "", since=0.0) is None
        assert graph.nodes[-1].gate is False


def test_seo_aeo_audit_parallel_fanout_and_partial_failure(tmp_path: Path) -> None:
    pack_graph = load_pack_graph(PACKS_ROOT / "marketing" / "graphs" / "seo-aeo-audit.toml")
    graph = pack_graph_to_engine_graph(pack_graph)
    cfg = _make_cfg(tmp_path)

    # 1. Both root nodes fan out before synthesize
    started: list[str] = []

    async def succeed_all(node_id: str, _manifest: dict) -> StageOutcome:
        started.append(node_id)
        return StageOutcome(status=OK)

    m_ok = asyncio.run(
        PipelineRunner(
            cfg, "acme", graph=graph, budget_ok=lambda: asyncio.sleep(0, result=True)
        ).run("run-ok", "pack", succeed_all)
    )
    assert terminal_status(m_ok) == OK
    assert set(started[:2]) == {"crawl-seo", "crawl-aeo"}
    assert started[2] == "synthesize"

    # 2. Single-branch failure blocks synthesize
    ran_on_fail: list[str] = []

    async def fail_aeo(node_id: str, _manifest: dict) -> StageOutcome:
        ran_on_fail.append(node_id)
        if node_id == "crawl-aeo":
            return StageOutcome(status=FAILED, error="crawl-aeo failed")
        return StageOutcome(status=OK)

    m_fail = asyncio.run(
        PipelineRunner(
            cfg, "acme", graph=graph, budget_ok=lambda: asyncio.sleep(0, result=True)
        ).run("run-fail", "pack", fail_aeo)
    )
    assert terminal_status(m_fail) == FAILED
    assert "synthesize" not in ran_on_fail
