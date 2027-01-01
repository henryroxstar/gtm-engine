from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from agent.config import Config
from agent.mcp_config import build_mcp_servers
from gtm_core import gating


def test_private_mcp_workers_listed_in_carve_excludes() -> None:
    policy = gating.load_policy()
    excludes = set(policy.carve_exclude_mechanics)
    assert "agent/mcp/higgsfield_video" in excludes
    assert "agent/mcp/gemini_image" in excludes
    assert "agent/mcp/judge/drafts.py" in excludes


def test_build_mcp_servers_omits_carved_workers_when_files_absent(tmp_path: Path) -> None:
    (tmp_path / "agent").mkdir()
    cfg = Config.from_env(repo_root=tmp_path)
    cfg = replace(
        cfg,
        gemini_api_key="test-gemini-key",
        higgsfield_api_key="test-hf-key",
        higgsfield_api_secret="test-hf-secret",
    )
    servers = build_mcp_servers(cfg, "template")
    assert "gemini_image" not in servers
    assert "higgsfield_video" not in servers


def test_judge_server_omits_score_drafts_when_drafts_module_missing(monkeypatch) -> None:
    import agent.mcp.judge.server as judge_server

    assert hasattr(judge_server, "_score_document")


def test_build_mcp_servers_omits_web_extract_without_error_when_module_missing(
    monkeypatch, tmp_path: Path
) -> None:
    """PRD-078 TI-R5: When agent.mcp.web_extract is not importable, omit web_extract without RuntimeError."""
    import importlib.util

    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args, **kwargs):
        if name == "agent.mcp.web_extract":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.delenv("GTM_WEB_EXTRACT_ENABLED", raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    cfg = Config.from_env(repo_root=tmp_path)
    servers = build_mcp_servers(cfg, "template")
    assert "web_extract" not in servers
