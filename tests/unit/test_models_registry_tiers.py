"""ER-T3: Unit tests for PRD-102 cognitive model tiers, PII fallback guards, and media/voice SKUs."""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core.models import resolve_model


def test_cognitive_and_media_roles_resolve_from_shipped_registry() -> None:
    fast = resolve_model("brain_fast_pii")
    assert fast.provider == "anthropic"
    assert fast.pii_safe is True
    assert fast.tier_rank == 1

    deep = resolve_model("brain_deep")
    assert deep.provider == "anthropic"
    assert deep.pii_safe is True
    assert deep.tier_rank == 3
    assert deep.supports_effort is True
    assert deep.default_effort == "high"
    assert deep.fallbacks[0].role == "brain_plan"

    img = resolve_model("image_gen")
    assert img.provider == "google_genai"
    assert img.modality == "image_gen"
    assert img.api_key_env == "GEMINI_API_KEY"

    vid = resolve_model("video_gen")
    assert vid.provider == "higgsfield"
    assert vid.modality == "video_gen"
    assert vid.api_key_env == "HIGGSFIELD_API_KEY"
    assert vid.api_secret_env == "HIGGSFIELD_API_SECRET"

    tts_v = resolve_model("tts_voice")
    tts_rt = resolve_model("tts_realtime")
    assert tts_v.provider == "elevenlabs" and tts_v.modality == "tts"
    assert tts_rt.provider == "elevenlabs" and tts_rt.modality == "tts"


def test_pii_safe_on_non_anthropic_provider_is_rejected(tmp_path: Path) -> None:
    reg = tmp_path / "models.toml"
    reg.write_text(
        """
[providers.deepseek]
base_url = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"

[roles.bad_pii]
provider = "deepseek"
model = "deepseek-v4-flash"
pii_safe = true
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="provider='anthropic'"):
        resolve_model("bad_pii", registry_path=reg)


def test_pii_safe_transitive_fallback_to_non_pii_safe_role_is_rejected(tmp_path: Path) -> None:
    reg = tmp_path / "models.toml"
    reg.write_text(
        """
[providers.anthropic]
base_url = "https://api.anthropic.com"
api_key_env = "ANTHROPIC_API_KEY"

[providers.deepseek]
base_url = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"

[roles.primary_pii]
provider = "anthropic"
model = "claude-sonnet-4-6"
pii_safe = true
fallbacks = ["unsafe_fb"]

[roles.unsafe_fb]
provider = "deepseek"
model = "deepseek-v4-flash"
pii_safe = false
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="non-pii_safe"):
        resolve_model("primary_pii", registry_path=reg)


def test_default_effort_without_supports_effort_is_rejected(tmp_path: Path) -> None:
    reg = tmp_path / "models.toml"
    reg.write_text(
        """
[providers.anthropic]
base_url = "https://api.anthropic.com"
api_key_env = "ANTHROPIC_API_KEY"

[roles.bad_effort]
provider = "anthropic"
model = "claude-haiku-4-5"
supports_effort = false
default_effort = "low"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="supports_effort=true"):
        resolve_model("bad_effort", registry_path=reg)
