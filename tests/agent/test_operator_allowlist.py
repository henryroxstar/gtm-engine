"""Tests for PRD-094 OF-R4: log-only operator Bash allowlist."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.operator_verdict import operator_verdict_matchers
from agent.permissions import classify_tool, make_headless_can_use_tool


def _op_cfg(tmp_path: Path) -> SimpleNamespace:
    content_root = tmp_path / "content"
    profiles_root = tmp_path / "profiles"
    (content_root / "tidewater").mkdir(parents=True)
    (profiles_root / "tidewater").mkdir(parents=True)
    return SimpleNamespace(
        content_root=content_root,
        profiles_root=profiles_root,
        persist_sessions=True,
    )


def _run_hook(hook, tool_name: str, tool_input: dict):
    import asyncio

    return asyncio.run(hook({"tool_name": tool_name, "tool_input": tool_input}, None, {}))


def test_unlisted_program_logs_would_deny_in_log_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """OF-T15: default 'log' (and unknown mode fallback) returns {} and writes 1 would_deny row."""
    cfg = _op_cfg(tmp_path)
    cb = make_headless_can_use_tool()
    hook = operator_verdict_matchers(cfg, "tidewater", cb, None)[0].hooks[0]

    monkeypatch.setenv("GTM_OPERATOR_SHELL_ALLOWLIST", "enforce")
    cmd = "unlisted_prog --flag"
    assert classify_tool("Bash", {"command": cmd}) == "allow"
    assert _run_hook(hook, "Bash", {"command": cmd}) == {}
    assert "not supported" in caplog.text

    denials_path = tmp_path / "content" / "tidewater" / "denials.jsonl"
    rows = [
        json.loads(line) for line in denials_path.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(rows) == 1
    assert rows[0]["decision"] == "would_deny"
    assert rows[0]["outcome"] == "would_deny"
    assert rows[0]["source"] == "operator-log-only"


def test_unlisted_program_writes_nothing_when_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OF-T16: GTM_OPERATOR_SHELL_ALLOWLIST=off writes 0 rows."""
    cfg = _op_cfg(tmp_path)
    cb = make_headless_can_use_tool()
    hook = operator_verdict_matchers(cfg, "tidewater", cb, None)[0].hooks[0]

    monkeypatch.setenv("GTM_OPERATOR_SHELL_ALLOWLIST", "off")
    assert _run_hook(hook, "Bash", {"command": "unlisted_prog --flag"}) == {}
    denials_path = tmp_path / "content" / "tidewater" / "denials.jsonl"
    assert not denials_path.exists()


def test_listed_skill_program_writes_no_would_deny_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OF-T17: allowed skill programs produce 0 would_deny rows in log mode."""
    cfg = _op_cfg(tmp_path)
    cb = make_headless_can_use_tool()
    hook = operator_verdict_matchers(cfg, "tidewater", cb, None)[0].hooks[0]

    monkeypatch.setenv("GTM_OPERATOR_SHELL_ALLOWLIST", "log")
    assert _run_hook(hook, "Bash", {"command": "uv run python -m gtm_core.ledger_cli --help"}) == {}
    denials_path = tmp_path / "content" / "tidewater" / "denials.jsonl"
    assert not denials_path.exists()
