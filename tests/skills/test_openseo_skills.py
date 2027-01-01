"""Validation contract tests for OpenSEO skills.

Feature: OpenSEO Integration
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.skills.registry import all_skills

REPO = Path(__file__).resolve().parents[2]

OPEN_SEO_SKILLS = [
    "seo-competitor-analysis",
    "seo-keyword-research",
    "seo-audit",
    "seo-keyword-clustering",
]


def test_openseo_skills_registered_in_manifests():
    """Verify all 4 OpenSEO skills have canonical GTMSkill manifests registered."""
    skills = {s.name: s for s in all_skills()}
    for skill_name in OPEN_SEO_SKILLS:
        assert skill_name in skills, f"Missing manifest for {skill_name}"
        manifest = skills[skill_name]
        assert manifest.description, f"Description missing on {skill_name}"
        assert manifest.phase == "3D"


def test_openseo_skill_files_and_codegen_exist():
    """Verify body_template.md and generated SKILL.md exist for all OpenSEO skills."""
    for skill_name in OPEN_SEO_SKILLS:
        skill_dir = REPO / "plugin" / "skills" / skill_name
        assert skill_dir.is_dir(), f"Directory missing: {skill_dir}"
        assert (skill_dir / "body_template.md").is_file(), (
            f"body_template.md missing in {skill_name}"
        )
        assert (skill_dir / "SKILL.md").is_file(), f"SKILL.md missing in {skill_name}"


def test_openseo_skills_comply_with_gtm_invariants():
    """Verify that skills respect GTM content path invariants and untrusted data warnings."""
    for skill_name in OPEN_SEO_SKILLS:
        skill_file = REPO / "plugin" / "skills" / skill_name / "SKILL.md"
        content = skill_file.read_text(encoding="utf-8")

        # Must instruct saving under content/<active>/
        assert "content/<active>/" in content, (
            f"{skill_name} does not enforce content/<active>/ output path"
        )

        # Must treat SERP/Crawl data as untrusted data
        assert "untrusted" in content.lower(), f"{skill_name} missing untrusted data guard"

    skills = {s.name: s for s in all_skills()}
    for skill_name in OPEN_SEO_SKILLS:
        assert skills[skill_name].fallback_note, f"{skill_name} missing fallback_note"

    seo_audit = (REPO / "plugin" / "skills" / "seo-audit" / "body_template.md").read_text(
        encoding="utf-8"
    )
    assert "gtm_core.account_folder" in seo_audit and "Exit 3" in seo_audit
    assert "content/<active>/seo/" in seo_audit
    assert "content/<active>/accounts/<account-slug>/" in seo_audit
    assert "content/<active>/seo/competitors/" in seo_audit
    assert "schema-unverified-static-fetch" in seo_audit and "<details>" in seo_audit
