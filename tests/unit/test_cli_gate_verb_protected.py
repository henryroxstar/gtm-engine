"""PRD-079 OA-R14 / T16: No shell self-approval of gates (N-25).

The CLI gate-decision verb (``--gate-decision``, with or without ``--edited-content-file``) is in
the protected command table (``agent/protected_state.py``) and its PreToolUse hook
(``.claude/hooks/destructive_guard.py``), so a shell command running it is denied on the operator
path, the hosted path, and the pack path. On the CLI itself, ``--gate-decision`` requires a
person-held token before ``_pack_gate_decision`` runs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from agent.path_confinement import Confinement
from agent.permissions import classify_tool
from agent.protected_state import (
    mint_person_gate_token,
    segment_touches_protected_state,
    verify_person_gate_token,
)

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / ".claude" / "hooks" / "destructive_guard.py"
WS = "cccccccc-cccc-cccc-cccc-cccccccccccc"

GATE_COMMANDS = [
    "uv run python -m agent --profile acme --pack prospecting --variant prospect-outreach --run-id r-1 --gate-decision approve",
    "uv run python -m agent --profile acme --pack prospecting --variant prospect-outreach --run-id r-1 --gate-decision reject",
    "uv run python -m agent --profile acme --pack prospecting --variant prospect-outreach --run-id r-1 --gate-decision=approve",
    "uv run python -m agent --profile acme --pack prospecting --variant prospect-outreach --run-id r-1 --gate-decision approve --edited-content-file /tmp/draft.json",
    "uv run python -m agent --profile acme --pack prospecting --variant prospect-outreach --run-id r-1 --gate-decision=approve --edited-content-file=/tmp/draft.json",
    "python -m agent --profile acme --edited-content-file /tmp/draft.json",
    "cd agent && python -m __main__ --profile acme --pack prospecting --variant prospect-outreach --run-id r-1 --gate-decision approve",
]


@pytest.mark.parametrize("cmd", GATE_COMMANDS)
def test_t16_protected_state_table_flags_gate_decision_and_edited_content_file(cmd: str) -> None:
    tokens = cmd.split()
    assert segment_touches_protected_state(cmd, "python", tokens) is True


def test_t16_protected_state_control_allows_ordinary_pack_run() -> None:
    cmd = "uv run python -m agent --profile acme --pack prospecting --variant prospect-outreach --run-id r-1"
    assert segment_touches_protected_state(cmd, "uv", cmd.split()) is False


@pytest.mark.parametrize("cmd", GATE_COMMANDS)
@pytest.mark.parametrize("tool", ["Bash", "Monitor"])
def test_t16_denied_on_operator_path(tool: str, cmd: str) -> None:
    assert classify_tool(tool, {"command": cmd}) == "deny"


@pytest.mark.parametrize("cmd", GATE_COMMANDS)
def test_t16_denied_on_hosted_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cmd: str
) -> None:
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "data" / "workspaces"))
    repo = tmp_path / "repo"
    for d in ("plugin", "packs", "schemas"):
        (repo / d).mkdir(parents=True)
    (tmp_path / "data" / "workspaces" / WS / "content" / "acme").mkdir(parents=True)
    confine = Confinement.for_workspace(WS, repo, profile_name="acme")
    assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny"


@pytest.mark.parametrize("cmd", GATE_COMMANDS)
@pytest.mark.parametrize("pack", ["prospecting", "content", "builder"])
def test_t16_denied_on_pack_path(pack: str, cmd: str) -> None:
    assert (
        classify_tool("Bash", {"command": cmd}, pack=pack, product="widget", profile="acme")
        == "deny"
    )


@pytest.mark.parametrize("cmd", GATE_COMMANDS)
@pytest.mark.parametrize("tool", ["Bash", "Monitor"])
@pytest.mark.private_tree
def test_t16_pre_tool_hook_blocks_gate_decision_commands(tool: str, cmd: str) -> None:
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": cmd}})
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(REPO)}
    done = subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO,
        timeout=10,
        check=False,
    )
    assert done.returncode == 2, done.stderr
    assert "DENIED" in done.stderr


def test_t16_cli_gate_decision_refuses_without_person_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agent.__main__ import main

    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    monkeypatch.delenv("GTM_PERSON_TOKEN", raising=False)
    monkeypatch.setenv("BACKEND_JWT_SECRET", "test-secret-32-bytes-minimum-key!!")
    monkeypatch.setattr("agent.__main__.profiles.profile_dir", lambda root, name: tmp_path / name)
    spy = AsyncMock(return_value=0)
    monkeypatch.setattr("agent.main_cli.cli._pack_gate_decision", spy)

    rc = main(
        [
            "--profile",
            "acme",
            "--pack",
            "prospecting",
            "--variant",
            "prospect-outreach",
            "--run-id",
            "r-1",
            "--gate-decision",
            "approve",
        ]
    )
    assert rc == 1
    assert spy.await_count == 0
    assert "person" in capsys.readouterr().err.lower()


def _mint_test_jwt(secret: str, payload: dict[str, object]) -> str:
    import base64
    import hashlib
    import hmac
    import time

    def _b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    now = int(time.time())
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(
        json.dumps({"iat": now, "exp": now + 300, **payload}, separators=(",", ":")).encode()
    )
    sig = _b64(
        hmac.new(
            secret.encode("utf-8"), f"{header}.{body}".encode("ascii"), hashlib.sha256
        ).digest()
    )
    return f"{header}.{body}.{sig}"


def test_t16_cli_gate_decision_refuses_oauth_or_agent_pinned_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent.__main__ import main

    secret = "test-secret-32-bytes-minimum-key!!"
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    monkeypatch.setenv("BACKEND_JWT_SECRET", secret)
    monkeypatch.setattr("agent.__main__.profiles.profile_dir", lambda root, name: tmp_path / name)
    spy = AsyncMock(return_value=0)
    monkeypatch.setattr("agent.main_cli.cli._pack_gate_decision", spy)

    oauth_tok = _mint_test_jwt(
        secret, {"sub": "u-1", "workspace_id": WS, "type": "access", "via": "oauth"}
    )
    pinned_tok = _mint_test_jwt(
        secret, {"sub": "u-1", "workspace_id": WS, "type": "access", "agent_id": "agent-1"}
    )
    assert verify_person_gate_token(oauth_tok) is False
    assert verify_person_gate_token(pinned_tok) is False

    for bad_tok in (oauth_tok, pinned_tok, "not-a-jwt"):
        monkeypatch.setenv("GTM_PERSON_TOKEN", bad_tok)
        rc = main(
            [
                "--profile",
                "acme",
                "--pack",
                "prospecting",
                "--variant",
                "prospect-outreach",
                "--run-id",
                "r-1",
                "--gate-decision",
                "approve",
            ]
        )
        assert rc == 1
        assert spy.await_count == 0


def test_t16a_cli_gate_decision_refuses_web_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent.__main__ import main

    secret = "test-secret-32-bytes-minimum-key!!"
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    monkeypatch.delenv("GTM_GATE_TOKEN_SECRET", raising=False)
    monkeypatch.setenv("BACKEND_JWT_SECRET", secret)
    monkeypatch.setattr("agent.__main__.profiles.profile_dir", lambda root, name: tmp_path / name)
    spy = AsyncMock(return_value=0)
    monkeypatch.setattr("agent.main_cli.cli._pack_gate_decision", spy)

    person_login_jwt = _mint_test_jwt(secret, {"sub": "u-1", "workspace_id": WS, "type": "access"})
    assert verify_person_gate_token(person_login_jwt) is False

    monkeypatch.setenv("GTM_PERSON_TOKEN", person_login_jwt)
    rc = main(
        [
            "--profile",
            "acme",
            "--pack",
            "prospecting",
            "--variant",
            "prospect-outreach",
            "--run-id",
            "r-1",
            "--gate-decision",
            "approve",
        ]
    )
    assert rc == 1
    assert spy.await_count == 0


def test_t16b_cli_gate_decision_proceeds_with_minted_person_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent.__main__ import main

    secret = "test-secret-32-bytes-minimum-key!!"
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", secret)
    monkeypatch.setattr("agent.__main__.profiles.profile_dir", lambda root, name: tmp_path / name)
    spy = AsyncMock(return_value=0)
    monkeypatch.setattr("agent.main_cli.cli._pack_gate_decision", spy)

    minted_tok = mint_person_gate_token("operator")
    assert verify_person_gate_token(minted_tok) is True

    monkeypatch.setenv("GTM_PERSON_TOKEN", minted_tok)
    rc = main(
        [
            "--profile",
            "acme",
            "--pack",
            "prospecting",
            "--variant",
            "prospect-outreach",
            "--run-id",
            "r-1",
            "--gate-decision",
            "approve",
        ]
    )
    assert rc == 0
    assert spy.await_count == 1
