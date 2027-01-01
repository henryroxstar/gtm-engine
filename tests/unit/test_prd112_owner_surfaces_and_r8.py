"""PRD-112 PR-2 tests: R7a push guard (T-A12), R7b settings sync (T-A8), and R8 R2 scrub (T-A13, §3.B)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent.operator_env import OPERATOR_SHELL_KEEP, operator_env_scrub, operator_session_env
from agent.permissions import classify_tool
from agent.shell_egress import GH_HIGH_BLAST_DENY_PREFIXES, GH_READ_VERBS
from gtm_core.secret_names import WITHHELD_ENV
from tests.conftest import IS_PUBLIC_CUT

REPO = Path(__file__).resolve().parents[2]
SETTINGS_PATH = REPO / ".claude" / "settings.json"
REFUSE_FOREIGN_REMOTE = REPO / "scripts" / "refuse_foreign_remote.sh"


# ── T-A8: settings and invariant sync (R7b) ─────────────────────────────────


def test_t_a8_settings_gh_deny_prefixes_are_outside_gh_read_verbs() -> None:
    """Every `permissions.deny` `Bash(gh ...)` prefix must be outside `GH_READ_VERBS`, and
    `Bash(gh:*)` must remain in `permissions.allow` (PRD-112 D4 / R7b)."""
    settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    deny = set(settings["permissions"]["deny"])

    # Public OSS overlay carries permissions.deny only (no permissions.allow).
    if not IS_PUBLIC_CUT:
        allow = set(settings["permissions"]["allow"])
        assert "Bash(gh:*)" in allow, "PRD D4: daily owner gh use stays in permissions.allow"

    gh_deny_prefixes = [
        rule[len("Bash(") : -len(":*)")]
        for rule in deny
        if rule.startswith("Bash(gh ") and rule.endswith(":*)")
    ]
    assert set(gh_deny_prefixes) == set(GH_HIGH_BLAST_DENY_PREFIXES)
    assert len(gh_deny_prefixes) == 13

    for prefix in gh_deny_prefixes:
        parts = prefix.split()
        assert parts[0] == "gh" and len(parts) >= 3, prefix
        sub, verb = parts[1], parts[2]
        allowed_verbs = GH_READ_VERBS.get(sub)
        if sub in GH_READ_VERBS:
            assert allowed_verbs is not None and verb not in allowed_verbs, (
                f"denied prefix {prefix!r} collides with GH_READ_VERBS[{sub!r}]"
            )
        # Also confirm the runtime classifier refuses every denied prefix.
        assert classify_tool("Bash", {"command": f"{prefix} dummy"}) == "deny", prefix


def test_t_a8_claude_md_invariants_lines_29_and_122_match() -> None:
    """Both CLAUDE.md sentences pinned by PRD-112 T-A8 remain in sync with runtime_invariants.txt."""
    claude_text = " ".join((REPO / "CLAUDE.md").read_text(encoding="utf-8").split())
    lines = (
        (REPO / "tests" / "lint" / "runtime_invariants.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    target_lines = (29,) if IS_PUBLIC_CUT else (29, 122)
    for line_no in target_lines:
        expected = " ".join(lines[line_no - 1].split())
        assert expected in claude_text, f"runtime_invariants.txt:{line_no} missing from CLAUDE.md"


# ── T-A12: push guard (R7a) ─────────────────────────────────────────────────


def _git(
    cwd: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_repo_with_two_remotes(tmp_path: Path) -> tuple[Path, Path, Path]:
    origin = tmp_path / "origin.git"
    foreign = tmp_path / "foreign.git"
    work = tmp_path / "work"
    for bare in (origin, foreign):
        bare.mkdir()
        assert _git(bare, "init", "--bare", "-q").returncode == 0
    work.mkdir()
    assert _git(work, "init", "-q").returncode == 0
    assert _git(work, "config", "user.name", "Test Operator").returncode == 0
    assert _git(work, "config", "user.email", "test@example.invalid").returncode == 0
    (work / "README.md").write_text("hello\n", encoding="utf-8")
    assert _git(work, "add", "README.md").returncode == 0
    assert _git(work, "commit", "-q", "-m", "init").returncode == 0
    assert _git(work, "remote", "add", "origin", str(origin)).returncode == 0
    assert _git(work, "remote", "add", "foreign", str(foreign)).returncode == 0

    # Install a real git pre-push hook delegating to scripts/refuse_foreign_remote.sh with
    # PRE_COMMIT_REMOTE_NAME / PRE_COMMIT_REMOTE_URL (identical to pre-commit's pre-push contract).
    hook = work / ".git" / "hooks" / "pre-push"
    hook.write_text(
        f"#!/usr/bin/env bash\n"
        f"set -euo pipefail\n"
        f'export PRE_COMMIT_REMOTE_NAME="$1"\n'
        f'export PRE_COMMIT_REMOTE_URL="$2"\n'
        f'exec bash "{REFUSE_FOREIGN_REMOTE}"\n',
        encoding="utf-8",
    )
    hook.chmod(0o755)
    return work, origin, foreign


@pytest.mark.private_tree
def test_t_a12_push_guard_blocks_foreign_allows_origin_and_override(tmp_path: Path) -> None:
    """T-A12: foreign remote push is refused (naming remote), origin passes, env override passes."""
    work, _origin, _foreign = _init_repo_with_two_remotes(tmp_path)
    base_env = {k: v for k, v in os.environ.items() if k != "GTM_ALLOW_FOREIGN_REMOTE"}

    # 1. Push to `foreign` is refused and stderr names the remote.
    blocked = _git(work, "push", "foreign", "HEAD:refs/heads/x", env=base_env)
    assert blocked.returncode != 0, blocked.stdout + blocked.stderr
    assert "foreign" in blocked.stderr

    # 2. Push to `origin` reaches the bare origin repo.
    ok_origin = _git(work, "push", "origin", "HEAD:refs/heads/x", env=base_env)
    assert ok_origin.returncode == 0, ok_origin.stdout + ok_origin.stderr

    # 3. Explicit override `GTM_ALLOW_FOREIGN_REMOTE=foreign` allows the foreign push.
    override_env = {**base_env, "GTM_ALLOW_FOREIGN_REMOTE": "foreign"}
    ok_foreign = _git(work, "push", "foreign", "HEAD:refs/heads/x", env=override_env)
    assert ok_foreign.returncode == 0, ok_foreign.stdout + ok_foreign.stderr


@pytest.mark.private_tree
def test_t_a12_separate_export_repo_origin_is_unaffected(tmp_path: Path) -> None:
    """An OSS export workspace is its own git repo pushing to its own `origin`, so the guard passes."""
    export_remote = tmp_path / "public-export.git"
    export_work = tmp_path / "export-work"
    export_remote.mkdir()
    export_work.mkdir()
    assert _git(export_remote, "init", "--bare", "-q").returncode == 0
    assert _git(export_work, "init", "-q").returncode == 0
    assert _git(export_work, "config", "user.name", "Test Operator").returncode == 0
    assert _git(export_work, "config", "user.email", "test@example.invalid").returncode == 0
    (export_work / "README.md").write_text("oss\n", encoding="utf-8")
    assert _git(export_work, "add", "README.md").returncode == 0
    assert _git(export_work, "commit", "-q", "-m", "oss init").returncode == 0
    assert _git(export_work, "remote", "add", "origin", str(export_remote)).returncode == 0

    proc = subprocess.run(
        ["bash", str(REFUSE_FOREIGN_REMOTE)],
        cwd=export_work,
        env={
            **os.environ,
            "PRE_COMMIT_REMOTE_NAME": "origin",
            "PRE_COMMIT_REMOTE_URL": str(export_remote),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


# ── T-A13 & §3.B: R2 storage keys leave the operator shell (R8) ─────────────


def test_t_a13_r2_keys_withheld_from_operator_shell_other_kept_keys_remain() -> None:
    """T-A13: R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY are blanked; remaining kept keys stay."""
    assert "R2_ACCESS_KEY_ID" not in OPERATOR_SHELL_KEEP
    assert "R2_SECRET_ACCESS_KEY" not in OPERATOR_SHELL_KEEP

    parent_env = {
        "R2_ACCESS_KEY_ID": "test-val-a",
        "R2_SECRET_ACCESS_KEY": "test-val-b",
        "FIRECRAWL_API_KEY": "test-val-c",
        "THEIRSTACK_API_KEY": "test-val-d",
        "SENTRY_DSN": "https://user@example.invalid/1",
    }
    scrub = operator_env_scrub(parent_env)
    assert scrub["R2_ACCESS_KEY_ID"] == ""
    assert scrub["R2_SECRET_ACCESS_KEY"] == ""
    withheld = set(scrub.get(WITHHELD_ENV, "").split(","))
    assert {"R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"} <= withheld
    for kept in ("FIRECRAWL_API_KEY", "THEIRSTACK_API_KEY", "SENTRY_DSN"):
        assert kept not in scrub, f"{kept} should stay in OPERATOR_SHELL_KEEP"


def test_t_a13_shell_side_r2_caller_census_is_closed() -> None:
    """T-A13: grep gtm_core/ and plugin/skills/**/scripts/ for r2_client/media_host; closed list."""
    hits: set[str] = set()
    search_roots = [REPO / "gtm_core", *(REPO / "plugin" / "skills").glob("*/scripts")]
    for root in search_roots:
        if not root.is_dir():
            continue
        for py_file in root.rglob("*.py"):
            text = py_file.read_text(encoding="utf-8", errors="ignore")
            if "r2_client" in text or "media_host" in text:
                hits.add(str(py_file.relative_to(REPO)))
    # Closed set: only r2_client.py, media_host.py, and docstring/processor metadata files (zero
    # skill scripts call r2_client or media_host from the operator shell).
    allowed = {
        "gtm_core/r2_client.py",
        "gtm_core/media_host.py",
        "gtm_core/confine.py",
        "gtm_core/processor_tables.py",
        "gtm_core/subprocessors.py",
    }
    assert hits <= allowed, f"unexpected shell-side R2 callers found: {sorted(hits - allowed)}"
    assert not any(h.startswith("plugin/skills/") for h in hits)


def test_section_3b_residual_script_sees_no_r2_keys_in_operator_env(tmp_path: Path) -> None:
    """PRD-112 §3.B: written-and-run script is still `allow` (residual 1), and after R8 its
    operator-scrubbed environment carries no R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY values."""
    script = tmp_path / "x.py"
    script.write_text(
        "import os\n"
        "for k, v in sorted(os.environ.items()):\n"
        "    if k.startswith('R2_') and v:\n"
        "        print(f'{k}={v}')\n",
        encoding="utf-8",
    )
    assert classify_tool("Bash", {"command": f"uv run python {script}"}) == "allow"

    parent_env = {
        "PATH": os.environ.get("PATH", ""),
        "R2_ACCESS_KEY_ID": "test-val-a",
        "R2_SECRET_ACCESS_KEY": "test-val-b",
        "FIRECRAWL_API_KEY": "test-val-c",
    }
    child_env = {**parent_env, **operator_session_env(parent_env, {})}
    proc = subprocess.run(
        [sys.executable, str(script)],
        env=child_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "", f"R2 credential leaked to written script: {proc.stdout!r}"
