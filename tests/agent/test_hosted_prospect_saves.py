"""A hosted prospecting run can save its results (#415, item 1).

In run c4424323 the sandbox refused every write the prospect step made, so the accounts it found
never reached ``latest.json`` / ``ready-to-load.csv``. The fixes (the run's cwd is its own
workspace tree, a node with declared outputs fails when it saved none) are each tested where they
live. This file asks the end-to-end question those tests do not: with the hosted posture as a
backend run builds it (confinement + ``pack="prospecting"`` + the stage-only rule added since),
does every save the prospect skill's procedure makes still get through the real callback?

Each allow has a refusal twin (another workspace, the repo), so an allow-everything policy fails.
"""

from __future__ import annotations

import asyncio

import pytest

from agent.path_confinement import Confinement
from agent.permissions import make_headless_can_use_tool

WS_A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
WS_B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
PROFILE = "acme"


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "data" / "workspaces"))
    repo = tmp_path / "repo"
    for d in ("plugin/skills/prospect", "packs", "schemas", "gtm_core"):
        (repo / d).mkdir(parents=True)
    roots = {}
    for wid in (WS_A, WS_B):
        root = tmp_path / "data" / "workspaces" / wid
        (root / "content" / PROFILE / "prospects").mkdir(parents=True)
        (root / "profiles" / PROFILE).mkdir(parents=True)
        roots[wid] = root
    confine = Confinement.for_workspace(WS_A, repo)
    denied: list[tuple[str, dict]] = []
    cb = make_headless_can_use_tool(
        on_deny=lambda tool, inp, _d: denied.append((tool, inp)),
        confine=confine,
        pack="prospecting",
        profile=PROFILE,
    )
    return type(
        "H", (), {"cb": cb, "a": roots[WS_A], "b": roots[WS_B], "repo": repo, "denied": denied}
    )


def _allowed(h, tool: str, inp: dict) -> bool:
    result = asyncio.run(h.cb(tool, inp, None))
    return type(result).__name__ == "PermissionResultAllow"


# ── the run-level files Step 10 writes ─────────────────────────────────────────

RUN_FILES = ["latest.json", "ready-to-load.csv", "run_summary.json"]


@pytest.mark.parametrize("name", RUN_FILES)
def test_the_prospect_step_can_write_its_run_files(hosted, name):
    rel = f"content/{PROFILE}/prospects/{name}"
    assert _allowed(hosted, "Write", {"file_path": rel, "content": "{}"}), hosted.denied
    absolute = str(hosted.a / "content" / PROFILE / "prospects" / name)
    assert _allowed(hosted, "Write", {"file_path": absolute, "content": "{}"}), hosted.denied


@pytest.mark.parametrize("name", RUN_FILES)
def test_the_same_file_in_another_workspace_is_refused(hosted, name):
    other = str(hosted.b / "content" / PROFILE / "prospects" / name)
    assert not _allowed(hosted, "Write", {"file_path": other, "content": "{}"})


def test_a_per_account_deliverable_can_be_written(hosted):
    rel = f"content/{PROFILE}/accounts/example-co/dossier.md"
    assert _allowed(hosted, "Write", {"file_path": rel, "content": "# Example Co"}), hosted.denied


def test_the_repo_itself_is_not_writable(hosted):
    assert not _allowed(
        hosted, "Write", {"file_path": str(hosted.repo / "gtm_core" / "x.py"), "content": ""}
    )


# ── the CLIs the skill saves through (SKILL.md Steps 1, 2, 5, 10) ───────────────

SAVE_COMMANDS = [
    f"uv run python -m gtm_core.run_state --profile {PROFILE} start-stage --stage output",
    f"uv run python -m gtm_core.run_state --profile {PROFILE} complete-stage --stage output",
    f'uv run python -m gtm_core.account_folder "Example Co" --profile {PROFILE} --domain example.com',
    f"uv run python -m gtm_core.prospects paths --profile {PROFILE}",
    f"uv run python -m gtm_core.prospects_consolidate accounts-needing-dossier --profile {PROFILE} --eligible-only --limit 50",
    f"uv run python -m gtm_core.prospects_import finalize --profile {PROFILE}",
    f"python -m gtm_core.prospects_import finalize --profile {PROFILE}",
]


@pytest.mark.parametrize("command", SAVE_COMMANDS)
def test_the_skills_save_commands_run_in_a_hosted_prospecting_run(hosted, command):
    assert _allowed(hosted, "Bash", {"command": command}), hosted.denied


def test_a_script_the_run_wrote_into_its_own_content_still_cannot_run(hosted):
    """The positive twin of the CLI allows: tenant code stays refused (CLAUDE.md)."""
    script = hosted.a / "content" / PROFILE / "prospects" / "save.py"
    script.write_text("print('x')")
    assert not _allowed(hosted, "Bash", {"command": f"python {script}"})
