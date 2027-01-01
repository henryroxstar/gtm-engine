"""The laptop session runs the destructive-command classifier as a PreToolUse hook (PRD-075 A1-R21, D-I).

``.claude/settings.json`` denies the destructive commands by literal prefix, which a different
spelling (``cd agent && python -m onboard_cli delete-company``, ``uv run --directory agent ...``)
walks past. The hook asks the same function the headless classifier asks, so the interactive session
refuses what a headless run is refused. It affects only commands ``DESTRUCTIVE_COMMANDS`` already
denies. ``agent/session.py`` loads project settings, so it also runs in a headless operator run: one
more floor under the classifier, which is intended.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / ".claude" / "hooks" / "destructive_guard.py"
COMMAND = (
    '[ -f "$CLAUDE_PROJECT_DIR/.claude/hooks/destructive_guard.py" ] || exit 0; '
    'uv run python "$CLAUDE_PROJECT_DIR/.claude/hooks/destructive_guard.py" || exit 2'
)

DESTRUCTIVE = [
    "uv run --directory agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "env -C agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "cd agent && python -m onboard_cli delete-company --profile acme --confirm Acme",
    "cd gtm_core && python -m packs.tenant narrow --profile acme",
]


def _run(event: dict | str) -> subprocess.CompletedProcess[str]:
    payload = event if isinstance(event, str) else json.dumps(event)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(REPO)}
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO,
        timeout=10,
        check=False,
    )


def _bash(command: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.mark.parametrize("command", DESTRUCTIVE)
@pytest.mark.private_tree
def test_a_destructive_command_is_blocked_with_a_one_line_reason(command):
    done = _run(_bash(command))
    assert done.returncode == 2, done.stderr
    assert len(done.stderr.strip().splitlines()) == 1 and "DENIED" in done.stderr


@pytest.mark.parametrize("command", ["git status", "uv run python -m gtm_core.resolve_knowledge x"])
@pytest.mark.private_tree
def test_an_ordinary_command_passes(command):
    done = _run(_bash(command))
    assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.private_tree
def test_only_shell_tool_calls_are_judged():
    event = {"tool_name": "Read", "tool_input": {"command": DESTRUCTIVE[0]}}
    assert _run(event).returncode == 0


def test_the_headless_classifier_refuses_a_destructive_monitor_call_and_names_why():
    """``Monitor`` is in ``_ALWAYS_ALLOW``; the destructive check runs before that allow."""
    from agent.permissions import UNREADABLE_COMMAND_MESSAGE, classify_tool, unreadable_command

    assert classify_tool("Monitor", {"command": DESTRUCTIVE[0]}) == "deny"
    assert classify_tool("Monitor", {"command": "tail -f run.log"}) == "allow"
    padded = _past_the_normaliser("git status")[0]
    assert unreadable_command("Bash", {"command": padded})
    assert "could not be checked" in UNREADABLE_COMMAND_MESSAGE
    assert not unreadable_command("Read", {"file_path": "x"})


@pytest.mark.parametrize("raw", ["", "not json", "[]", '{"tool_name": "Bash"}'])
@pytest.mark.private_tree
def test_an_unreadable_event_is_allowed_not_wedged(raw):
    assert _run(raw).returncode == 0


def _past_the_normaliser(command: str) -> list[str]:
    """Two shapes ``agent.shell_normalise.normalise`` refuses to read (it returns None): past the
    length cap, and nested past the depth cap. Built at run time from the fixtures above."""
    from agent.shell_normalise import MAX_COMMAND_LENGTH, MAX_NESTING

    long = f"{command} #{'x' * (MAX_COMMAND_LENGTH + 1)}"
    deep = "$(" * (MAX_NESTING + 2) + command + ")" * (MAX_NESTING + 2)
    return [long, deep]


@pytest.mark.parametrize("shape", [0, 1], ids=["too-long", "too-deep"])
@pytest.mark.parametrize("command", [DESTRUCTIVE[0], "git status"])
@pytest.mark.private_tree
def test_a_command_the_normaliser_cannot_read_is_denied_not_allowed(command, shape):
    """An un-normalisable command used to come back "not destructive" (exit 0), on the assumption that
    the Bash classifier would deny it; settings allow rules skip that classifier, so the padded form of
    a company delete walked past the hook. Unreadable now means denied, whatever the command."""
    done = _run(_bash(_past_the_normaliser(command)[shape]))
    assert done.returncode == 2, done.stderr
    assert len(done.stderr.strip().splitlines()) == 1 and "DENIED" in done.stderr


@pytest.mark.private_tree
def test_a_classifier_error_on_a_bash_call_is_denied_not_allowed(monkeypatch, capsys):
    """The headless classifier denies on any exception; the hook must not answer "allow" instead."""
    import importlib.util

    import agent.permissions as perms

    spec = importlib.util.spec_from_file_location("destructive_guard_under_test", HOOK)
    assert spec and spec.loader
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)

    def boom(_command):
        raise RuntimeError("classifier broke")

    monkeypatch.setattr(perms, "destructive_command", boom)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(_bash("git status"))))
    assert hook.main() == 2
    assert "DENIED" in capsys.readouterr().err


@pytest.mark.parametrize("matcher", ["Bash", "Monitor"])
@pytest.mark.private_tree
def test_settings_register_the_hook_on_each_shell_tool_with_a_ten_second_timeout(matcher):
    """``Monitor`` runs a shell command exactly as ``Bash`` does, so it gets the same hook. The command
    ends ``|| exit 2`` because only exit 2 blocks: a uv failure (127) or a crash (1) would allow."""
    settings = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    groups = [g for g in settings["hooks"]["PreToolUse"] if g["matcher"] == matcher]
    hooks = [h for g in groups for h in g["hooks"] if h["command"] == COMMAND]
    assert len(hooks) == 1, f"register the destructive-guard hook on the {matcher} matcher"
    assert hooks[0]["type"] == "command" and hooks[0]["timeout"] == 10


@pytest.mark.private_tree
def test_a_destructive_monitor_command_is_blocked():
    done = _run({"tool_name": "Monitor", "tool_input": {"command": DESTRUCTIVE[0]}})
    assert done.returncode == 2, done.stderr


@pytest.mark.private_tree
def test_the_settings_wrapper_turns_a_failed_guard_into_a_block(tmp_path):
    """A guard that cannot start (uv missing, Python dying before the try) must block, not allow."""
    fake = tmp_path / ".claude" / "hooks"
    fake.mkdir(parents=True)
    (fake / "destructive_guard.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    done = subprocess.run(
        ["bash", "-c", COMMAND],
        input=json.dumps(_bash("git status")),
        capture_output=True,
        text=True,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)},
        cwd=REPO,
        timeout=30,
        check=False,
    )
    assert done.returncode == 2
