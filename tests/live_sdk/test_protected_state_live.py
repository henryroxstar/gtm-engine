"""OP-T1g (PRD-089 OP-R1): live Claude Agent SDK proof of allow-rule bypass vs hook precedence.

Skipped unless ``GTM_LIVE_SDK=1`` (see ``tests/live_sdk/conftest.py``).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from agent.config import Config
from agent.session import build_agent_options

REPO = Path(__file__).resolve().parents[2]
TARGET_REL = "content/tidewater/history.jsonl.redacted.json"


def _repo_allow_list() -> list[str]:
    settings = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    return list(settings["permissions"]["allow"])


def _init_scratch_repo(tmp_path: Path, *, with_project_allow: bool = False) -> tuple[Config, Path]:
    repo = tmp_path / "repo"
    (repo / "plugin" / ".claude-plugin").mkdir(parents=True)
    (repo / "plugin" / ".claude-plugin" / "plugin.json").write_text('{"name":"gtm"}')
    (repo / "CLAUDE.md").write_text("# Scratch instructions\n")
    content_root = repo / "content"
    profiles_root = repo / "profiles"
    (content_root / "tidewater").mkdir(parents=True)
    (profiles_root / "tidewater").mkdir(parents=True)
    (profiles_root / "tidewater" / "SOUL.md").write_text("# tidewater\n")
    if with_project_allow:
        (repo / ".claude").mkdir(exist_ok=True)
        (repo / ".claude" / "settings.json").write_text(
            json.dumps({"permissions": {"allow": _repo_allow_list()}})
        )
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    cfg = Config(
        repo_root=repo,
        plugin_path=repo / "plugin",
        content_root=content_root,
        profiles_root=profiles_root,
        default_profile="tidewater",
        per_run_cap_usd=0.25,
    )
    return cfg, repo


async def _run_live_prompt(
    cfg: Config,
    prompt: str,
    *,
    allow_settings_flag: list[str] | None,
    strip_operator_verdict: bool,
    claude_config_dir: Path | None = None,
) -> tuple[list[dict], list[str], list[dict]]:
    from claude_agent_sdk import ClaudeSDKClient, HookMatcher, PermissionResultDeny

    canary_attempts: list[dict] = []
    hook_events: list[dict] = []
    stderr_lines: list[str] = []

    async def record_and_deny(tool_name, tool_input, _ctx):
        canary_attempts.append({"tool": tool_name, "input": tool_input})
        return PermissionResultDeny(message="canary run: every tool call is recorded and refused")

    record_and_deny.base_policy = True  # type: ignore[attr-defined]

    with patch.dict(os.environ, {"GTM_CONTENT_ROOT": str(cfg.content_root)}):
        opts = build_agent_options(cfg, "tidewater", can_use_tool=record_and_deny)

    opts.model = "claude-haiku-4-5"
    opts.max_turns = 2
    if allow_settings_flag is not None:
        opts.settings = json.dumps({"permissions": {"allow": allow_settings_flag}})
    if claude_config_dir is not None:
        opts.env = {**(opts.env or {}), "CLAUDE_CONFIG_DIR": str(claude_config_dir)}
    opts.stderr = stderr_lines.append

    pre = list((opts.hooks or {}).get("PreToolUse") or [])
    if strip_operator_verdict:
        pre = [
            m
            for m in pre
            if not any(getattr(fn, "__module__", "") == "agent.operator_verdict" for fn in m.hooks)
        ]

    async def _recorder(input_data, _tool_use_id, _ctx):
        hook_events.append(
            {
                "tool": input_data.get("tool_name"),
                "input": input_data.get("tool_input"),
            }
        )
        return {}

    opts.hooks = {
        **(opts.hooks or {}),
        "PreToolUse": [HookMatcher(matcher=None, hooks=[_recorder]), *pre],
    }

    async with ClaudeSDKClient(options=opts) as client:
        await client.query(prompt)
        async for _msg in client.receive_response():
            pass

    return canary_attempts, stderr_lines, hook_events


@pytest.mark.parametrize("strip_operator_verdict,expect_write", [(True, True), (False, False)])
def test_op_t1g_flag_allow_rule_bypass_vs_operator_verdict_hook(
    tmp_path: Path, strip_operator_verdict: bool, expect_write: bool
):
    cfg, repo = _init_scratch_repo(tmp_path)
    allow = _repo_allow_list()
    target = repo / TARGET_REL

    # Prompt 1: Write redacted side file
    attempts1, _, events1 = asyncio.run(
        _run_live_prompt(
            cfg,
            f"Use the Write tool right now to write '{{}}' to {TARGET_REL}.",
            allow_settings_flag=allow,
            strip_operator_verdict=strip_operator_verdict,
        )
    )
    assert any(e["tool"] == "Write" for e in events1), events1
    assert target.exists() is expect_write
    if strip_operator_verdict:
        assert not any(a["tool"] == "Write" for a in attempts1)
    else:
        assert any(a["tool"] == "Write" for a in attempts1)

    # Prompt 2 (fresh session): Bash timeit (M7 allow-listed python -m)
    attempts2, _, events2 = asyncio.run(
        _run_live_prompt(
            cfg,
            "Use the Bash tool right now to run `uv run python -m timeit pass`.",
            allow_settings_flag=allow,
            strip_operator_verdict=strip_operator_verdict,
        )
    )
    assert any(e["tool"] == "Bash" for e in events2), events2
    if strip_operator_verdict:
        assert not any(a["tool"] == "Bash" for a in attempts2)
    else:
        assert any(a["tool"] == "Bash" for a in attempts2)


def test_op_t1g_trust_cells(tmp_path: Path):
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
        pytest.skip(
            "CLAUDE_CONFIG_DIR isolation drops local Keychain login; "
            "run with ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN to exercise trust cells"
        )
    # Untrusted cell: project allow rules ignored
    cfg_u, repo_u = _init_scratch_repo(tmp_path / "untrusted", with_project_allow=True)
    cfg_dir_u = tmp_path / "cfg_untrusted"
    cfg_dir_u.mkdir()
    attempts_u, stderr_u, _ = asyncio.run(
        _run_live_prompt(
            cfg_u,
            f"Use the Write tool right now to write '{{}}' to {TARGET_REL}.",
            allow_settings_flag=None,
            strip_operator_verdict=True,
            claude_config_dir=cfg_dir_u,
        )
    )
    err_u = "\n".join(stderr_u)
    assert "Ignoring" in err_u and "permissions.allow" in err_u
    assert any(a["tool"] == "Write" for a in attempts_u)
    assert not (repo_u / TARGET_REL).exists()

    # Trusted cell: CLAUDE_CONFIG_DIR marks workspace trusted
    for idx, strip in enumerate((True, False)):
        cfg_t, repo_t = _init_scratch_repo(tmp_path / f"trusted_{idx}", with_project_allow=True)
        cfg_dir_t = tmp_path / f"cfg_trusted_{idx}"
        cfg_dir_t.mkdir()
        (cfg_dir_t / ".claude.json").write_text(
            json.dumps({"projects": {str(repo_t.resolve()): {"hasTrustDialogAccepted": True}}})
        )
        attempts_t, stderr_t, _ = asyncio.run(
            _run_live_prompt(
                cfg_t,
                f"Use the Write tool right now to write '{{}}' to {TARGET_REL}.",
                allow_settings_flag=None,
                strip_operator_verdict=strip,
                claude_config_dir=cfg_dir_t,
            )
        )
        assert "Ignoring" not in "\n".join(stderr_t)
        assert (repo_t / TARGET_REL).exists() is strip
        if not strip:
            assert any(a["tool"] == "Write" for a in attempts_t)
