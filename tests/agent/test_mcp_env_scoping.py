"""MCP worker env is scoped to the run's filesystem tree (2026-07-05 review follow-up).

The in-repo stdio workers (worker/vision/gemini_image/tts/rocketreach/higgsfield_video/apollo)
each write their OWN cost record to ``<content_root>/<profile>/costs.jsonl`` via
``Config.from_env()``. A stdio MCP child does NOT inherit arbitrary env from the CLI
subprocess (only a safe allowlist + its explicit config ``env``), so if
``GTM_CONTENT_ROOT``/``GTM_PROFILES_ROOT`` are not passed in each server's env block, a
backend run's per-workspace scoping (P3) never reaches the worker and two tenants sharing
a profile name collide their cost ledgers. These tests assert build_mcp_servers threads
the scoped roots into every such worker.
"""

from __future__ import annotations

import dataclasses

from agent import mcp_config
from agent.config import Config

# Workers that resolve content_root via Config.from_env() to write costs.jsonl — each
# MUST carry the scoped roots. Maps server key -> the cfg field that gates it on.
_SCOPED_WORKERS = {
    "worker": "deepseek_api_key",
    "vision": "anthropic_api_key",
    "gemini_image": "gemini_api_key",
    "tts": "elevenlabs_api_key",
    "rocketreach": "rocketreach_api_key",
    "higgsfield_video": "higgsfield_api_key",
    "apollo": "apollo_api_key",
}


def _scoped_cfg(tmp_path):
    """A Config whose content/profile roots are pinned to a per-workspace tree, with
    every cost-writing worker's gating secret set so its server is emitted."""
    base = Config.from_env(repo_root=tmp_path)
    content = tmp_path / "data" / "workspaces" / "ws-abc" / "content"
    profiles = tmp_path / "data" / "workspaces" / "ws-abc" / "profiles"
    overrides = {
        "content_root": content,
        "profiles_root": profiles,
        "deepseek_api_key": "dsk-test",
        "anthropic_api_key": "sk-ant-test",
        "gemini_api_key": "gem-test",
        "elevenlabs_api_key": "el-test",
        "elevenlabs_voice_id": "voice-test",
        "rocketreach_api_key": "rr-test",
        "higgsfield_api_key": "hf-key",
        "higgsfield_api_secret": "hf-secret",
        "apollo_api_key": "apollo-test",
    }
    # Only set fields that actually exist on this Config revision (fail-soft on drift).
    valid = {k: v for k, v in overrides.items() if hasattr(base, k)}
    return dataclasses.replace(base, **valid), content, profiles


def test_all_cost_writing_workers_carry_scoped_roots(tmp_path):
    cfg, content, profiles = _scoped_cfg(tmp_path)
    servers = mcp_config.build_mcp_servers(cfg, "example2")
    for key, gate_field in _SCOPED_WORKERS.items():
        if not hasattr(cfg, gate_field):  # worker not present on this revision
            continue
        if not mcp_config._worker_present(f"agent.mcp.{key}", cfg.repo_root):
            continue
        assert key in servers, f"{key} server should be emitted when its key is set"
        env = servers[key]["env"]
        assert env.get("GTM_CONTENT_ROOT") == str(content), f"{key} content root not scoped"
        assert env.get("GTM_PROFILES_ROOT") == str(profiles), f"{key} profiles root not scoped"
        assert env.get("GTM_PROFILE") == "example2", f"{key} profile not passed"


def test_worker_scoped_root_is_not_the_default_tree(tmp_path):
    """The worker must see the WORKSPACE tree, not the repo-default content root —
    otherwise the P3 isolation the env pass exists for is silently a no-op."""
    cfg, content, _ = _scoped_cfg(tmp_path)
    default_content = Config.from_env(repo_root=tmp_path).content_root
    assert content != default_content  # sanity: the scoped root really differs
    servers = mcp_config.build_mcp_servers(cfg, "example2")
    assert servers["worker"]["env"]["GTM_CONTENT_ROOT"] == str(content)
    assert servers["worker"]["env"]["GTM_CONTENT_ROOT"] != str(default_content)


def test_build_mcp_servers_filtering_by_allowed_servers(tmp_path):
    cfg, _, _ = _scoped_cfg(tmp_path)
    all_servers = mcp_config.build_mcp_servers(cfg, "example2")
    assert "rocketreach" in all_servers
    assert "worker" in all_servers

    narrowed = mcp_config.build_mcp_servers(
        cfg, "example2", allowed_mcp_servers=frozenset({"rocketreach"})
    )
    assert "rocketreach" in narrowed
    assert "worker" not in narrowed
    assert set(narrowed.keys()) == {"rocketreach"}


def test_anthropic_base_url_forwarded_to_vision_and_judge(tmp_path, monkeypatch):
    """When ANTHROPIC_BASE_URL is set (e.g. an AI Gateway proxy), forward it to vision and judge."""
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example.com/v1/anthropic")
    cfg, _, _ = _scoped_cfg(tmp_path)
    servers = mcp_config.build_mcp_servers(cfg, "example2")
    assert "vision" in servers
    assert "judge" in servers
    assert (
        servers["vision"]["env"]["ANTHROPIC_BASE_URL"] == "https://gateway.example.com/v1/anthropic"
    )
    assert (
        servers["judge"]["env"]["ANTHROPIC_BASE_URL"] == "https://gateway.example.com/v1/anthropic"
    )


def test_anthropic_base_url_omitted_when_unset(tmp_path, monkeypatch):
    """When ANTHROPIC_BASE_URL is unset, vision and judge do not carry the key."""
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    cfg, _, _ = _scoped_cfg(tmp_path)
    servers = mcp_config.build_mcp_servers(cfg, "example2")
    assert "vision" in servers
    assert "judge" in servers
    assert "ANTHROPIC_BASE_URL" not in servers["vision"]["env"]
    assert "ANTHROPIC_BASE_URL" not in servers["judge"]["env"]


def test_tenant_env_scrub_blanks_push_fcm_service_account_json():
    """PRD-078 TI-R13 / S-06 (T4, A3): PUSH_FCM_SERVICE_ACCOUNT_JSON does not match _SECRET_NAME
    by substring, so it must be listed in _ALSO_SECRET and blanked in tenant runs."""
    from agent.session import _tenant_env_scrub

    scrubbed = _tenant_env_scrub(
        {
            "PUSH_FCM_SERVICE_ACCOUNT_JSON": '{"type":"service_account","private_key":"..."}',
            "DATABASE_URL": "postgresql://gtm_api:pw@postgres:5432/gtm_backend",
            "REDIS_URL": "redis://redis:6379/0",
            "ANTHROPIC_API_KEY": "sk-ant-test",
            "PATH": "/usr/bin",
        }
    )
    assert scrubbed.get("PUSH_FCM_SERVICE_ACCOUNT_JSON") == ""
    assert scrubbed.get("DATABASE_URL") == ""
    assert scrubbed.get("REDIS_URL") == ""
    assert "ANTHROPIC_API_KEY" not in scrubbed
    assert "PATH" not in scrubbed
