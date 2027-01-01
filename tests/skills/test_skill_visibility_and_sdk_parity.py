"""Tests for PRD-093 Phase B: GTMSkill.local_visibility & headless SDK parity."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from agent.config import Config
from agent.session import build_agent_options
from gtm_core.errors import InvalidInput
from gtm_core.packs.reachability import skills_for_packs
from gtm_core.skills import codegen, registry
from gtm_core.skills.base import VALID_LOCAL_VISIBILITIES, GTMSkill
from gtm_core.tiers import Tier

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_all_registered_skills_have_valid_local_visibility() -> None:
    """Every skill manifest declares a valid local_visibility and classifies stages."""
    skills = {s.name: s for s in registry.all_skills()}
    assert skills, "Expected non-empty skill registry"
    for name, skill in skills.items():
        assert skill.local_visibility in VALID_LOCAL_VISIBILITIES, (
            f"{name} has invalid local_visibility {skill.local_visibility!r}"
        )

    assert skills["budget"].local_visibility == "manual"
    assert skills["status"].local_visibility == "manual"
    assert skills["setup"].local_visibility == "manual"
    assert skills["capabilities"].local_visibility == "manual"

    for stage in ("video-avatar", "video-render", "content-publish", "email-quality"):
        assert skills[stage].local_visibility == "pack_stage"

    assert skills["video-router"].local_visibility == "auto"
    assert skills["prospect"].local_visibility == "auto"


def test_invalid_local_visibility_is_unrepresentable() -> None:
    """GTMSkill rejects unknown local_visibility values fail-closed."""
    with pytest.raises(InvalidInput, match="invalid local_visibility"):
        GTMSkill(
            name="bad-vis",
            description="Test skill.",
            version="0.1.0",
            capability_tier=Tier.CORE,
            local_visibility=cast(Any, "hidden"),
        )


def test_pack_stage_skills_never_emit_disable_model_invocation() -> None:
    """SKILL.md never emits disable-model-invocation so SDK Skill() calls stay unblocked."""
    skills = {s.name: s for s in registry.all_skills()}
    for name in ("video-avatar", "video-render", "content-publish", "budget", "status"):
        fm = codegen.render_frontmatter(skills[name])
        assert "disable-model-invocation" not in fm
        assert f"local_visibility: {skills[name].local_visibility}" in fm

        skill_md = (REPO_ROOT / "plugin" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        assert "disable-model-invocation" not in skill_md


def test_pack_stage_skills_remain_reachable_in_sdk_allowed_skills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Headless pack runs via build_agent_options still load pack_stage skills."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    cfg = Config.from_env(repo_root=REPO_ROOT)

    video_skills = skills_for_packs(REPO_ROOT / "packs", ["video"])
    assert {"video-avatar", "video-render", "content-publish"} <= video_skills

    options = build_agent_options(
        cfg,
        "_template",
        allowed_skills=video_skills,
        cwd=REPO_ROOT,
    )
    assert isinstance(options.skills, list)
    assert options.skills == sorted(video_skills)
    assert "video-avatar" in options.skills
    assert "video-render" in options.skills
    assert "content-publish" in options.skills
