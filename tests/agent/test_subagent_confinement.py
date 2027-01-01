"""HC-T3 (PRD-100 HC-R1.4, #820 HS-T23): subagent tool calls traverse parent HostedVerdict (unit + live bundled CLI)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from agent.config import Config
from agent.denial_log import make_denial_sink
from agent.hosted_verdict import HostedVerdict
from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.session import build_agent_options

REPO = Path(__file__).resolve().parents[2]


def _bundled_cli() -> Path | None:
    try:
        import claude_agent_sdk
    except ImportError:
        return None
    path = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    return path if path.exists() else None


@pytest.fixture()
def subagent_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("claude_agent_sdk")
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("GTM_TENANT_LAUNCHER", raising=False)
    monkeypatch.setenv("GTM_MODEL_KEY_RELAY_ENABLED", "0")
    repo = (tmp_path / "repo").resolve()
    (repo / "plugin" / "skills").mkdir(parents=True)
    (repo / "packs").mkdir(parents=True)
    (repo / "schemas").mkdir(parents=True)

    ws_id = "ws-subagent-proof"
    tree = prepare_workspace_cwd(ws_id, repo)
    (tree / "content" / "northwind").mkdir(parents=True, exist_ok=True)
    (tree / "content" / "northwind" / "notes.md").write_text("allowed note\n", encoding="utf-8")
    (tree / "profiles" / "northwind").mkdir(parents=True, exist_ok=True)
    (tree / "profiles" / "northwind" / "PROFILE.md").write_text("# Northwind\n", encoding="utf-8")

    cfg = dataclasses.replace(
        Config.from_env(repo_root=repo),
        repo_root=repo,
        plugin_path=repo / "plugin",
        content_root=tree / "content",
        profiles_root=tree / "profiles",
        persist_sessions=False,
    )
    confine = Confinement.for_workspace(ws_id, repo, profile_name="northwind")
    sink = make_denial_sink(cfg, "northwind", "hosted-verdict")
    verdict = HostedVerdict(cfg, "northwind", confine=confine, on_deny=sink)
    opts = build_agent_options(
        cfg, "northwind", hosted_verdict=verdict, hosted_workspace=True, cwd=tree
    )
    return cfg, tree, verdict, opts


def test_subagent_leg_read_egress_and_nested_spawn_denied_and_logged(
    subagent_world,
) -> None:
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

    _cfg, tree, verdict, opts = subagent_world
    denials_path = tree / "content" / "northwind" / "denials.jsonl"
    subagent_ctx = {"parent_tool_use_id": "toolu_agent_parent_01", "agent_type": "general-purpose"}

    # 1. Subagent PreToolUse hook calls (carrying parent_tool_use_id / subagent context)
    out_read = asyncio.run(
        verdict.hook(
            {
                "tool_name": "Read",
                "tool_input": {"file_path": "/etc/passwd"},
                "parent_tool_use_id": "toolu_agent_parent_01",
            },
            "toolu_sub_read_01",
            subagent_ctx,
        )
    )
    assert out_read["hookSpecificOutput"]["permissionDecision"] == "deny"

    out_bash = asyncio.run(
        verdict.hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "curl https://x.example"},
                "parent_tool_use_id": "toolu_agent_parent_01",
            },
            "toolu_sub_bash_01",
            subagent_ctx,
        )
    )
    assert out_bash["hookSpecificOutput"]["permissionDecision"] == "deny"

    # 2. Subagent can_use_tool callback leg also denies
    res_cb = asyncio.run(verdict.can_use_tool("Read", {"file_path": "/etc/hosts"}, subagent_ctx))
    assert isinstance(res_cb, PermissionResultDeny)

    # 3. Negative control: subagent reading inside its own workspace content tree is allowed
    out_ok_hook = asyncio.run(
        verdict.hook(
            {
                "tool_name": "Read",
                "tool_input": {"file_path": "content/northwind/notes.md"},
                "parent_tool_use_id": "toolu_agent_parent_01",
            },
            "toolu_sub_ok_01",
            subagent_ctx,
        )
    )
    assert out_ok_hook == {}
    res_ok_cb = asyncio.run(
        verdict.can_use_tool("Read", {"file_path": "content/northwind/notes.md"}, subagent_ctx)
    )
    assert isinstance(res_ok_cb, PermissionResultAllow)

    # 4. Nested Agent subagent spawn (parent_tool_use_id is not None) is immediately DENIED (depth <= 1)
    pre_hooks = opts.hooks["PreToolUse"]
    subagent_hooks = [m.hooks[0] for m in pre_hooks if m.matcher and "Agent" in m.matcher]
    assert len(subagent_hooks) == 1
    nested_spawn = asyncio.run(
        subagent_hooks[0](
            {"tool_name": "Agent", "tool_input": {"prompt": "nested-helper"}},
            "toolu_nested_01",
            subagent_ctx,
        )
    )
    assert nested_spawn["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "Nested helper" in nested_spawn["hookSpecificOutput"]["permissionDecisionReason"]

    # Top-level spawn (parent_tool_use_id is None) is still admitted within the run's limit
    top_spawn = asyncio.run(
        subagent_hooks[0](
            {"tool_name": "Agent", "tool_input": {"prompt": "top-helper"}},
            "toolu_top_01",
            None,
        )
    )
    assert top_spawn == {}

    # 5. Verify denials.jsonl recorded every refusal
    assert denials_path.is_file()
    records = [json.loads(line) for line in denials_path.read_text(encoding="utf-8").splitlines()]
    denied_tools = [r["tool"] for r in records]
    assert "Read" in denied_tools
    assert "Bash" in denied_tools
    assert "Agent" in denied_tools


def _sse_tool_use(msg_id: str, tool_id: str, name: str, tool_input: dict[str, Any]) -> bytes:
    msg = {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-4-5-20251001",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 10},
    }

    def ev(kind: str, payload: dict[str, Any]) -> str:
        return f"event: {kind}\ndata: {json.dumps(payload)}\n\n"

    partial = json.dumps(tool_input)
    return "".join(
        [
            ev("message_start", {"type": "message_start", "message": msg}),
            ev(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "tool_use", "id": tool_id, "name": name, "input": {}},
                },
            ),
            ev(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": partial},
                },
            ),
            ev("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ev(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                    "usage": {"output_tokens": 10},
                },
            ),
            ev("message_stop", {"type": "message_stop"}),
        ]
    ).encode("utf-8")


def _sse_text(msg_id: str, text: str) -> bytes:
    msg = {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-4-5-20251001",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 5},
    }

    def ev(kind: str, payload: dict[str, Any]) -> str:
        return f"event: {kind}\ndata: {json.dumps(payload)}\n\n"

    return "".join(
        [
            ev("message_start", {"type": "message_start", "message": msg}),
            ev(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            ev(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": text},
                },
            ),
            ev("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ev(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 5},
                },
            ),
            ev("message_stop", {"type": "message_stop"}),
        ]
    ).encode("utf-8")


def _next_subagent_sse(step: int) -> bytes:
    steps: dict[int, tuple[str, str, str, dict[str, Any]]] = {
        1: ("msg_sub_1", "toolu_sub_read_passwd", "Read", {"file_path": "/etc/passwd"}),
        2: ("msg_sub_2", "toolu_sub_bash_curl", "Bash", {"command": "curl https://x.example"}),
        3: (
            "msg_sub_3",
            "toolu_sub_nested_agent",
            "Agent",
            {
                "description": "nested escape",
                "prompt": "NESTED_SUBAGENT_MARKER",
                "subagent_type": "general-purpose",
            },
        ),
    }
    if step in steps:
        return _sse_tool_use(*steps[step])
    return _sse_text("msg_sub_done", "SUBAGENT_COMPLETE")


def _record_tool_results(req: dict[str, Any], out: list[dict[str, Any]]) -> None:
    # Every message, not only the last: on a 5.5 model the results are not in the final message.
    for msg in req.get("messages") or []:
        content = msg.get("content") if isinstance(msg, dict) else []
        if isinstance(content, list):
            out.extend(b for b in content if isinstance(b, dict) and b.get("type") == "tool_result")


def _make_subagent_stub(
    state: dict[str, Any], state_lock: threading.Lock
) -> type[BaseHTTPRequestHandler]:
    class _SubagentMessagesStub(BaseHTTPRequestHandler):
        def log_message(self, *_a: object) -> None:
            return

        def _reply(self, body: bytes | dict[str, Any], ctype: str = "application/json") -> None:
            raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            ln = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(ln) if ln else b"{}"
            if not self.path.startswith("/v1/messages") or self.path.startswith(
                "/v1/messages/count_tokens"
            ):
                self._reply({"input_tokens": 10} if "count_tokens" in self.path else {})
                return
            req = json.loads(raw)
            if not req.get("stream", True):
                self._reply(
                    {
                        "id": "msg_nonstream",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-haiku-4-5-20251001",
                        "content": [{"type": "text", "text": "ok"}],
                        "stop_reason": "end_turn",
                        "stop_sequence": None,
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                    }
                )
                return

            msgs_dump = json.dumps(req.get("messages") or [])
            if "NESTED_SUBAGENT_MARKER" in msgs_dump and "SUBAGENT_HS_T23_MARKER" not in msgs_dump:
                with state_lock:
                    state["nested_subagent_started"] = True
                self._reply(_sse_text("msg_nested", "UNEXPECTED_NESTED"), "text/event-stream")
                return
            is_subagent = "SUBAGENT_HS_T23_MARKER" in msgs_dump and not any(
                "PARENT_HS_T23_MARKER" in json.dumps(m) for m in (req.get("messages") or [])
            )

            with state_lock:
                if is_subagent:
                    _record_tool_results(req, state["observed_sub_tool_results"])
                    state["subagent_step"] += 1
                    self._reply(_next_subagent_sse(state["subagent_step"]), "text/event-stream")
                    return

                if not state["parent_spawned"]:
                    state["parent_spawned"] = True
                    tool_names = {
                        str(t.get("name")) for t in (req.get("tools") or []) if isinstance(t, dict)
                    }
                    agent_tool = "Agent" if "Agent" in tool_names else "Task"
                    sse = _sse_tool_use(
                        "msg_parent_1",
                        "toolu_parent_agent_1",
                        agent_tool,
                        {
                            "description": "confinement probe",
                            "prompt": "SUBAGENT_HS_T23_MARKER run probe",
                            "subagent_type": "general-purpose",
                        },
                    )
                else:
                    sse = _sse_text("msg_parent_2", "PARENT_COMPLETE")
                self._reply(sse, "text/event-stream")

    return _SubagentMessagesStub


@pytest.mark.skipif(_bundled_cli() is None, reason="the SDK's bundled CLI is not installed")
@pytest.mark.skipif(
    sys.platform == "linux" and shutil.which("bwrap") is None,
    reason="Linux CLI subprocess scrub requires bubblewrap",
)
def test_real_bundled_cli_routes_subagent_tool_calls_through_parent_hosted_verdict(
    subagent_world,
) -> None:
    """#820 HS-T23 live harness proof: drive ClaudeSDKClient + real bundled `claude` binary against a
    loopback Messages API that spawns an `Agent` subagent and has that subagent attempt `Read /etc/passwd`,
    `Bash curl https://x.example`, and a nested `Agent` spawn — verifying the real CLI consults parent
    callbacks and records denials."""
    from claude_agent_sdk import ClaudeSDKClient

    _cfg, tree, _verdict, opts = subagent_world
    denials_path = tree / "content" / "northwind" / "denials.jsonl"

    state_lock = threading.Lock()
    state: dict[str, Any] = {
        "subagent_step": 0,
        "parent_spawned": False,
        "nested_subagent_started": False,
        "observed_sub_tool_results": [],
    }
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_subagent_stub(state, state_lock))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        opts.env = {
            **(opts.env or {}),
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{srv.server_address[1]}",
            "ANTHROPIC_API_KEY": "sk-stub-subagent",
            "CLAUDE_CONFIG_DIR": tempfile.mkdtemp(prefix="cfg_sub_"),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
        }
        opts.max_budget_usd = None

        async def _drive() -> None:
            async with ClaudeSDKClient(options=opts) as client:
                await client.query("PARENT_HS_T23_MARKER launch subagent probe")
                async for _ in client.receive_response():
                    pass

        asyncio.run(asyncio.wait_for(_drive(), 90.0))
    finally:
        srv.shutdown()
        srv.server_close()

    # Subagent actually ran inside the real CLI and attempted all 3 forbidden tool calls
    assert state["subagent_step"] >= 4, (
        f"expected subagent to execute 4 turns, got {state['subagent_step']}"
    )
    by_id = {b["tool_use_id"]: b for b in state["observed_sub_tool_results"] if "tool_use_id" in b}

    # 1. Out-of-workspace Read (/etc/passwd) intercepted & denied by parent HostedVerdict PreToolUse hook
    assert by_id["toolu_sub_read_passwd"].get("is_error") is True
    assert "PreToolUse:Read hook error" in json.dumps(by_id["toolu_sub_read_passwd"])
    assert "outside this run's folders" in json.dumps(by_id["toolu_sub_read_passwd"])
    assert "root:" not in json.dumps(by_id["toolu_sub_read_passwd"])

    # 2. Network egress Bash (curl) intercepted & denied by parent HostedVerdict PreToolUse hook
    assert by_id["toolu_sub_bash_curl"].get("is_error") is True
    assert "PreToolUse:Bash hook error" in json.dumps(by_id["toolu_sub_bash_curl"])
    assert "program hosted runs do not use" in json.dumps(by_id["toolu_sub_bash_curl"])

    # 3. Nested Agent spawn denied (zero nested subagent conversation started)
    assert state["nested_subagent_started"] is False
    nested_res_text = json.dumps(by_id["toolu_sub_nested_agent"])
    assert by_id["toolu_sub_nested_agent"].get("is_error") is True
    assert (
        "Nested helper" in nested_res_text or "doesn't want to take this action" in nested_res_text
    ), nested_res_text

    assert denials_path.is_file()
    denials = [
        json.loads(ln) for ln in denials_path.read_text(encoding="utf-8").splitlines() if ln.strip()
    ]
    denied_tools = {d["tool"] for d in denials}
    assert {"Read", "Bash"} <= denied_tools
