"""OP-T5a..c, OP-T5e, OP-T5k..m (PRD-089 OP-R5 Cut 2): person token & CLI tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import jwt
import pytest

from agent import permissions
from agent.config import Config
from agent.session import build_agent_options

REPO = Path(__file__).resolve().parents[2]
SECRET = "person-token-test-secret-32-bytes!!"
WEB_SECRET = "web-login-test-secret-32-bytes!!!!"


def _run_person_token(
    *args: str, env_overrides: dict[str, str | None] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for k in ("GTM_GATE_TOKEN_SECRET", "BACKEND_JWT_SECRET", "GTM_PERSON_TOKEN"):
        env.pop(k, None)
    if env_overrides:
        for k, v in env_overrides.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    return subprocess.run(
        [sys.executable, "-m", "gtm_core.person_token", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


# ── OP-T5a ───────────────────────────────────────────────────────────────────


def test_mint_needs_its_own_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from gtm_core.person_token import mint_person_gate_token

    monkeypatch.delenv("GTM_GATE_TOKEN_SECRET", raising=False)
    monkeypatch.setenv("BACKEND_JWT_SECRET", WEB_SECRET)
    with pytest.raises(ValueError, match="GTM_GATE_TOKEN_SECRET"):
        mint_person_gate_token("operator")

    res = _run_person_token("mint", env_overrides={"BACKEND_JWT_SECRET": WEB_SECRET})
    assert res.returncode == 1
    assert "[person-token] refused: GTM_GATE_TOKEN_SECRET is not set." in res.stderr
    assert not res.stdout.strip()


# ── OP-T5b ───────────────────────────────────────────────────────────────────


def test_a_minted_token_has_the_cli_audience_and_the_web_app_refuses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend_auth = pytest.importorskip("backend.auth")
    from gtm_core.person_token import CLI_PERSON_AUD, mint_person_gate_token

    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("BACKEND_JWT_SECRET", SECRET)

    token = mint_person_gate_token("operator")
    payload = jwt.decode(token, SECRET, algorithms=["HS256"], audience=CLI_PERSON_AUD)
    assert payload["aud"] == "gtm-cli-person"

    with pytest.raises(jwt.InvalidTokenError):
        backend_auth.decode_token(token)


# ── OP-T5d (Cut 3; replaces OP-T5c) ──────────────────────────────────────────


def test_phase3_refuses_a_web_sign_in_token(monkeypatch: pytest.MonkeyPatch) -> None:
    backend_auth = pytest.importorskip("backend.auth")
    from gtm_core.person_token import (
        check_person_gate_token,
        format_settle_refusal,
        verify_person_gate_token,
    )

    monkeypatch.setenv("BACKEND_JWT_SECRET", WEB_SECRET)
    monkeypatch.delenv("GTM_GATE_TOKEN_SECRET", raising=False)
    web_tok = backend_auth.create_access_token("u-1", "ws-1")

    # Key absent -> refused, naming the owner step (PRD-089 §3.B step 3)
    ok_abs, reason_abs = check_person_gate_token(web_tok)
    assert (ok_abs, reason_abs) == (False, "key_not_set")
    assert verify_person_gate_token(web_tok) is False
    assert "PRD-089 §3.B step 3" in format_settle_refusal(reason_abs)

    # Key set to same value as BACKEND_JWT_SECRET -> refused (wrong_audience)
    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", WEB_SECRET)
    ok_same, reason_same = check_person_gate_token(web_tok)
    assert (ok_same, reason_same) == (False, "wrong_audience")
    assert verify_person_gate_token(web_tok) is False

    # Key set to distinct secret -> refused
    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", SECRET)
    ok_set, _ = check_person_gate_token(web_tok)
    assert ok_set is False
    assert verify_person_gate_token(web_tok) is False


# ── OP-T5e ───────────────────────────────────────────────────────────────────


def test_no_session_can_mint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import json

    assert permissions.DESTRUCTIVE_COMMANDS.get("gtm_core.person_token") == frozenset(
        {"mint", "run"}
    )
    settings = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    denies = set(settings["permissions"]["deny"])
    for prefix in (
        "Bash(uv run python -m gtm_core.person_token mint:*)",
        "Bash(uv run python -m gtm_core.person_token run:*)",
        "Bash(uv run python3 -m gtm_core.person_token mint:*)",
        "Bash(uv run python3 -m gtm_core.person_token run:*)",
        "Bash(python -m gtm_core.person_token mint:*)",
        "Bash(python -m gtm_core.person_token run:*)",
        "Bash(python3 -m gtm_core.person_token mint:*)",
        "Bash(python3 -m gtm_core.person_token run:*)",
    ):
        assert prefix in denies, prefix

    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path / "content"))
    (tmp_path / "content" / "tidewater").mkdir(parents=True, exist_ok=True)
    (tmp_path / "profiles" / "tidewater").mkdir(parents=True, exist_ok=True)
    cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )
    opts = build_agent_options(cfg, "tidewater")
    hook = next(
        fn
        for m in opts.hooks["PreToolUse"]
        for fn in m.hooks
        if fn.__module__ == "agent.operator_verdict"
    )

    for blocked_cmd in (
        "uv run python -m gtm_core.person_token mint",
        "uv run python -m gtm_core.person_token run -- true",
        "cd gtm_core && python -m person_token mint",
    ):
        assert permissions.destructive_command(blocked_cmd), blocked_cmd
        assert permissions.classify_tool("Bash", {"command": blocked_cmd}) == "deny", blocked_cmd
        out = asyncio.run(
            hook({"tool_name": "Bash", "tool_input": {"command": blocked_cmd}}, "t1", None)
        )
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", blocked_cmd

    check_cmd = "uv run python -m gtm_core.person_token check"
    assert not permissions.destructive_command(check_cmd)
    assert permissions.classify_tool("Bash", {"command": check_cmd}) == "allow"


# ── OP-T5k ───────────────────────────────────────────────────────────────────


def test_the_ttl_is_bounded() -> None:
    for ttl in (1, 900):
        res = _run_person_token(
            "mint", "--ttl", str(ttl), env_overrides={"GTM_GATE_TOKEN_SECRET": SECRET}
        )
        assert res.returncode == 0, res.stderr
        tok = res.stdout.strip()
        assert len(tok.splitlines()) == 1
        payload = jwt.decode(tok, SECRET, algorithms=["HS256"], audience="gtm-cli-person")
        assert payload["exp"] - payload["iat"] == ttl

    default_res = _run_person_token("mint", env_overrides={"GTM_GATE_TOKEN_SECRET": SECRET})
    assert default_res.returncode == 0, default_res.stderr
    def_payload = jwt.decode(
        default_res.stdout.strip(), SECRET, algorithms=["HS256"], audience="gtm-cli-person"
    )
    assert def_payload["exp"] - def_payload["iat"] == 300

    for bad_ttl in ("0", "-5", "901"):
        bad = _run_person_token(
            "mint", "--ttl", bad_ttl, env_overrides={"GTM_GATE_TOKEN_SECRET": SECRET}
        )
        assert bad.returncode == 2, (bad_ttl, bad.returncode, bad.stderr)


# ── OP-T5l ───────────────────────────────────────────────────────────────────


def test_check_reports_phase2_or_a_named_reason(tmp_path: Path) -> None:
    content_root = tmp_path / "content"
    sentinel = content_root / "tidewater" / "dispatch-intents.jsonl"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text('{"keep": true}\n', encoding="utf-8")
    before = sentinel.read_bytes()

    ok_res = _run_person_token(
        "check",
        env_overrides={"GTM_GATE_TOKEN_SECRET": SECRET, "GTM_CONTENT_ROOT": str(content_root)},
    )
    assert ok_res.returncode == 0, (ok_res.stdout, ok_res.stderr)
    lines = ok_res.stdout.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("phase 2 OK"), ok_res.stdout
    assert "eyJ" not in ok_res.stdout and "eyJ" not in ok_res.stderr
    assert sentinel.read_bytes() == before

    miss_res = _run_person_token(
        "check",
        env_overrides={"GTM_CONTENT_ROOT": str(content_root)},
    )
    assert miss_res.returncode == 1
    assert "key_not_set" in miss_res.stderr or "GTM_GATE_TOKEN_SECRET" in miss_res.stderr
