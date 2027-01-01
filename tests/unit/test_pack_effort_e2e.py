"""ER-T4: End-to-end tests for PackNode.effort threading, tenant override preservation, and skill codegen."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.config import Config
from agent.packs import make_executor_from_pack
from gtm_core.packs.loader import (
    PackGraph,
    PackInputContext,
    PackInputs,
    PackNode,
    PackValidationError,
    refuse_context_on_non_brain_plan,
    validate_node_semantics,
)
from gtm_core.packs.tenant import PackOverride, StrengthenEntry, merge_pack_override
from gtm_core.skills.base import GTMSkill
from gtm_core.skills.codegen import render, render_frontmatter, render_index
from gtm_core.tiers import Tier


def test_effort_threads_from_pack_to_build_agent_options_via_di(
    monkeypatch, tmp_path: Path
) -> None:
    """Drive make_executor_from_pack -> execute_stage -> build_agent_options without retired patches."""
    captured: dict[str, object] = {}

    def fake_build_agent_options(*args: object, **kwargs: object) -> object:
        captured.update(kwargs)
        return SimpleNamespace(
            effort=kwargs.get("effort"),
            model="claude-sonnet-4-6",
            system_prompt={"append": ""},
        )

    async def fake_stream_brain_messages(
        options: object,
        prompt: str,
        *,
        require_mcp: tuple[str, ...] = (),
        on_mcp_ready=None,
    ):
        from claude_agent_sdk import ResultMessage

        if on_mcp_ready is not None:
            on_mcp_ready(12)
        yield ResultMessage(
            subtype="success",
            duration_ms=10,
            duration_api_ms=10,
            is_error=False,
            num_turns=1,
            session_id="sess-test",
        )

    # Patch the concrete usage module (agent.pipeline_executor), never a retired barrel path.
    monkeypatch.setattr("agent.pipeline_executor.build_agent_options", fake_build_agent_options)
    monkeypatch.setattr("agent.pipeline_executor.stream_brain_messages", fake_stream_brain_messages)

    cfg = Config.from_env(repo_root=tmp_path)
    pack = PackGraph(
        pack="outcomes-loop",
        variant="outcomes-loop",
        nodes=(
            PackNode(
                id="sync",
                model_role="brain_plan",
                effort="low",
                skill="outcomes-sync",
                prompt="Run outcomes sync.",
            ),
        ),
    )
    executor = make_executor_from_pack(cfg, "acme-example", pack)
    manifest: dict[str, object] = {"run_id": "run-123", "stages": []}
    outcome = asyncio.run(executor("sync", manifest))
    assert outcome.status == "ok", outcome.error
    assert captured["effort"] == "low"
    assert captured["role"] == "brain_plan"


def test_tenant_merge_preserves_effort_latency_class_and_reason() -> None:
    base = PackGraph(
        pack="prospecting",
        variant="prospect-outreach",
        nodes=(
            PackNode(
                id="sync",
                model_role="brain_plan",
                effort="low",
                latency_class="marathon",
                role_override_reason="verified via pass^3",
                skill="outcomes-sync",
                prompt="Run sync.",
            ),
        ),
    )
    override = PackOverride(
        pack="prospecting",
        variant="prospect-outreach",
        strengthen=(StrengthenEntry(id="sync", add_gate=True),),
    )
    merged = merge_pack_override(base, override)
    node = merged.nodes[0]
    assert node.gate is True
    assert node.effort == "low"
    assert node.latency_class == "marathon"
    assert node.role_override_reason == "verified via pass^3"


def test_effort_unsupported_by_role_fails_closed() -> None:
    # Every Claude role takes effort now; the DeepSeek worker is the one that does not.
    node = PackNode(id="draft", model_role="worker_draft", effort="low", prompt="Draft it.")
    with pytest.raises(PackValidationError) as exc_info:
        validate_node_semantics((node,))
    assert exc_info.value.rule == "effort_unsupported_by_role"


def test_unjustified_tier_rank_downgrade_fails_closed() -> None:
    node = PackNode(
        id="sync",
        model_role="brain_fast_pii",
        skill="outcomes-sync",
        prompt="Run sync.",
    )
    with pytest.raises(PackValidationError) as exc_info:
        validate_node_semantics((node,))
    assert exc_info.value.rule == "unjustified_role_downgrade"

    justified = PackNode(
        id="sync",
        model_role="brain_fast_pii",
        skill="outcomes-sync",
        role_override_reason="evals/baselines/outcomes-sync.json pass^3",
        prompt="Run sync.",
    )
    validate_node_semantics((justified,))


def test_context_on_non_brain_plan_rejects_brain_fast_pii() -> None:
    graph = PackGraph(
        pack="prospecting",
        variant="v1",
        nodes=(
            PackNode(
                id="n1",
                model_role="brain_fast_pii",
                role_override_reason="test",
                prompt="Draft.",
            ),
        ),
    )
    inputs = PackInputs(context=(PackInputContext(name="customer_notes", variants=("v1",)),))
    with pytest.raises(PackValidationError) as exc_info:
        refuse_context_on_non_brain_plan("v1", graph, inputs)
    assert exc_info.value.rule == "context_on_non_brain_plan_variant"


def test_codegen_emits_marathon_headsup_and_human_duration_labels_with_zero_desc_bloat() -> None:
    skill = GTMSkill(
        name="prospect",
        description="Discover target accounts.",
        version="1.0.0",
        capability_tier=Tier.CORE,
        latency_class="marathon",
    )
    fm = render_frontmatter(skill)
    assert "latency_class: marathon" in fm
    assert "description: >-\n  Discover target accounts.\n" in fm
    rendered = render(skill, "# Prospect\n")
    assert "Heads-up (multi-minute workflow)" in rendered
    idx = render_index([skill])
    assert "Marathon (2–15m)" in idx
