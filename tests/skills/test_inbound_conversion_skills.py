"""Contract tests for Phase 2 core inbound, AEO, CRO, and comparison skills (PRD-093)."""

from __future__ import annotations

from pathlib import Path

from gtm_core import capabilities
from gtm_core.skills import registry
from gtm_core.tiers import Tier

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / "plugin" / "skills"


def _skill_map() -> dict[str, object]:
    return {s.name: s for s in registry.all_skills()}


def _body(skill_name: str) -> str:
    return (SKILLS_DIR / skill_name / "body_template.md").read_text(encoding="utf-8")


def test_phase2_skills_registered_as_core() -> None:
    skills = _skill_map()
    for name in ("ai-search-visibility", "web-copywriting", "page-cro", "comparison-pages"):
        assert name in skills
        skill = skills[name]
        assert skill.capability_tier == Tier.CORE
        assert skill.phase == "3D"
        assert len(skill.description) <= 250


def test_ai_search_visibility_rung0_and_knowledge_contracts() -> None:
    text = _body("ai-search-visibility")
    assert "Rung-0" in text
    assert "ai-search-prompts.toml" in text
    assert "unverified" in text
    assert "gtm_core.slugify" in text
    assert "## 2. Unattended Rule" in text
    assert "never `WebFetch`" in text or "WebFetch" in text
    assert "references/crawler-and-entity-checklist.md" in text
    assert "references/answer-blocks-and-prompts.md" in text


def test_web_copywriting_provenance_isolation_and_references() -> None:
    text = _body("web-copywriting")
    assert "voice.md" in text
    assert "voice-bans.txt" in text
    assert "SHIPPED" in text and "CONDITIONAL" in text and "ROADMAP" in text
    assert "Never" in text and "public-facing page copy" in text
    assert "references/page-archetypes.md" in text
    assert "references/seven-pass-editing.md" in text
    assert "## 2. Unattended Rule" in text


def test_page_cro_supports_live_url_and_draft_review() -> None:
    text = _body("page-cro")
    assert "Mode A" in text and "Live URL" in text
    assert "Mode B" in text and "Markdown Draft Review" in text
    assert "content/<active>/web-copy/" in text
    assert "references/cro-rubric-and-experiments.md" in text
    assert "## 2. Unattended Rule" in text


def test_comparison_pages_three_branch_fallback_and_files() -> None:
    text = _body("comparison-pages")
    assert "competitors.md" in text
    assert "competitors.toml" in text
    assert "competitive-positioning.md" in text
    assert "Branch A" in text
    assert "Branch B" in text
    assert "Branch C" in text
    assert "[verify]" in text
    assert "Who `<Competitor>` fits best" in text
    assert "Who `<Brand>` fits best" in text
    assert "## 2. Unattended Rule" in text


def test_capabilities_probes_openseo_dataforseo(monkeypatch) -> None:
    assert "OpenSEO (DataForSEO)" in capabilities.FOUNDER_WORDS
    monkeypatch.delenv("DATAFORSEO_API_KEY", raising=False)
    assert capabilities._probe_tool("OpenSEO (DataForSEO)") is False
    monkeypatch.setenv("DATAFORSEO_API_KEY", "dummy-key-for-test")
    assert capabilities._probe_tool("OpenSEO (DataForSEO)") is True
