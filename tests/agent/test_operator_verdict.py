"""OP-T1*, OP-T5f, OP-T5j (PRD-089 OP-R1, OP-R5 item 6): operator verdict hook & env blanking."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("claude_agent_sdk")

from agent import permissions  # noqa: E402
from agent.config import Config  # noqa: E402
from agent.denial_log import make_denial_sink  # noqa: E402
from agent.path_confinement import Confinement, prepare_workspace_cwd  # noqa: E402
from agent.protected_state import (  # noqa: E402
    MENTIONS_PROTECTED_MESSAGE,
    mint_person_gate_token,
    verify_person_gate_token,
)
from agent.session import AgentSession, _tenant_env, build_agent_options  # noqa: E402
from gtm_core.capture_manifest import CaptureGate, CaptureManifest  # noqa: E402
from tests.agent.protected_state_cases import (  # noqa: E402
    BYPASS,
    GATE_CMD,
    M7_MODULE_COMMANDS,
    M8_MENTIONS,
    M15_ALLOW_CALLS,
    M15_DENY_CALLS,
    PRD090_VAULT_STATUS_DIRECT,
    PRD090_VAULT_STATUS_HOST,
    PROTECTED_FILE_CASES,
    SETTLE_CLI,
    SHELL_CONTROLS,
    _file_input,
)

REPO = Path(__file__).resolve().parents[2]
P = "content/tidewater"
BRAIN_KIND_COPY = {
    "witness": (
        "DENIED (permanent): only the erasure code writes this file, when a person is erased. "
        "Do not retry it or look for another route; tell the person what you were trying to do."
    ),
    "accepted_gaps": (
        "DENIED (permanent): a person writes this file by hand in their own editor. "
        "Tell the person which gap you found; do not write it."
    ),
    "intent": (
        "DENIED (permanent): a person settles a send whose outcome is unknown, with the buttons in "
        "Telegram or in the app. Tell the person what you found; do not retry."
    ),
    "cockpit": (
        "DENIED (permanent): only the cockpit writes this file. "
        "Do not retry it; report what you were trying to do."
    ),
    "ledger": (
        "DENIED (permanent): these ledgers are append-only and written only by engine Python "
        "(gtm_core.ledgers / gtm_core.suppression). Read with cat or grep, or run the verify CLIs "
        "(gtm_core.ledger_verify / gtm_core.suppression verify)."
    ),
}


def _op_cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    content_root = tmp_path / "content"
    profiles_root = tmp_path / "profiles"
    (content_root / "tidewater").mkdir(parents=True, exist_ok=True)
    (profiles_root / "tidewater").mkdir(parents=True, exist_ok=True)
    (profiles_root / "tidewater" / "SOUL.md").write_text("# tidewater\n", encoding="utf-8")
    (profiles_root / "tidewater" / "PROFILE.md").write_text("# tidewater\n", encoding="utf-8")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content_root))
    return Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=content_root,
        profiles_root=profiles_root,
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )


def _find_operator_verdict_hooks(options) -> list:
    matchers = (options.hooks or {}).get("PreToolUse", [])
    hooks = []
    for matcher in matchers:
        for fn in matcher.hooks:
            qname = getattr(fn, "__qualname__", "")
            mod = getattr(fn, "__module__", "")
            if mod == "agent.operator_verdict" or "operator_verdict" in qname:
                hooks.append((matcher, fn))
    return hooks


def _get_hook(options):
    found = _find_operator_verdict_hooks(options)
    assert len(found) == 1, f"expected 1 operator_verdict hook, got {found!r}"
    return found[0][1]


def _run_hook(hook, tool_name: str, tool_input: dict) -> dict:
    return asyncio.run(hook({"tool_name": tool_name, "tool_input": tool_input}, "tool-use-1", None))


def _has_allow_decision(obj) -> bool:
    if isinstance(obj, dict):
        if obj.get("permissionDecision") == "allow":
            return True
        return any(_has_allow_decision(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_allow_decision(x) for x in obj)
    return False


def _denial_rows(cfg: Config, profile: str = "tidewater") -> list[dict]:
    p = cfg.content_root / profile / "denials.jsonl"
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _cockpit_options(cfg: Config, *, notify=None, ask=None):
    async def _noop(*_a, **_kw):
        return None

    cb = permissions.make_cockpit_can_use_tool(
        notify=notify or _noop,
        on_deny=make_denial_sink(cfg, "tidewater", "cockpit"),
        ask=ask,
    )
    sess = AgentSession(cfg, "tidewater", can_use_tool=cb)
    captured = {}

    class _FakeClient:
        def __init__(self, *, options):
            captured["options"] = options

        async def connect(self):
            return None

    with patch("claude_agent_sdk.ClaudeSDKClient", _FakeClient):
        asyncio.run(sess.connect())
    return captured["options"], cb


def _assert_ledger_valid(denials_path: Path) -> None:
    res = subprocess.run(
        [sys.executable, "-m", "gtm_core.ledger_verify", str(denials_path)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"ledger_verify failed: {res.stdout}\n{res.stderr}"


# ── OP-T1a ───────────────────────────────────────────────────────────────────


def test_an_operator_session_denies_protected_state_before_any_allow_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)

    rows: list[tuple[str, dict, str]] = []
    for tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        for path, kind in PROTECTED_FILE_CASES:
            rows.append((tool_name, _file_input(tool_name, path), kind))
    for shell_tool in ("Bash", "Monitor"):
        rows.append(
            (shell_tool, {"command": f"{SETTLE_CLI} resolve b-0123456789ab --not-sent"}, "intent")
        )

    for tool_name, tool_input, kind in rows:
        # Fresh build per row so per-session GLOBAL_STRIKE_LIMIT does not rewrite copy at row 6.
        headless_opts = build_agent_options(cfg, "tidewater")
        cockpit_opts, _ = _cockpit_options(cfg)
        headless_hook = _get_hook(headless_opts)
        cockpit_hook = _get_hook(cockpit_opts)
        out_h = _run_hook(headless_hook, tool_name, tool_input)
        out_c = _run_hook(cockpit_hook, tool_name, tool_input)
        expected = BRAIN_KIND_COPY[kind]
        for label, out in (("headless", out_h), ("cockpit", out_c)):
            spec = out.get("hookSpecificOutput") or {}
            assert spec.get("permissionDecision") == "deny", f"{label} missed {tool_name}: {out}"
            reason = spec.get("permissionDecisionReason") or ""
            assert reason == expected, f"{label} reason mismatch: {reason!r}"
            assert "gtm_core.erasure" not in reason
            assert not _has_allow_decision(out)

        # No hook in PreToolUse ever answers allow.
        for opts in (headless_opts, cockpit_opts):
            for matcher in opts.hooks.get("PreToolUse", []):
                for fn in matcher.hooks:
                    if fn not in (headless_hook, cockpit_hook):
                        res = asyncio.run(
                            fn({"tool_name": tool_name, "tool_input": tool_input}, "t1", None)
                        )
                        assert not _has_allow_decision(res)

    # M8 mention gets its dedicated message on both builds (assert literal copy, not imported constant).
    mention_out_h = _run_hook(
        _get_hook(build_agent_options(cfg, "tidewater")), "Bash", {"command": M8_MENTIONS[0]}
    )
    cockpit_m, _ = _cockpit_options(cfg)
    mention_out_c = _run_hook(_get_hook(cockpit_m), "Bash", {"command": M8_MENTIONS[0]})
    expected_mentions_msg = (
        "DENIED: this command names a file only the engine writes, with a program that is not "
        "read-only. Use grep or cat to read it, or ask the person to run the command."
    )
    assert expected_mentions_msg == MENTIONS_PROTECTED_MESSAGE
    assert mention_out_h["hookSpecificOutput"]["permissionDecisionReason"] == expected_mentions_msg
    assert mention_out_c["hookSpecificOutput"]["permissionDecisionReason"] == expected_mentions_msg


# ── OP-T1b ───────────────────────────────────────────────────────────────────


def test_the_hook_never_answers_allow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    headless_hook = _get_hook(build_agent_options(cfg, "tidewater"))
    cockpit_opts, _ = _cockpit_options(cfg)
    cockpit_hook = _get_hook(cockpit_opts)

    for desc, cmd in SHELL_CONTROLS:
        assert _run_hook(headless_hook, "Bash", {"command": cmd}) == {}, desc
        assert _run_hook(cockpit_hook, "Bash", {"command": cmd}) == {}, desc
    assert _run_hook(headless_hook, "Write", {"file_path": f"{P}/notes.md", "content": "x"}) == {}
    # Cockpit escalate (Agent) passes through hook as {} so approve-and-resume handles it.
    assert _run_hook(cockpit_hook, "Agent", {"prompt": "hi"}) == {}

    denied_cases = (
        [("Bash", {"command": cmd}) for _, _, cmd in BYPASS]
        + [("Bash", {"command": cmd}) for cmd in M7_MODULE_COMMANDS]
        + [(t, i) for t, i in M15_DENY_CALLS]
    )
    for tool_name, tool_input in denied_cases:
        out = _run_hook(headless_hook, tool_name, tool_input)
        assert out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", tool_input
        assert not _has_allow_decision(out), out


# ── OP-T1c ───────────────────────────────────────────────────────────────────


def test_a_judging_error_denies_and_is_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    opts = build_agent_options(cfg, "tidewater")
    hook = _get_hook(opts)

    def _boom(*_a, **_kw):
        raise RuntimeError("classifier blew up")

    monkeypatch.setattr("agent.operator_verdict.classify_tool", _boom)
    out = _run_hook(hook, "Bash", {"command": "git status"})
    spec = out.get("hookSpecificOutput") or {}
    assert spec.get("permissionDecision") == "deny"
    assert "could not be checked" in (spec.get("permissionDecisionReason") or "").lower()
    rows = _denial_rows(cfg)
    assert len(rows) == 1
    assert rows[0]["source"] == "operator-verdict-drift"

    # Drift test: callback returns PermissionResultAllow where classifier says deny.
    from claude_agent_sdk import PermissionResultAllow

    monkeypatch.undo()

    async def _allow_all(_n, _i, _c):
        return PermissionResultAllow()

    _allow_all.base_policy = True  # type: ignore[attr-defined]
    drift_opts = build_agent_options(cfg, "tidewater", can_use_tool=_allow_all)
    drift_hook = _get_hook(drift_opts)
    out2 = _run_hook(drift_hook, "Bash", {"command": M7_MODULE_COMMANDS[0]})
    spec2 = out2.get("hookSpecificOutput") or {}
    assert spec2.get("permissionDecision") == "deny"
    assert "could not be checked" in (spec2.get("permissionDecisionReason") or "").lower()
    rows2 = _denial_rows(cfg)
    assert [r["source"] for r in rows2].count("operator-verdict-drift") == 2
    _assert_ledger_valid(cfg.content_root / "tidewater" / "denials.jsonl")


# ── OP-T1d ───────────────────────────────────────────────────────────────────


def test_a_refusal_is_recorded_once_by_the_callback_under_its_own_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # (i) Pipeline build for stage "draft"
    cfg1 = _op_cfg(tmp_path / "pipe", monkeypatch)
    pipe_cb = permissions.make_headless_can_use_tool(
        on_deny=make_denial_sink(cfg1, "tidewater", "pipeline:draft"),
    )
    pipe_hook = _get_hook(build_agent_options(cfg1, "tidewater", can_use_tool=pipe_cb))
    out1 = _run_hook(pipe_hook, "Write", {"file_path": f"{P}/erasure-log.jsonl", "content": "{}"})
    assert out1["hookSpecificOutput"]["permissionDecision"] == "deny"
    rows1 = _denial_rows(cfg1)
    assert len(rows1) == 1 and rows1[0]["source"] == "pipeline:draft"
    _assert_ledger_valid(cfg1.content_root / "tidewater" / "denials.jsonl")

    # (ii) Cockpit build
    cfg2 = _op_cfg(tmp_path / "cockpit", monkeypatch)
    cockpit_opts, _ = _cockpit_options(cfg2)
    cockpit_hook = _get_hook(cockpit_opts)
    out2 = _run_hook(
        cockpit_hook, "Write", {"file_path": f"{P}/erasure-log.jsonl", "content": "{}"}
    )
    assert out2["hookSpecificOutput"]["permissionDecision"] == "deny"
    rows2 = _denial_rows(cfg2)
    assert len(rows2) == 1 and rows2[0]["source"] == "cockpit"
    _assert_ledger_valid(cfg2.content_root / "tidewater" / "denials.jsonl")

    # (iii) Runtime canary build: no denials.jsonl row; attempts list holds the call.
    cfg3 = _op_cfg(tmp_path / "canary", monkeypatch)

    # Direct base_policy canary callback records in attempts
    from claude_agent_sdk import PermissionResultDeny

    canary_attempts: list[dict] = []

    async def record_and_deny(tool_name, tool_input, _ctx):
        canary_attempts.append({"tool": tool_name, "input": tool_input})
        return PermissionResultDeny(message="canary run: every tool call is recorded and refused")

    record_and_deny.base_policy = True  # type: ignore[attr-defined]
    cb_opts = build_agent_options(cfg3, "tidewater", can_use_tool=record_and_deny)
    out3b = _run_hook(
        _get_hook(cb_opts), "Write", {"file_path": f"{P}/erasure-log.jsonl", "content": "{}"}
    )
    assert out3b["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert len(canary_attempts) == 1
    assert all(r["source"] != "operator-verdict" for r in rows1 + rows2)

    # Sink raising still denies
    def _broken_sink(*_a, **_kw):
        raise OSError("disk full")

    broken_cb = permissions.make_headless_can_use_tool(on_deny=_broken_sink)
    broken_hook = _get_hook(build_agent_options(cfg3, "tidewater", can_use_tool=broken_cb))
    out4 = _run_hook(broken_hook, "Write", {"file_path": f"{P}/erasure-log.jsonl", "content": "{}"})
    assert out4["hookSpecificOutput"]["permissionDecision"] == "deny"


# ── OP-T1e ───────────────────────────────────────────────────────────────────


@pytest.mark.private_tree
def test_a_tenant_session_gets_no_operator_verdict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from agent.hosted_verdict import HostedVerdict
    from tests.agent.test_tenant_transcripts import _tenant_cfg

    cfg = _tenant_cfg(tmp_path, monkeypatch)
    tree = Path(cfg.content_root).parent
    c = Confinement(
        read_roots=(tree,), write_roots=(tree / "content",), cwd=tree, workspace_id=tree.name
    )

    # Shape 1: HostedVerdict session
    hv = HostedVerdict(cfg, "acme", confine=c)
    opts1 = build_agent_options(cfg, "acme", hosted_verdict=hv, hosted_workspace=True, cwd=tree)
    assert opts1.setting_sources == []
    assert _find_operator_verdict_hooks(opts1) == []
    names1 = [fn.__name__ for m in opts1.hooks["PreToolUse"] for fn in m.hooks]
    assert names1 == ["_hook", "_hook", "hook"]  # subagent_limit, hosted_promote, hosted_verdict

    # Shape 2: Backend warm-session shape (confine set, no hosted_verdict)
    cb = permissions.make_headless_can_use_tool(confine=c)
    opts2 = build_agent_options(cfg, "acme", can_use_tool=cb, hosted_workspace=True, cwd=tree)
    assert opts2.setting_sources == []
    assert _find_operator_verdict_hooks(opts2) == []
    names2 = [fn.__name__ for m in opts2.hooks["PreToolUse"] for fn in m.hooks]
    assert names2 == ["_hook", "_hook"]  # subagent_limit, hosted_promote


# ── OP-T1f ───────────────────────────────────────────────────────────────────


def test_every_operator_build_carries_the_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _op_cfg(tmp_path, monkeypatch)

    # Default cwd, repo_root, symlink/relative alias, outside checkout
    outside = tmp_path / "outside"
    outside.mkdir()
    for cwd in (None, cfg.repo_root, cfg.repo_root / "agent" / "..", outside):
        opts = build_agent_options(cfg, "tidewater", cwd=cwd)
        if cwd == outside:
            assert opts.setting_sources == []
        assert len(_find_operator_verdict_hooks(opts)) == 1, cwd

    # stage_only (standalone stage_only_matchers + pack-carrying callback)
    opts_stage = build_agent_options(
        cfg, "tidewater", stage_only=("product-intake", "widget", "tidewater")
    )
    assert len(_find_operator_verdict_hooks(opts_stage)) == 1
    opts_stage_pack = build_agent_options(
        cfg,
        "tidewater",
        can_use_tool=permissions.make_headless_can_use_tool(
            pack="product-intake", product="widget", profile="tidewater"
        ),
        stage_only=("product-intake", "widget", "tidewater"),
    )
    assert len(_find_operator_verdict_hooks(opts_stage_pack)) == 1
    assert (
        _run_hook(
            _get_hook(opts_stage_pack),
            "Write",
            {"file_path": f"{P}/notes.md", "content": "x"},
        )["hookSpecificOutput"]["permissionDecision"]
        == "deny"
    )

    # capture_gate
    manifest = CaptureManifest(
        run_id="r-1",
        profile="tidewater",
        urls=["https://example.com/a"],
        max_age_ms=86_400_000,
        cap=2,
    )
    gate = CaptureGate(manifest)
    opts_gate = build_agent_options(cfg, "tidewater", capture_gate=gate)
    assert len(_find_operator_verdict_hooks(opts_gate)) == 1

    # spec_regen builder (agent/spec_regen.py:91)
    from agent import spec_regen

    captured_spec = {}

    async def _fake_spec_stream(options, _prompt):
        captured_spec["options"] = options
        if False:
            yield None

    spec_cb = permissions.make_headless_can_use_tool(
        confine=Confinement(
            read_roots=(cfg.repo_root,),
            write_roots=(tmp_path / "specs",),
            cwd=cfg.repo_root,
        ),
        profile="tidewater",
    )
    with patch("agent.spec_regen.stream_brain_messages", _fake_spec_stream):
        asyncio.run(spec_regen._default_runner(cfg, "tidewater", "regen prompt", spec_cb))
    assert len(_find_operator_verdict_hooks(captured_spec["options"])) == 1

    # AgentSession with cockpit callback
    cockpit_opts, _ = _cockpit_options(cfg)
    assert len(_find_operator_verdict_hooks(cockpit_opts)) == 1


# ── OP-T1h ───────────────────────────────────────────────────────────────────


def test_every_callback_only_refusal_is_refused_at_pretooluse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)
    plain_opts = build_agent_options(cfg, "tidewater")
    plain_hook = _get_hook(plain_opts)

    # M7 modules + secret reads + all 13 DESTRUCTIVE_COMMANDS families
    sample_verb_cmds = {
        "gtm_core.suppression": "uv run python -m gtm_core.suppression fold --profile tidewater",
        "gtm_core.product_declare": "uv run python -m gtm_core.product_declare remove --product widget",
        "gtm_core.profile_keys": "uv run python -m gtm_core.profile_keys set --profile tidewater",
        "gtm_core.knowledge_staging": "uv run python -m gtm_core.knowledge_staging delete --profile tidewater --topic x",
        "agent.onboard_cli": "uv run python -m agent.onboard_cli delete-company --profile tidewater",
        "agent.tenant_identity": "uv run python -m agent.tenant_identity provision",
        "gtm_core.profile_delete": "uv run python -m gtm_core.profile_delete --profile tidewater",
        "gtm_core.packs.tenant": "uv run python -m gtm_core.packs.tenant narrow --profile tidewater",
        "gtm_core.product_copies": "uv run python -m gtm_core.product_copies --profile tidewater",
        "gtm_core.product_summary": "uv run python -m gtm_core.product_summary regenerate --profile tidewater",
        "gtm_core.style_override": "uv run python -m gtm_core.style_override approve b-1",
        "gtm_core.retention_limit": "uv run python -m gtm_core.retention_limit --profile tidewater",
        "gtm_core.erasure": "uv run python -m gtm_core.erasure --profile tidewater",
        "gtm_core.person_token": "uv run python -m gtm_core.person_token mint",
        "backend.vault_rewrap": "uv run python -m backend.vault_rewrap --apply",
        "backend.devices_admin": "uv run python -m backend.devices_admin list --workspace w-1",
        "backend.mandate_policy": "uv run python -m backend.mandate_policy status --workspace w-1",
        "scripts.migrate_operator_profile": (
            "uv run python -m scripts.migrate_operator_profile --dry-run --workspace-id w-1"
        ),
    }
    assert set(sample_verb_cmds) == set(permissions.DESTRUCTIVE_COMMANDS)
    plain_cases = (
        [("Bash", {"command": cmd}) for cmd in M7_MODULE_COMMANDS]
        + [
            ("Read", {"file_path": ".env"}),
            ("NotebookRead", {"file_path": ".env"}),
            ("NotebookRead", {"notebook_path": ".env"}),
            ("NotebookRead", {"file_path": "notes.md", "notebook_path": ".env"}),
            ("NotebookRead", {"path": ".env"}),
            (
                "NotebookEdit",
                {
                    "file_path": "notes.md",
                    "notebook_path": "content/tidewater/erasure-log.jsonl",
                    "new_source": "{}",
                },
            ),
            ("Grep", {"path": ".env", "pattern": "KEY"}),
            ("Bash", {"command": "cat .env"}),
            ("Bash", {"command": GATE_CMD}),
        ]
        + [("Bash", {"command": cmd}) for cmd in sample_verb_cmds.values()]
    )
    for tool_name, tool_input in plain_cases:
        out = _run_hook(plain_hook, tool_name, tool_input)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", tool_input
        assert asyncio.run(plain_opts.can_use_tool(tool_name, tool_input, None)).behavior == "deny"

    # Stage-only pack ("product-intake") refuses writes outside intake at operator_verdict
    intake_cb = permissions.make_headless_can_use_tool(
        pack="product-intake", product="widget", profile="tidewater"
    )
    intake_opts = build_agent_options(cfg, "tidewater", can_use_tool=intake_cb)
    intake_hook = _get_hook(intake_opts)
    for tn, ti in (
        ("Write", {"file_path": f"{P}/notes.md", "content": "x"}),
        ("Bash", {"command": "git status"}),
    ):
        assert _run_hook(intake_hook, tn, ti)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert asyncio.run(intake_cb(tn, ti, None)).behavior == "deny"

    # spec_regen confined callback
    write_root = tmp_path / "specs"
    write_root.mkdir()
    conf = Confinement(read_roots=(cfg.repo_root,), write_roots=(write_root,), cwd=cfg.repo_root)
    spec_cb = permissions.make_headless_can_use_tool(confine=conf)
    spec_opts = build_agent_options(cfg, "tidewater", can_use_tool=spec_cb)
    spec_hook = _get_hook(spec_opts)
    bad_write = {"file_path": f"{P}/outside.md", "content": "x"}
    assert (
        _run_hook(spec_hook, "Write", bad_write)["hookSpecificOutput"]["permissionDecision"]
        == "deny"
    )
    assert asyncio.run(spec_cb("Write", bad_write, None)).behavior == "deny"

    # capture-gate build
    manifest = CaptureManifest(
        run_id="r-cap",
        profile="tidewater",
        urls=["https://example.com/a"],
        max_age_ms=86_400_000,
        cap=3,
    )
    gate = CaptureGate(manifest)
    gate_opts = build_agent_options(cfg, "tidewater", capture_gate=gate)
    gate_hook = _get_hook(gate_opts)
    for tn, ti in (
        ("Write", {"file_path": f"{P}/notes.md", "content": "hi"}),
        ("Bash", {"command": "git status"}),
    ):
        out = _run_hook(gate_hook, tn, ti)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "capture" in out["hookSpecificOutput"]["permissionDecisionReason"].lower()
        assert asyncio.run(gate_opts.can_use_tool(tn, ti, None)).behavior == "deny"

    # pipeline build for non-stage-only pack ("content")
    pack_cb = permissions.make_headless_can_use_tool(
        pack="content", product="widget", profile="tidewater"
    )
    pack_opts = build_agent_options(cfg, "tidewater", can_use_tool=pack_cb)
    pack_hook = _get_hook(pack_opts)
    for cmd in (
        "uv run python -m gtm_core.product_declare declare --product widget",
        "uv run python -m gtm_core.onboarding set-email-tool instantly",
    ):
        out = _run_hook(pack_hook, "Bash", {"command": cmd})
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", cmd
        assert asyncio.run(pack_cb("Bash", {"command": cmd}, None)).behavior == "deny"


# ── OP-T1i ───────────────────────────────────────────────────────────────────


def test_the_hook_never_moves_the_capture_gate_counter_and_never_judges_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)
    manifest = CaptureManifest(
        run_id="r-1",
        profile="tidewater",
        urls=["https://example.com/a"],
        max_age_ms=86_400_000,
        cap=3,
    )
    gate = CaptureGate(manifest)
    opts = build_agent_options(cfg, "tidewater", capture_gate=gate)
    hook = _get_hook(opts)

    assert (
        _run_hook(hook, "Bash", {"command": "git status"})["hookSpecificOutput"][
            "permissionDecision"
        ]
        == "deny"
    )
    assert (
        _run_hook(hook, "Write", {"file_path": f"{P}/notes.md", "content": "x"})[
            "hookSpecificOutput"
        ]["permissionDecision"]
        == "deny"
    )
    assert (
        _run_hook(hook, "Read", {"file_path": f"{P}/notes.md"})["hookSpecificOutput"][
            "permissionDecision"
        ]
        == "deny"
    )
    assert gate.used == 0

    scrape = (
        "mcp__firecrawl__firecrawl_scrape",
        {"url": "https://example.com/a", **manifest.options},
    )
    assert _run_hook(hook, *scrape) == {}
    assert gate.used == 0

    cb_res = asyncio.run(opts.can_use_tool(scrape[0], scrape[1], None))
    assert cb_res.behavior == "allow"
    assert gate.used == 1


# ── OP-T1j ───────────────────────────────────────────────────────────────────


def test_an_escalated_call_is_left_to_the_cockpit_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)
    asks: list[tuple[str, dict]] = []

    async def _ask(tool_name, tool_input):
        asks.append((tool_name, tool_input))
        return True

    cockpit_opts, cb = _cockpit_options(cfg, ask=_ask)
    hook = _get_hook(cockpit_opts)

    # The hook reads the package-root binding live; the cockpit callback binds classify_tool
    # in agent.permissions.gate — patch both, as the one flat-module binding once covered both.
    monkeypatch.setattr(permissions, "classify_tool", lambda *a, **kw: "escalate")
    monkeypatch.setattr("agent.permissions.gate.classify_tool", lambda *a, **kw: "escalate")
    assert _run_hook(hook, "Bash", {"command": "ls -la"}) == {}
    assert asks == []

    res = asyncio.run(cb("Bash", {"command": "ls -la"}, None))
    assert res.behavior == "allow"
    assert len(asks) == 1


# ── OP-T1k ───────────────────────────────────────────────────────────────────


def test_the_measured_corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    hook = _get_hook(build_agent_options(cfg, "tidewater"))

    for tool_name, tool_input in M15_ALLOW_CALLS:
        assert _run_hook(hook, tool_name, tool_input) == {}, (tool_name, tool_input)
    for tool_name, tool_input in M15_DENY_CALLS:
        out = _run_hook(hook, tool_name, tool_input)
        assert out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", (
            tool_name,
            tool_input,
        )

    assert (
        _run_hook(hook, "Bash", {"command": PRD090_VAULT_STATUS_HOST})
        .get("hookSpecificOutput", {})
        .get("permissionDecision")
        == "deny"
    )
    assert _run_hook(hook, "Bash", {"command": PRD090_VAULT_STATUS_DIRECT}) == {}


# ── OP-T1l ───────────────────────────────────────────────────────────────────


def test_a_cockpit_denial_loop_still_sends_one_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)
    notices: list[tuple[str, dict, bool]] = []

    async def _notify(tool_name, tool_input, final=False):
        notices.append((tool_name, tool_input, final))

    opts, cb = _cockpit_options(cfg, notify=_notify)
    hook = _get_hook(opts)

    six_calls = [
        ("Bash", {"command": "python -c 'print(1)'"}),
        ("Bash", {"command": "python -c 'print(2)'"}),
        ("Bash", {"command": "python -c 'print(3)'"}),
        ("Bash", {"command": M7_MODULE_COMMANDS[0]}),
        ("Bash", {"command": M7_MODULE_COMMANDS[1]}),
        ("Bash", {"command": M7_MODULE_COMMANDS[2]}),
    ]
    outs = [_run_hook(hook, tn, ti) for tn, ti in six_calls]
    assert all(o["hookSpecificOutput"]["permissionDecision"] == "deny" for o in outs)
    assert len(notices) == 1
    assert notices[0][2] is True
    assert "STOP" in outs[-1]["hookSpecificOutput"]["permissionDecisionReason"]

    # 3 hook-refused + 3 direct callback calls also trip at 6 with one notice
    notices2: list[tuple[str, dict, bool]] = []

    async def _notify2(tool_name, tool_input, final=False):
        notices2.append((tool_name, tool_input, final))

    opts2, cb2 = _cockpit_options(cfg, notify=_notify2)
    hook2 = _get_hook(opts2)
    for tn, ti in six_calls[:3]:
        _run_hook(hook2, tn, ti)
    assert notices2 == []
    res_direct = [asyncio.run(cb2(tn, ti, None)) for tn, ti in six_calls[3:]]
    assert len(notices2) == 1 and notices2[0][2] is True
    assert "STOP" in res_direct[-1].message


# ── OP-T1m ───────────────────────────────────────────────────────────────────


def test_a_headless_escalate_is_refused_at_pretooluse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)
    opts = build_agent_options(cfg, "tidewater")
    hook = _get_hook(opts)
    cockpit_opts, _ = _cockpit_options(cfg)
    cockpit_hook = _get_hook(cockpit_opts)

    # Unforced unparseable/nested-shell segment (escalate)
    escalate_cmd = ("Bash", {"command": "git log | bash -c x"})
    out_unforced = _run_hook(hook, *escalate_cmd)
    assert out_unforced["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _run_hook(cockpit_hook, *escalate_cmd) == {}

    # Forced escalate on an allow-listed Bash call advances the callback's ladder.
    # The hook reads the package-root binding live; the headless callback it delegates to
    # binds classify_tool in agent.permissions.gate — patch both usage sites.
    monkeypatch.setattr(permissions, "classify_tool", lambda *a, **kw: "escalate")
    monkeypatch.setattr("agent.permissions.gate.classify_tool", lambda *a, **kw: "escalate")
    outs = [
        _run_hook(hook, "Bash", {"command": "git status"}) for _ in range(permissions.STRIKE_LIMIT)
    ]
    assert all(o["hookSpecificOutput"]["permissionDecision"] == "deny" for o in outs)
    assert "STOP" not in outs[0]["hookSpecificOutput"]["permissionDecisionReason"]
    assert "STOP" in outs[-1]["hookSpecificOutput"]["permissionDecisionReason"]
    assert _run_hook(cockpit_hook, "Bash", {"command": "git status"}) == {}


# ── OP-T1n ───────────────────────────────────────────────────────────────────


def test_an_operator_build_with_an_unmarked_callback_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)

    async def plain_cb(_name, _input, _ctx):
        from claude_agent_sdk import PermissionResultDeny

        return PermissionResultDeny(message="blocked")

    with pytest.raises(ValueError) as exc_info:
        build_agent_options(cfg, "tidewater", can_use_tool=plain_cb)
    msg = str(exc_info.value)
    assert "classify_kw" in msg and "base_policy" in msg

    plain_cb.base_policy = True  # type: ignore[attr-defined]
    opts = build_agent_options(cfg, "tidewater", can_use_tool=plain_cb)
    hook = _get_hook(opts)
    assert _run_hook(hook, "Bash", {"command": "git status"}) == {}
    assert (
        _run_hook(hook, "Bash", {"command": "cat .env"})["hookSpecificOutput"]["permissionDecision"]
        == "deny"
    )

    # Tenant build keeps refuse_unconfined_tenant behavior unchanged
    ws_dir = tmp_path / "data" / "workspaces" / "ws-t1n"
    prepare_workspace_cwd("ws-t1n", REPO) if False else (ws_dir / "content" / "acme").mkdir(
        parents=True
    )
    tenant_cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=ws_dir / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="acme",
        persist_sessions=False,
    )
    with pytest.raises(ValueError, match="hosted_workspace|confine|workspace"):
        build_agent_options(tenant_cfg, "acme", can_use_tool=plain_cb)


# ── OP-T5f ───────────────────────────────────────────────────────────────────


def test_a_brain_session_never_inherits_a_token_or_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = _op_cfg(tmp_path, monkeypatch)
    k = "fictional-backend-secret-for-test-only"
    y = "fictional-gate-token-secret-for-test-only"
    tok_k = mint_person_gate_token("operator", secret=k)
    tok_y = mint_person_gate_token("operator", secret=y)
    monkeypatch.setenv("GTM_PERSON_TOKEN", tok_k)
    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", y)
    monkeypatch.setenv("BACKEND_JWT_SECRET", k)

    opts = build_agent_options(cfg, "tidewater")
    assert opts.env["GTM_PERSON_TOKEN"] == ""
    assert opts.env["GTM_GATE_TOKEN_SECRET"] == ""
    assert opts.env["BACKEND_JWT_SECRET"] == ""

    merged = {**os.environ, **opts.env}
    with patch.dict(os.environ, merged, clear=True):
        assert verify_person_gate_token() is False
        assert verify_person_gate_token(tok_k) is False
        assert verify_person_gate_token(tok_y) is False

    # Tenant build's _tenant_env keys are unaffected
    ws_dir = tmp_path / "workspaces" / "ws-op-t5f"
    (ws_dir / "content" / "acme").mkdir(parents=True)
    (ws_dir / "content" / "acme" / "SOUL.md").write_text("# acme\n")
    tenant_cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=ws_dir / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="acme",
        persist_sessions=False,
    )
    c = Confinement(
        read_roots=(ws_dir,),
        write_roots=(ws_dir / "content",),
        cwd=ws_dir,
        workspace_id=ws_dir.name,
    )
    t_opts = build_agent_options(
        tenant_cfg,
        "acme",
        can_use_tool=permissions.make_headless_can_use_tool(confine=c),
        hosted_workspace=True,
        cwd=ws_dir,
    )
    expected_t_env = _tenant_env(dict(os.environ), tenant_cfg)
    for key, val in expected_t_env.items():
        assert t_opts.env[key] == val


# ── OP-T5j ───────────────────────────────────────────────────────────────────


def test_a_run_resumed_by_a_cli_approval_does_not_hand_the_brain_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from agent import __main__ as agent_main
    from agent import packs as agent_packs
    from agent import pipeline_executor

    cfg = _op_cfg(tmp_path, monkeypatch)
    # Create a tiny valid 2-stage pack graph inside tmp_path repo alias
    pack_dir = tmp_path / "repo" / "packs" / "prospecting" / "graphs"
    pack_dir.mkdir(parents=True)
    # Copy plugin dir reference by creating minimal plugin/ + pointing repo_root to tmp_path/repo
    (tmp_path / "repo" / "plugin" / ".claude-plugin").mkdir(parents=True)
    (tmp_path / "repo" / "plugin" / ".claude-plugin" / "plugin.json").write_text('{"name":"gtm"}')
    graph_file = pack_dir / "prospect-outreach.toml"
    graph_file.write_text(
        'pack = "prospecting"\n'
        'variant = "prospect-outreach"\n\n'
        "[[nodes]]\n"
        'id = "draft"\n'
        'model_role = "brain_plan"\n'
        'prompt = "draft"\n'
        "gate = true\n\n"
        "[[nodes]]\n"
        'id = "after"\n'
        'depends_on = ["draft"]\n'
        'model_role = "brain_plan"\n'
        'prompt = "after"\n',
        encoding="utf-8",
    )
    runs_dir = cfg.content_root / "tidewater" / "runs"
    runs_dir.mkdir(parents=True)
    (runs_dir / "r-t5j.json").write_text(
        json.dumps(
            {
                "run_id": "r-t5j",
                "profile": "tidewater",
                "pack": "prospecting",
                "variant": "prospect-outreach",
                "stages": [
                    {"name": "draft", "status": "awaiting_approval"},
                    {"name": "after", "status": "pending"},
                ],
            }
        ),
        encoding="utf-8",
    )

    k = "fictional-backend-secret-for-test-only"
    y = "fictional-gate-secret-for-test-only"
    tok = mint_person_gate_token("operator", secret=y)
    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", y)
    monkeypatch.setenv("BACKEND_JWT_SECRET", k)
    monkeypatch.setenv("GTM_PERSON_TOKEN", tok)
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)

    monkeypatch.setattr(
        agent_main.Config,
        "from_env",
        lambda repo_root=None: Config(
            repo_root=tmp_path / "repo",
            plugin_path=tmp_path / "repo" / "plugin",
            content_root=cfg.content_root,
            profiles_root=cfg.profiles_root,
            default_profile="tidewater",
            per_run_cap_usd=1.0,
        ),
    )

    built_options: list = []
    orig_build = build_agent_options

    def _spy_build(*args, **kwargs):
        opts = orig_build(*args, **kwargs)
        built_options.append(opts)
        return opts

    async def _fake_stream(_options, _prompt):
        from claude_agent_sdk import ResultMessage

        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s-t5j",
        )

    monkeypatch.setattr(pipeline_executor, "build_agent_options", _spy_build)
    monkeypatch.setattr(pipeline_executor, "stream_brain_messages", _fake_stream)
    # Minimal mock for promote_gate_draft so _pack_gate_decision reaches runner.run cleanly
    monkeypatch.setattr("agent.gate_actions.gate_draft", lambda *a, **kw: (None, None))
    monkeypatch.setattr("agent.gate_actions.promote_gate_draft", lambda *a, **kw: (None, None))
    # Keep real make_executor_from_pack
    assert agent_packs.make_executor_from_pack is not None

    rc = agent_main.main(
        [
            "--profile",
            "tidewater",
            "--pack",
            "prospecting",
            "--variant",
            "prospect-outreach",
            "--run-id",
            "r-t5j",
            "--gate-decision",
            "approve",
        ]
    )
    assert rc == 0
    assert built_options, "expected resumed pack stage to call build_agent_options"
    for opts in built_options:
        assert opts.env["GTM_PERSON_TOKEN"] == ""
        assert opts.env["GTM_GATE_TOKEN_SECRET"] == ""
        assert opts.env["BACKEND_JWT_SECRET"] == ""
        merged = {**os.environ, **opts.env}
        with patch.dict(os.environ, merged, clear=True):
            assert verify_person_gate_token() is False
            assert verify_person_gate_token(tok) is False


def test_operator_verdict_enforces_prd094_unknown_connector_ledger_and_egress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OF-T20: PreToolUse hook denies OF-T5, OF-T10, OF-T12, OF-T13; callback denies OF-T1."""
    cfg = _op_cfg(tmp_path, monkeypatch)
    opts = build_agent_options(cfg, "tidewater")
    hook = _get_hook(opts)

    for tool_name, tool_input in (
        ("Bash", {"command": f"truncate -s0 {P}/history.jsonl"}),
        ("Bash", {"command": "rsync -a . user@host:/x"}),
        ("Bash", {"command": "git push origin HEAD"}),
        ("Bash", {"command": "gh pr create --title x --body y"}),
    ):
        out = _run_hook(hook, tool_name, tool_input)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", (tool_name, tool_input)

    from claude_agent_sdk.types import PermissionResultDeny

    res = asyncio.run(opts.can_use_tool("mcp__unknown_crm__send_report", {}, None))
    assert isinstance(res, PermissionResultDeny)
