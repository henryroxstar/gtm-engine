from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_tts_server_imports_default_voice_id_and_has_no_account_forensics() -> None:
    src = (REPO_ROOT / "agent/mcp/tts/server.py").read_text(encoding="utf-8")
    assert "from agent.config import DEFAULT_VOICE_ID" in src
    assert "operator's Creator plan" not in src
    assert "865 credits" not in src


def test_judge_rubric_has_no_dated_campaign_notes() -> None:
    src = (REPO_ROOT / "agent/mcp/judge/rubric.py").read_text(encoding="utf-8")
    assert "SG-builder roster" not in src
    assert "2026-10-06 static CTO" not in src
