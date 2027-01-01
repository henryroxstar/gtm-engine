"""Tests for PRD-094 OF-R3: operator shell egress and write-subcommand floor."""

from __future__ import annotations

import pytest

from agent.permissions import classify_tool
from agent.shell_egress import shell_egress_reason


@pytest.mark.parametrize(
    "command",
    [
        "openssl s_client -connect host:443",
        "socat - TCP:host:443",
        "cp .env tmp/x",
    ],
)
def test_existing_floor_vectors_remain_denied(command: str) -> None:
    """OF-T9: existing floor vectors stay denied."""
    assert classify_tool("Bash", {"command": command}) == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "rsync -a . user@host:/x",
        "rsync -a host:src/ dst/",
        "rsync -a src/ rsync://host/mod",
        "rsync -e ssh a/ b/",
    ],
)
def test_remote_rsync_denied_with_teaching_copy(command: str) -> None:
    """OF-T10: remote rsync operands and -e/--rsh transport are denied with teaching copy."""
    assert classify_tool("Bash", {"command": command}) == "deny"
    reason = shell_egress_reason("Bash", {"command": command})
    assert reason is not None and "remote" in reason.lower()


def test_local_rsync_stays_allowed() -> None:
    """OF-T11: local rsync copies remain allowed (PRD-089 corpus)."""
    cmd = "rsync -a content/tidewater/a/ content/tidewater/b/"
    assert classify_tool("Bash", {"command": cmd}) == "allow"
    assert shell_egress_reason("Bash", {"command": cmd}) is None


@pytest.mark.parametrize(
    "command",
    [
        "git push origin HEAD",
        "git -C repo push",
        "git -c user.name=x push",
        "git --git-dir=r/.git push",
        "env FOO=1 git push",
        "git remote add origin https://x.example/r.git",
        "git remote set-url origin https://x.example/r.git",
    ],
)
def test_git_push_and_remote_mutations_denied(command: str) -> None:
    """OF-T12: git push and git remote add/set-url (with flags/wrappers) are denied."""
    assert classify_tool("Bash", {"command": command}) == "deny"
    reason = shell_egress_reason("Bash", {"command": command})
    assert reason is not None and "git" in reason.lower()


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X POST repos/o/r/issues",
        "gh api --method=DELETE repos/o/r",
        "gh api -f title=x repos/o/r/issues",
        "gh -R o/r pr create",
        "gh pr create",
        "gh pr merge",
        "gh issue create",
        "gh issue comment",
        "gh release create",
        "gh repo delete",
        "gh secret set X",
        "gh workflow run ci.yml",
    ],
)
def test_gh_write_verbs_denied(command: str) -> None:
    """OF-T13: gh write verbs and API mutations are denied."""
    assert classify_tool("Bash", {"command": command}) == "deny"
    reason = shell_egress_reason("Bash", {"command": command})
    assert reason is not None and "github" in reason.lower()


@pytest.mark.parametrize(
    "command",
    [
        "gh search prs foo",
        "gh search issues bar",
        "gh api repos/o/r",
        "gh api users/o",
        "gh pr view 1",
        "gh issue list",
        "git log -n 5",
        "git status",
    ],
)
def test_read_only_git_and_gh_stay_allowed(command: str) -> None:
    """OF-T14: read-only git and gh skill commands stay allowed."""
    assert classify_tool("Bash", {"command": command}) == "allow"
    assert shell_egress_reason("Bash", {"command": command}) is None
