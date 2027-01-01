"""The stage-only rule holds where ``can_use_tool`` is never asked (issue #412).

The project's ``.claude/settings.json`` allows ``Write``, ``Edit`` and ``Bash(uv run python -m:*)``; a call a
rule allows never reaches the callback, so the run's own Bash allowlist and file-write rule have to live in a
``PreToolUse`` hook as well.
"""

from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("claude_agent_sdk")

from agent import pipeline_executor as pe  # noqa: E402
from agent import session  # noqa: E402
from agent.permissions import classify_tool  # noqa: E402
from agent.stage_only_hook import make_stage_only_hook  # noqa: E402

PROFILE = "acme"
PRODUCT = "gamma"
PACK = "product-intake"
INTAKE = f"content/{PROFILE}/material-intake/{PACK}/{PRODUCT}"
STAGE = (
    "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
    f"--topic claims.toml --from {INTAKE}/claims.toml"
)
PROMOTE = (
    "uv run python -m gtm_core.knowledge_staging promote --profile acme --product gamma "
    "--topic claims.toml"
)


def _call(hook, tool: str, **tool_input) -> dict:
    return asyncio.run(hook({"tool_name": tool, "tool_input": tool_input}, "toolu_1", None))


def _denied(result: dict) -> bool:
    return (result.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def _hook(pack: str = PACK, on_deny=None):
    return make_stage_only_hook(pack, PRODUCT, PROFILE, on_deny)


def test_the_hook_denies_a_promote_and_allows_staging():
    hook = _hook()
    assert _denied(_call(hook, "Bash", command=PROMOTE))
    assert _call(hook, "Bash", command=STAGE) == {}


@pytest.mark.parametrize(
    "path",
    [
        "gtm_core/knowledge_staging.py",
        "/work/repo/gtm_core/messaging/__init__.py",
        "agent/permissions.py",
        "/tmp/claims.candidate.toml",
        "tmp/x.py",
        f"{INTAKE}/../../../../gtm_core/x.py",
        "content/other/material-intake/x.md",
        "content/acme/material-intake",
        "profiles/acme/PROFILE.md",
    ],
)
def test_a_file_write_outside_the_intake_folder_is_denied(path):
    hook = _hook()
    for tool in ("Write", "Edit", "MultiEdit"):
        assert _denied(_call(hook, tool, file_path=path)), (tool, path)
    assert _denied(_call(hook, "NotebookEdit", notebook_path=path))


@pytest.mark.parametrize(
    "path", [f"{INTAKE}/claims.toml", f"/data/workspaces/w1/{INTAKE}/notes.md"]
)
def test_a_file_write_into_the_intake_folder_is_allowed(path):
    assert _call(_hook(), "Write", file_path=path) == {}


def test_the_hook_does_nothing_for_another_pack():
    hook = _hook(pack="prospect")
    assert _call(hook, "Bash", command=PROMOTE) == {}
    assert _call(hook, "Write", file_path="gtm_core/x.py") == {}


def test_a_denial_reaches_the_sink_and_a_failing_sink_still_denies():
    seen: list = []
    assert _denied(_call(_hook(on_deny=lambda *a: seen.append(a)), "Bash", command=PROMOTE))
    assert seen and seen[0][0] == "Bash" and seen[0][2] == "deny"

    def boom(*_a):
        raise OSError("ledger locked")

    assert _denied(_call(_hook(on_deny=boom), "Bash", command=PROMOTE))


def test_a_malformed_event_never_raises():
    hook = _hook()
    for bad in ({}, {"tool_name": "Write"}, {"tool_name": "Bash", "tool_input": "x"}, "x", None):
        asyncio.run(hook(bad, None, None))


def test_the_callback_and_the_hook_agree_on_a_write():
    for path in ("gtm_core/x.py", f"{INTAKE}/claims.toml"):
        callback = classify_tool(
            "Write", {"file_path": path}, pack=PACK, product=PRODUCT, profile=PROFILE
        )
        assert (callback == "deny") == _denied(_call(_hook(), "Write", file_path=path)), path


def _stage_only_hook(options):
    for m in options.hooks["PreToolUse"]:
        for fn in m.hooks:
            if getattr(fn, "__module__", "") == "agent.stage_only_hook":
                return fn
    return None


def test_options_for_a_stage_only_run_carry_the_hook_and_others_do_not(cfg):
    plain = session.build_agent_options(cfg, PROFILE)
    assert _stage_only_hook(plain) is None
    options = session.build_agent_options(cfg, PROFILE, stage_only=(PACK, PRODUCT, PROFILE))
    hook = _stage_only_hook(options)
    assert hook is not None
    assert _denied(_call(hook, "Write", file_path="gtm_core/x.py"))
    assert _call(hook, "Bash", command=STAGE) == {}


def test_a_denial_by_the_hook_is_ledgered(cfg):
    options = session.build_agent_options(cfg, PROFILE, stage_only=(PACK, PRODUCT, PROFILE))
    hook = _stage_only_hook(options)
    assert hook is not None
    _call(hook, "Bash", command=PROMOTE)
    rows = [
        json.loads(line)
        for line in (cfg.content_root / PROFILE / "denials.jsonl").read_text().splitlines()
    ]
    assert rows and rows[-1]["source"] == "stage-only" and rows[-1]["tool"] == "Bash"


def test_the_pack_executor_hands_the_run_to_build_agent_options(monkeypatch, tmp_path):
    """A stage-only pack's options get the hook input; another pack's do not."""
    import dataclasses
    from pathlib import Path
    from types import SimpleNamespace

    from claude_agent_sdk import ResultMessage

    from agent.packs import make_executor_from_pack
    from gtm_core.packs.loader import load_pack_graph

    repo = Path(__file__).resolve().parents[2]
    got: dict = {}

    def fake_options(*_a, **kw):
        got.update(kw)
        return object()

    async def fake_stream(*_a, **_k):
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
        )

    monkeypatch.setattr(pe, "build_agent_options", fake_options)
    monkeypatch.setattr(pe, "stream_brain_messages", fake_stream)
    base = load_pack_graph(repo / "packs" / "marketing" / "graphs" / "linkedin-post.toml")
    run_cfg = SimpleNamespace(repo_root=repo, content_root=tmp_path / "content")
    for pack, expect in ((PACK, True), ("marketing", False)):
        got.clear()
        graph = dataclasses.replace(base, pack=pack)
        asyncio.run(make_executor_from_pack(run_cfg, PROFILE, graph)(graph.nodes[0].id, {}))
        assert (got["stage_only"] is not None) is expect, pack
        if expect:
            assert got["stage_only"][0] == PACK
            assert got["stage_only"][2] == PROFILE
