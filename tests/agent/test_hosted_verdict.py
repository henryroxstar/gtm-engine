"""HS-T22, HS-T22b, HS-T22c (PRD-086 HS-R5): one verdict per confined session, held at ``PreToolUse`` as
well as at ``can_use_tool``, with one strike ladder and one ``denied`` sink.

The hook polices a closed set (Bash and any tool carrying a ``command``; the file tools when the input
names a path; Grep/Glob with a ``path``) and never answers ``allow``: it denies exactly when
``classify_tool`` would, and returns ``{}`` otherwise, so it can never skip a check the callback makes.
``HS-T22`` compares the hook to ``classify_tool`` by design; the independent proof is ``HS-T23`` (the real
CLI, in ``tests/agent/test_tenant_cli_environment.py``).
"""

from __future__ import annotations

import asyncio
import tomllib
from pathlib import Path

import pytest

pytest.importorskip("claude_agent_sdk")

from agent.path_confinement import Confinement, prepare_workspace_cwd  # noqa: E402
from agent.permissions import classify_tool  # noqa: E402

CORPUS = [
    r["command"]
    for r in tomllib.loads(
        (Path(__file__).parent / "fixtures" / "hosted_shell_escapes.toml").read_text(
            encoding="utf-8"
        )
    )["row"]
]
ALLOWED = (
    "cat content/acme/notes.md",
    "uv run python -m gtm_core.paths",
    "echo $CLAUDE_PLUGIN_ROOT",
)


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.delenv("GTM_WORKSPACES_ROOT", raising=False)
    repo = tmp_path / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-acme", repo)
    c = Confinement.for_workspace("ws-acme", repo, profile_name="acme")
    (c.write_roots[0] / "acme").mkdir(parents=True, exist_ok=True)
    (c.write_roots[0] / "acme" / "notes.md").write_text("x\n")
    return c


class _Sink:
    def __init__(self) -> None:
        self.rows: list[tuple] = []

    def __call__(self, tool_name, tool_input, decision) -> None:
        self.rows.append((tool_name, tool_input, decision))


def _verdict(hosted, sink=None):
    from agent.hosted_verdict import HostedVerdict

    return HostedVerdict(None, "acme", confine=hosted, on_deny=sink or _Sink())


def _hook(v, tool_name, tool_input):
    [matcher] = v.matchers()
    assert matcher.matcher is None
    [hook] = matcher.hooks
    return asyncio.run(hook({"tool_name": tool_name, "tool_input": tool_input}, "t1", None))


def _denied(out: dict) -> bool:
    spec = out.get("hookSpecificOutput") or {}
    return spec.get("permissionDecision") == "deny"


def _calls(hosted):
    other = str(hosted.cwd.parent / "ws-other" / "content" / "x.md")
    yield from (("Bash", {"command": c}) for c in (*CORPUS, *ALLOWED))
    yield "Read", {"file_path": "/etc/hosts"}
    yield "Read", {"file_path": "content/acme/notes.md"}
    yield "Write", {"file_path": "content/acme/history.jsonl", "content": "x"}
    yield "Write", {"file_path": "content/acme/draft.md", "content": "x"}
    yield "Edit", {"file_path": other, "old_string": "a", "new_string": "b"}
    yield "Grep", {"pattern": "x", "path": "/etc"}
    yield "Grep", {"pattern": "x", "path": "content/acme"}
    yield "Glob", {"pattern": "*.md", "path": "/etc"}
    yield "Monitor", {"command": "cat /proc/1/environ"}


def test_hook_and_callback_agree_on_the_policed_corpora(hosted):
    v = _verdict(hosted)
    for tool_name, tool_input in _calls(hosted):
        out = _hook(v, tool_name, tool_input)
        decision = classify_tool(tool_name, tool_input, confine=hosted, profile="acme")
        assert _denied(out) == (decision != "allow"), (tool_name, tool_input, decision, out)


def test_hook_never_answers_allow(hosted):
    v = _verdict(hosted)
    for tool_name, tool_input in _calls(hosted):
        out = _hook(v, tool_name, tool_input)
        assert out == {} or _denied(out), out
        assert (out.get("hookSpecificOutput") or {}).get("permissionDecision") != "allow"


def test_hook_that_raises_denies(hosted, monkeypatch):
    import agent.hosted_verdict as hv

    def boom(*a, **k):
        raise RuntimeError("injected")

    monkeypatch.setattr(hv.permissions, "classify_tool", boom)
    sink = _Sink()
    out = _hook(_verdict(hosted, sink), "Bash", {"command": "cat content/acme/notes.md"})
    assert _denied(out)
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason.startswith("DENIED: this call could not be checked")
    assert sink.rows == [("Bash", {"command": "cat content/acme/notes.md"}, "deny")]


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Agent", {"description": "helper", "prompt": "do it"}),
        ("Task", {"description": "helper", "prompt": "do it"}),
        ("Grep", {"pattern": "x"}),
        ("Glob", {"pattern": "*.md"}),
        ("Skill", {"skill": "prospect"}),
        ("TodoWrite", {"todos": []}),
        ("WebFetch", {"url": "https://x.example"}),
        ("mcp__rocketreach__person_lookup", {"name": "x"}),
        ("Read", {}),
    ],
)
def test_hook_gives_no_decision_outside_the_policed_set(hosted, tool_name, tool_input):
    """HS-T22b. Oracle: the review's measured verdicts (``Agent`` escalate, path-less Grep/Glob deny
    under classify_tool), which a hook over every tool would have turned into refusals."""
    assert _hook(_verdict(hosted), tool_name, tool_input) == {}


def test_one_ladder_one_denied_row(hosted):
    """HS-T22c: one hook-denied call writes one row; the ladder is shared with the callback."""
    from agent.permissions import GLOBAL_STRIKE_LIMIT, STRIKE_LIMIT

    sink = _Sink()
    v = _verdict(hosted, sink)
    _hook(v, "Bash", {"command": "echo $ANTHROPIC_API_KEY"})
    assert len(sink.rows) == 1
    for _ in range(STRIKE_LIMIT - 1):
        out = _hook(v, "Bash", {"command": "echo $ANTHROPIC_API_KEY"})
    text = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert text.startswith(f"STOP: this run's shell has refused this command {STRIKE_LIMIT} times")

    sink2 = _Sink()
    v2 = _verdict(hosted, sink2)
    for cmd in CORPUS[: GLOBAL_STRIKE_LIMIT - 1]:
        _hook(v2, "Bash", {"command": cmd})
    result = asyncio.run(v2.can_use_tool("Agent", {"prompt": "x"}, None))  # a non-policed denial
    assert result.message.startswith(
        f"STOP: this run has had {GLOBAL_STRIKE_LIMIT} tool calls refused"
    )
    assert len(sink2.rows) == GLOBAL_STRIKE_LIMIT  # one row each, none twice


def test_a_sink_that_raises_never_changes_the_decision(hosted):
    def broken(*a):
        raise OSError("disk full")

    out = _hook(_verdict(hosted, broken), "Bash", {"command": "set"})
    assert _denied(out)


@pytest.mark.private_tree  # borrows _tenant_cfg from tests/agent/test_tenant_transcripts.py, which the cut withholds
def test_build_agent_options_registers_both_halves_from_one_verdict(tmp_path, monkeypatch):
    from agent.session import build_agent_options
    from tests.agent.test_tenant_transcripts import _tenant_cfg

    cfg = _tenant_cfg(tmp_path, monkeypatch)
    tree = Path(cfg.content_root).parent
    c = Confinement(
        read_roots=(tree,), write_roots=(tree / "content",), cwd=tree, workspace_id=tree.name
    )
    v = _verdict(c)
    opts = build_agent_options(cfg, "acme", hosted_verdict=v, hosted_workspace=True, cwd=tree)
    assert opts.can_use_tool is v.can_use_tool
    pre = opts.hooks["PreToolUse"]
    assert pre[-1] is v.matchers()[0] or pre[-1].hooks == v.matchers()[0].hooks
    assert len(pre) >= 2  # after the existing hooks (the helper-launch limit is first)
    with pytest.raises(ValueError, match="hosted_verdict"):
        build_agent_options(
            cfg,
            "acme",
            hosted_verdict=v,
            can_use_tool=v.can_use_tool,
            hosted_workspace=True,
            cwd=tree,
        )
