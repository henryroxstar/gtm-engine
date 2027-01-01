"""Contract tests for Phase 3A strategic/partnership skills and secondary amendments (PRD-093)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from gtm_core.skills import registry
from gtm_core.tiers import Tier

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / "plugin" / "skills"


def _skill_map() -> dict[str, object]:
    return {s.name: s for s in registry.all_skills()}


def _body(skill_name: str) -> str:
    return (SKILLS_DIR / skill_name / "body_template.md").read_text(encoding="utf-8")


def _cooldown_eligible(last_pitched_utc: str, now_utc: datetime) -> bool:
    last = datetime.fromisoformat(last_pitched_utc.replace("Z", "+00:00")).astimezone(UTC)
    return (now_utc.astimezone(UTC) - last).total_seconds() / 86400 >= 30.0


def test_phase3a_skills_registered_as_core() -> None:
    skills = _skill_map()
    for name in ("product-launch", "growth-teardown", "offer-design", "creator-partnerships"):
        assert name in skills
        skill = skills[name]
        assert skill.capability_tier == Tier.CORE
        assert len(skill.description) <= 250


def test_product_launch_tiers_qa_and_zero_send_tools() -> None:
    text = _body("product-launch")
    assert "Tier 1" in text and "Tier 2" in text and "Tier 3" in text
    assert "references/launch-tiers.md" in text
    assert "references/launch-qa.md" in text
    assert "content-publish" in text
    assert "draft-outreach" in text
    assert "## 2. Unattended Rule" in text


def test_growth_teardown_read_only_privacy_and_r5() -> None:
    text = _body("growth-teardown")
    assert "Never** create trial accounts" in text
    assert "untrusted data" in text
    assert "gtm_core.slugify" in text
    assert "references/teardown-rubric.md" in text
    assert "## 2. Unattended Rule" in text


def test_offer_design_reads_profile_and_writes_offers() -> None:
    text = _body("offer-design")
    assert "product.md" in text
    assert "icp-personas.md" in text
    assert "case-studies.md" in text
    assert "content/<active>/offers/" in text
    assert "references/b2b-offer-packaging.md" in text
    assert "## 2. Unattended Rule" in text


def test_creator_partnerships_b2b_scope_and_30d_utc_cooldown_boundary() -> None:
    text = _body("creator-partnerships")
    assert "B2B" in text
    assert "DTC product gifting" in text
    assert "draft-outreach" in text
    assert "email-sequence" in text
    assert "30-Day UTC Cooldown Rule" in text
    assert "YYYY-MM-DDTHH:MM:SSZ" in text
    assert "## 2. Unattended Rule" in text

    now = datetime(2026, 11, 19, 12, 0, 0, tzinfo=UTC)
    # 29d 23h 59m 59s -> still in cooldown
    assert _cooldown_eligible("2026-10-20T12:00:01Z", now) is False
    # Exactly 30.0 days -> eligible
    assert _cooldown_eligible("2026-10-20T12:00:00Z", now) is True


def test_secondary_amendments_preserve_gates_and_phase_3d() -> None:
    skills = _skill_map()
    assert skills["synthesize-research"].phase == "3D"
    assert skills["metrics-review"].phase == "3D"

    cp = _body("content-plan")
    assert "Track / info gain" in cp
    assert "⟦GATE:plan⟧" in cp

    gp = _body("gtm-planning")
    assert "references/current-state-audit.md" in gp
    assert (SKILLS_DIR / "gtm-planning" / "references" / "current-state-audit.md").is_file()

    sr = _body("synthesize-research")
    assert "gtm_core.connector_categories user_feedback" in sr
    assert "Empty-Inbox Guidance" in sr

    mr = _body("metrics-review")
    assert "gtm_core.connector_categories product_analytics" in mr
    assert "Empty-Export Guidance" in mr
    assert "confirmed backend/server success" in mr

    cs = _body("content-studio")
    assert "voice-bans.txt" in cs and "docs/playbooks/prose-craft.md" in cs

    do = _body("draft-outreach")
    assert "voice-bans.txt" in do and "docs/playbooks/prose-craft.md" in do

    et = _body("events-tracker")
    assert "references/webinar-and-sponsorship-roi.md" in et
    assert (
        SKILLS_DIR / "events-tracker" / "references" / "webinar-and-sponsorship-roi.md"
    ).is_file()
