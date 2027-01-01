from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from agent.email_dispatch import EnrollDispatchOutcome
from agent.enroll_provider import profile_email_tool, provider_refusal


def test_profile_email_tool_respects_custom_profiles_root(tmp_path: Path, monkeypatch):
    """Ensure profile_email_tool resolves email_tool from custom profiles_root."""
    monkeypatch.setenv("GTM_EMAIL_ENROLL_ENABLED", "1")
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "instantly,saleshandy")

    custom_root = tmp_path / "custom_profiles"
    tenant_dir = custom_root / "saas-tenant"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    (tenant_dir / "PROFILE.md").write_text(
        "---\ncompany: SaaS Tenant Inc\nemail_tool: instantly\n---\n",
        encoding="utf-8",
    )

    cfg = SimpleNamespace(profiles_root=custom_root)
    ledgers = SimpleNamespace(profile="saas-tenant", _cfg=cfg)

    tool = profile_email_tool(ledgers)
    assert tool == "instantly"

    # Also verify provider_refusal accepts the draft with matching provider
    draft = {"provider": "instantly", "sequence_id": "camp_abc"}
    refusal = provider_refusal(ledgers, draft, EnrollDispatchOutcome)
    assert refusal is None


def test_profile_email_tool_handles_missing_profile(tmp_path: Path):
    custom_root = tmp_path / "custom_profiles"
    custom_root.mkdir()
    cfg = SimpleNamespace(profiles_root=custom_root)
    ledgers = SimpleNamespace(profile="nonexistent", _cfg=cfg)
    assert profile_email_tool(ledgers) is None
