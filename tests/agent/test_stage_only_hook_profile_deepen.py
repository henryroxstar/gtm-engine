"""The stage-only PreToolUse hook holds for a profile-deepen pack run, as it does for product-intake.

Companion to ``test_stage_only_hook.py``: a promote is denied, staging is allowed, and the file-write
tools may write only beneath the run's own ``content/<profile>/.runs/profile-deepen/``.
"""

from __future__ import annotations

import asyncio

import pytest

from agent.stage_only_hook import make_stage_only_hook

PROFILE = "acme"
PRODUCT = "gamma"
PACK = "profile-deepen"
RUNS = f"content/{PROFILE}/.runs/profile-deepen"
STAGE = (
    "uv run python -m gtm_core.knowledge_staging stage --profile acme "
    f"--topic competitors.toml --from {RUNS}/competitors.toml"
)
PROMOTE_ALL = "uv run python -m gtm_core.knowledge_staging promote --profile acme --all --source profile-deepen"


def _call(hook, tool: str, **tool_input) -> dict:
    return asyncio.run(hook({"tool_name": tool, "tool_input": tool_input}, "toolu_1", None))


def _denied(result: dict) -> bool:
    return (result.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def _hook(pack: str = PACK):
    return make_stage_only_hook(pack, PRODUCT, PROFILE, None)


def test_the_hook_denies_promote_all_and_allows_staging():
    hook = _hook()
    assert _denied(_call(hook, "Bash", command=PROMOTE_ALL))
    assert _call(hook, "Bash", command=STAGE) == {}


@pytest.mark.parametrize(
    "path",
    [
        "profiles/acme/knowledge/competitors.toml",
        "content/acme/knowledge-staging/competitors.toml",
        "content/acme/.snapshots/knowledge/competitors.toml",
        "content/acme/material-intake/x.md",
        "content/other/.runs/profile-deepen/x.md",
        f"{RUNS}/../../../../gtm_core/x.py",
        RUNS,
        "gtm_core/x.py",
    ],
)
def test_a_file_write_outside_the_run_folder_is_denied(path):
    hook = _hook()
    for tool in ("Write", "Edit", "MultiEdit"):
        assert _denied(_call(hook, tool, file_path=path)), (tool, path)


@pytest.mark.parametrize(
    "path", [f"{RUNS}/competitors.toml", f"/data/workspaces/w1/{RUNS}/commercial/pricing.toml"]
)
def test_a_file_write_into_the_run_folder_is_allowed(path):
    assert _call(_hook(), "Write", file_path=path) == {}


def test_the_hook_does_nothing_for_knowledge_refresh():
    hook = _hook(pack="knowledge-refresh")
    assert _call(hook, "Bash", command=PROMOTE_ALL) == {}
    assert _call(hook, "Write", file_path="gtm_core/x.py") == {}
