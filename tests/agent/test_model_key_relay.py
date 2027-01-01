"""HC-T2 (PRD-100 HC-R1.3, #823 TI-R13): loopback ModelKeyRelay capability proxy tests."""

from __future__ import annotations

import asyncio
import dataclasses
import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from agent.config import Config
from agent.model_key_relay import TOKEN_PREFIX, ModelKeyRelay, get_model_key_relay
from agent.model_relay_attach import maybe_attach_tenant_relay
from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.permissions import make_headless_can_use_tool
from agent.session import _tenant_env, build_agent_options, stream_brain_messages
from gtm_core.errors import InvalidInput

REPO = Path(__file__).resolve().parents[2]
REAL_KEY = "sk-ant-api03-synthetic-master-key-do-not-leak"  # nosec B105 — synthetic fixture


class _UpstreamRecorder(BaseHTTPRequestHandler):
    seen_headers: list[dict[str, str]] = []
    seen_paths: list[str] = []

    def log_message(self, *_a: object) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        req = json.loads(body or b"{}")
        type(self).seen_headers.append({k.lower(): v for k, v in self.headers.items()})
        type(self).seen_paths.append(self.path)

        if req.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for idx in range(2):
                frame = f'event: ping\ndata: {{"seq": {idx}}}\n\n'.encode()
                self.wfile.write(frame)
                self.wfile.flush()
                time.sleep(0.03)
            return

        out = json.dumps({"id": "msg_synth_01", "ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture()
def upstream_server():
    _UpstreamRecorder.seen_headers = []
    _UpstreamRecorder.seen_paths = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _UpstreamRecorder)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_relay_binds_loopback_only() -> None:
    with pytest.raises(InvalidInput, match="127.0.0.1"):
        ModelKeyRelay(bind_host="0.0.0.0")


def test_relay_swaps_key_streams_sse_rejects_forged_and_revokes(upstream_server: str) -> None:
    relay = ModelKeyRelay()
    try:
        lease = relay.issue_lease(api_key=REAL_KEY, upstream_url=upstream_server)
        assert lease.token.startswith(TOKEN_PREFIX)
        assert REAL_KEY not in repr(lease)
        parts = urlsplit(lease.base_url)
        assert parts.hostname == "127.0.0.1" and parts.port is not None

        # 1. Forged or missing token -> 401 before upstream is ever contacted
        for bad_headers in (
            {},
            {"x-api-key": f"{TOKEN_PREFIX}{'0' * 64}"},
            {"Authorization": "Bearer wrong-token"},
        ):
            conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
            conn.request("POST", "/v1/messages", body=b"{}", headers=bad_headers)
            resp = conn.getresponse()
            resp.read()
            conn.close()
            assert resp.status == 401
        assert _UpstreamRecorder.seen_headers == []

        # 2. Valid token -> 200 JSON, upstream sees REAL_KEY and never sees relay token
        conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        conn.request(
            "POST",
            "/v1/messages",
            body=b'{"stream": false}',
            headers={"x-api-key": lease.token, "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        payload = json.loads(resp.read())
        conn.close()
        assert resp.status == 200 and payload["ok"] is True
        assert len(_UpstreamRecorder.seen_headers) == 1
        upstream_hdrs = _UpstreamRecorder.seen_headers[0]
        assert upstream_hdrs["x-api-key"] == REAL_KEY
        assert lease.token not in json.dumps(upstream_hdrs)

        # 3. Streaming SSE response arrives chunk-by-chunk without buffering
        conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        conn.request(
            "POST",
            "/v1/messages",
            body=b'{"stream": true}',
            headers={"Authorization": f"Bearer {lease.token}", "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        assert resp.status == 200
        streamed = resp.read().decode("utf-8")
        conn.close()
        assert '"seq": 0' in streamed and '"seq": 1' in streamed

        # 4. Revocation immediately invalidates the capability token
        lease.revoke()
        assert relay.active_lease_count == 0
        conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        conn.request("POST", "/v1/messages", body=b"{}", headers={"x-api-key": lease.token})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 401
    finally:
        relay.close()


def test_build_agent_options_replaces_tenant_anthropic_key_and_revokes_on_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream_server: str
) -> None:
    pytest.importorskip("claude_agent_sdk")
    monkeypatch.setenv("ANTHROPIC_API_KEY", REAL_KEY)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "sk-ant-oat01-synthetic-oauth-secret")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-cli-oauth-secret")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", upstream_server)
    monkeypatch.setenv("GTM_MODEL_KEY_RELAY_ENABLED", "1")
    monkeypatch.delenv("GTM_TENANT_LAUNCHER", raising=False)

    ws_id = "ws-northwind"
    tree = prepare_workspace_cwd(ws_id, REPO)
    try:
        base_cfg = Config.from_env(repo_root=REPO)
        tenant_cfg = dataclasses.replace(
            base_cfg,
            content_root=tree / "content",
            profiles_root=tree / "profiles",
            persist_sessions=False,
        )
        (tree / "content").mkdir(parents=True, exist_ok=True)
        (tree / "profiles" / "acme").mkdir(parents=True, exist_ok=True)
        confine = Confinement.for_workspace(ws_id, REPO, profile_name="acme")
        cb = make_headless_can_use_tool(confine=confine)

        opts = build_agent_options(
            tenant_cfg, "acme", can_use_tool=cb, hosted_workspace=True, cwd=tree
        )
        assert opts.env["ANTHROPIC_API_KEY"].startswith(TOKEN_PREFIX)
        assert opts.env["ANTHROPIC_API_KEY"] != REAL_KEY
        assert opts.env["ANTHROPIC_AUTH_TOKEN"] == ""
        assert opts.env["CLAUDE_CODE_OAUTH_TOKEN"] == ""
        assert opts.env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
        assert REAL_KEY not in json.dumps(opts.env)

        lease = getattr(opts, "_relay_lease", None)
        assert lease is not None and not lease._revoked

        # Drive stream_brain_messages with a stubbed transport to verify finally: revokes the lease
        import agent.turn_transport as tt

        async def _fake_stream(_options, _prompt, *, require_mcp=()):
            yield "ok"

        monkeypatch.setattr(tt, "stream_turn_transport", _fake_stream)

        async def _consume() -> list[object]:
            return [m async for m in stream_brain_messages(opts, "ping")]

        assert asyncio.run(_consume()) == ["ok"]
        assert lease._revoked is True
    finally:
        import shutil

        shutil.rmtree(tree, ignore_errors=True)


def test_relay_hardening_framing_bounds_methods_and_error_lease_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream_server: str
) -> None:
    import socket

    relay = ModelKeyRelay()
    try:
        lease = relay.issue_lease(api_key=REAL_KEY, upstream_url=upstream_server)

        # 1. GET requests and non-/v1/messages paths are rejected before upstream
        conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        conn.request("GET", "/v1/models", headers={"x-api-key": lease.token})
        r_get = conn.getresponse()
        r_get.read()
        conn.close()
        assert r_get.status == 405

        conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        conn.request("POST", "/v1/files", body=b"{}", headers={"x-api-key": lease.token})
        r_path = conn.getresponse()
        r_path.read()
        conn.close()
        assert r_path.status == 404
        assert _UpstreamRecorder.seen_paths == []

        # 2. Oversized Content-Length (> 32 MiB) returns 413 without allocating payload
        with socket.create_connection(("127.0.0.1", relay.port), timeout=5.0) as sock:
            sock.sendall(
                f"POST /v1/messages HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{relay.port}\r\n"
                f"x-api-key: {lease.token}\r\n"
                f"Content-Length: 40000000\r\n\r\n".encode("ascii")
            )
            resp_413 = sock.recv(4096)
        assert b"413 " in resp_413.splitlines()[0]

        # 3. Negative chunk '-1' in Transfer-Encoding: chunked is rejected with 400
        with socket.create_connection(("127.0.0.1", relay.port), timeout=5.0) as sock:
            sock.sendall(
                f"POST /v1/messages HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{relay.port}\r\n"
                f"x-api-key: {lease.token}\r\n"
                f"Transfer-Encoding: chunked\r\n\r\n"
                f"-1\r\npayload".encode("ascii")
            )
            sock.shutdown(socket.SHUT_WR)
            resp_400 = sock.recv(4096)
        assert b"400 " in resp_400.splitlines()[0]

        # 4. Lowercase content-length + chunked emits single unambiguous Content-Length upstream
        with socket.create_connection(("127.0.0.1", relay.port), timeout=5.0) as sock:
            sock.sendall(
                f"POST /v1/messages HTTP/1.1\r\n"
                f"host: 127.0.0.1:{relay.port}\r\n"
                f"x-api-key: {lease.token}\r\n"
                f"Transfer-Encoding: chunked\r\n"
                f"content-length: 0\r\n\r\n"
                f"2\r\n{{}}\r\n0\r\n\r\n".encode("ascii")
            )
            resp_ok = sock.recv(4096)
        assert b"200 " in resp_ok.splitlines()[0]
        assert _UpstreamRecorder.seen_headers[-1]["content-length"] == "2"
    finally:
        relay.close()

    # 5. CLAUDE_CODE_OAUTH_TOKEN (when ANTHROPIC_API_KEY is unset) is relayed + blanked, and ANTHROPIC_CUSTOM_HEADERS blanked
    fake_cfg = dataclasses.replace(
        Config.from_env(repo_root=REPO),
        content_root=tmp_path / "ws1" / "content",
        profiles_root=tmp_path / "ws1" / "profiles",
        persist_sessions=False,
    )
    fake_env = {
        "ENV": "development",
        "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-platform-oauth",
        "ANTHROPIC_CUSTOM_HEADERS": "x-api-key: sk-ant-secret",
        "GTM_MODEL_KEY_RELAY_ENABLED": "1",
    }
    overrides = _tenant_env(fake_env, fake_cfg)
    oauth_lease = maybe_attach_tenant_relay(
        overrides,
        provider="anthropic",
        default_base_url="https://api.anthropic.com",
        environ=fake_env,
    )
    assert oauth_lease is not None
    try:
        merged = {**fake_env, **overrides}
        assert merged["CLAUDE_CODE_OAUTH_TOKEN"] == ""
        assert merged["ANTHROPIC_CUSTOM_HEADERS"] == ""
        assert merged["ANTHROPIC_API_KEY"].startswith(TOKEN_PREFIX)
    finally:
        oauth_lease.revoke()

    # 6. Hardened mode refuses GTM_MODEL_KEY_RELAY_ENABLED=0
    with pytest.raises(RuntimeError, match="GTM_MODEL_KEY_RELAY_ENABLED=0"):
        maybe_attach_tenant_relay(
            {},
            provider="anthropic",
            default_base_url="https://api.anthropic.com",
            environ={"ENV": "production", "GTM_MODEL_KEY_RELAY_ENABLED": "0"},
        )

    # 7. Lease minted inside build_agent_options is revoked if launcher/provisioning fails
    pytest.importorskip("claude_agent_sdk")
    singleton = get_model_key_relay()
    before = singleton.active_lease_count
    repo = tmp_path / "repo"
    for d in ("plugin", "packs", "schemas"):
        (repo / d).mkdir(parents=True)
    ws_tree = prepare_workspace_cwd("ws-leak-check", repo)
    (ws_tree / "content").mkdir(exist_ok=True)
    (ws_tree / "profiles" / "acme").mkdir(parents=True, exist_ok=True)
    bad_cfg = dataclasses.replace(
        Config.from_env(repo_root=repo),
        content_root=ws_tree / "content",
        profiles_root=ws_tree / "profiles",
        persist_sessions=False,
    )
    confine = Confinement.for_workspace("ws-leak-check", repo, profile_name="acme")
    cb = make_headless_can_use_tool(confine=confine)
    monkeypatch.setenv("ANTHROPIC_API_KEY", REAL_KEY)
    monkeypatch.setenv("GTM_MODEL_KEY_RELAY_ENABLED", "1")
    monkeypatch.setenv("GTM_TENANT_LAUNCHER", "1")
    monkeypatch.setenv("GTM_TENANT_LAUNCHER_PATH", "/nonexistent/gtm-launch-missing")
    with pytest.raises(RuntimeError):
        build_agent_options(bad_cfg, "acme", can_use_tool=cb, hosted_workspace=True, cwd=ws_tree)
    assert singleton.active_lease_count == before


def test_relay_rejects_dot_segment_traversal_and_relays_non_anthropic_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream_server: str
) -> None:
    """F-02 / F-08 / RT3-07: closed path set blocks dot-segment traversal and non-Anthropic runs relay secrets without exposure."""
    relay = ModelKeyRelay()
    try:
        lease = relay.issue_lease(api_key=REAL_KEY, upstream_url=upstream_server)
        for bad_path in (
            "/v1/messages/../../v1/files",
            "/v1/messages/%2e%2e/%2e%2e/v1/files",
            "/v1/messages_evil",
        ):
            conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
            conn.request("POST", bad_path, body=b"{}", headers={"x-api-key": lease.token})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            assert resp.status == 404, bad_path
        assert _UpstreamRecorder.seen_paths == []
    finally:
        relay.close()

    from gtm_core.models import ModelSpec

    pytest.importorskip("claude_agent_sdk")
    ws_id = "ws-deepseek-relay"
    tree = prepare_workspace_cwd(ws_id, REPO)
    try:
        (tree / "content").mkdir(parents=True, exist_ok=True)
        (tree / "profiles" / "acme").mkdir(parents=True, exist_ok=True)
        tenant_cfg = dataclasses.replace(
            Config.from_env(repo_root=REPO),
            content_root=tree / "content",
            profiles_root=tree / "profiles",
            persist_sessions=False,
        )
        confine = Confinement.for_workspace(ws_id, REPO, profile_name="acme")
        cb = make_headless_can_use_tool(confine=confine)
        raw_ds_key = "sk-deepseek-synthetic-secret-do-not-leak"  # nosec B105
        ds_spec = ModelSpec(
            role="brain_plan",
            provider="deepseek",
            model="deepseek-chat",
            base_url=upstream_server,
            api_key_env="DEEPSEEK_API_KEY",
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", REAL_KEY)
        monkeypatch.setenv("DEEPSEEK_API_KEY", raw_ds_key)
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-cli-oauth-secret")
        monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "x-api-key: sk-ant-secret")
        monkeypatch.setenv("GTM_MODEL_KEY_RELAY_ENABLED", "1")
        monkeypatch.delenv("GTM_TENANT_LAUNCHER", raising=False)
        monkeypatch.setattr("agent.session.options.resolve_model", lambda *_a, **_kw: ds_spec)

        opts = build_agent_options(
            tenant_cfg, "acme", can_use_tool=cb, hosted_workspace=True, cwd=tree
        )
        try:
            assert opts.env["ANTHROPIC_API_KEY"].startswith(TOKEN_PREFIX)
            assert opts.env["ANTHROPIC_AUTH_TOKEN"] == ""
            assert opts.env["CLAUDE_CODE_OAUTH_TOKEN"] == ""
            assert opts.env["ANTHROPIC_CUSTOM_HEADERS"] == ""
            assert opts.env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
            assert raw_ds_key not in json.dumps(opts.env)
            assert REAL_KEY not in json.dumps(opts.env)
        finally:
            if getattr(opts, "_relay_lease", None) is not None:
                opts._relay_lease.revoke()
    finally:
        import shutil

        shutil.rmtree(tree, ignore_errors=True)


def test_build_agent_options_replaces_mcp_server_anthropic_keys_with_relay_leases(
    monkeypatch: pytest.MonkeyPatch, upstream_server: str
) -> None:
    """vision and judge MCP server env maps must carry relay capability tokens, never REAL_KEY."""
    import dataclasses
    import http.client
    import json
    import shutil
    from urllib.parse import urlsplit

    from gtm_core.models import ModelSpec

    pytest.importorskip("claude_agent_sdk")
    ws_id = "ws-mcp-relay"
    tree = prepare_workspace_cwd(ws_id, REPO)
    try:
        (tree / "profiles" / "acme").mkdir(parents=True, exist_ok=True)
        (tree / "content" / "acme").mkdir(parents=True, exist_ok=True)
        raw_ds_key = "sk-deepseek-synthetic-secret-do-not-leak"  # nosec B105
        ds_spec = ModelSpec(
            role="brain_plan",
            provider="deepseek",
            model="deepseek-chat",
            base_url=upstream_server,
            api_key_env="DEEPSEEK_API_KEY",
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", REAL_KEY)
        monkeypatch.setenv("ANTHROPIC_BASE_URL", upstream_server)
        monkeypatch.setenv("DEEPSEEK_API_KEY", raw_ds_key)
        monkeypatch.setenv("GTM_MODEL_KEY_RELAY_ENABLED", "1")
        monkeypatch.setenv("GTM_JUDGE_ENABLED", "1")
        monkeypatch.delenv("GTM_TENANT_LAUNCHER", raising=False)
        monkeypatch.setattr("agent.session.options.resolve_model", lambda *_a, **_kw: ds_spec)
        tenant_cfg = dataclasses.replace(
            Config.from_env(repo_root=REPO),
            content_root=tree / "content",
            profiles_root=tree / "profiles",
            persist_sessions=False,
        )
        confine = Confinement.for_workspace(ws_id, REPO, profile_name="acme")
        cb = make_headless_can_use_tool(confine=confine)
        opts = build_agent_options(
            tenant_cfg, "acme", can_use_tool=cb, hosted_workspace=True, cwd=tree
        )
        try:
            mcp_blob = json.dumps(opts.mcp_servers)
            assert REAL_KEY not in mcp_blob
            assert raw_ds_key not in mcp_blob
            for srv_name in ("vision", "judge"):
                srv_env = opts.mcp_servers[srv_name]["env"]
                assert srv_env["ANTHROPIC_API_KEY"].startswith(TOKEN_PREFIX)
                assert srv_env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
                parts = urlsplit(srv_env["ANTHROPIC_BASE_URL"])
                conn = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=5)
                conn.request(
                    "POST",
                    "/v1/messages",
                    body=b'{"model":"claude-haiku-4-5","max_tokens":1}',
                    headers={
                        "x-api-key": srv_env["ANTHROPIC_API_KEY"],
                        "content-type": "application/json",
                    },
                )
                resp = conn.getresponse()
                resp.read()
                conn.close()
                assert resp.status == 200
        finally:
            if getattr(opts, "_relay_lease", None) is not None:
                opts._relay_lease.revoke()
        # Extra child leases must also be revoked together with the parent lease.
        for srv_name in ("vision", "judge"):
            srv_env = opts.mcp_servers[srv_name]["env"]
            parts = urlsplit(srv_env["ANTHROPIC_BASE_URL"])
            conn = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=5)
            conn.request(
                "POST",
                "/v1/messages",
                body=b"{}",
                headers={"x-api-key": srv_env["ANTHROPIC_API_KEY"]},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            assert resp.status == 401
    finally:
        shutil.rmtree(tree, ignore_errors=True)


def test_relay_midstream_drop_no_502_injection_bad_port_and_mixed_auth_wrap() -> None:
    """Pass-5 Red-Team: mid-stream SSE drop never injects 502; invalid port -> 502; mixed auth wraps."""
    import http.client
    import socket
    import threading

    from agent.model_relay_attach import _attach_mcp_server_relays

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(2)
    up_port = listener.getsockname()[1]

    def _serve_truncated_sse() -> None:
        conn, _ = listener.accept()
        with conn:
            conn.recv(4096)
            conn.sendall(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
                b'10\r\ndata: {"n": 1}\n\n\r\n'
            )

    t = threading.Thread(target=_serve_truncated_sse, daemon=True)
    t.start()
    relay = ModelKeyRelay()
    try:
        lease = relay.issue_lease(api_key=REAL_KEY, upstream_url=f"http://127.0.0.1:{up_port}")
        with socket.create_connection(("127.0.0.1", relay.port), timeout=5) as sock:
            sock.sendall(
                f"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1:{relay.port}\r\n"
                f"x-api-key: {lease.token}\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}".encode()
            )
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        raw_resp = b"".join(chunks)
        assert raw_resp.startswith(b"HTTP/1.1 200 OK\r\n")
        assert b"HTTP/1.1 502" not in raw_resp

        bad_lease = relay.issue_lease(api_key=REAL_KEY, upstream_url="http://127.0.0.1:99999")
        c = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        c.request("POST", "/v1/messages", body=b"{}", headers={"x-api-key": bad_lease.token})
        r = c.getresponse()
        r.read()
        c.close()
        assert r.status == 502

        mixed = {
            "m": {
                "env": {
                    "ANTHROPIC_API_KEY": f"{TOKEN_PREFIX}existing",
                    "ANTHROPIC_AUTH_TOKEN": REAL_KEY,
                }
            }
        }
        attached = _attach_mcp_server_relays(
            mixed, primary_lease=None, default_deepseek_url="https://api.deepseek.com"
        )
        assert attached is not None
        assert mixed["m"]["env"]["ANTHROPIC_AUTH_TOKEN"].startswith(TOKEN_PREFIX)
        assert REAL_KEY not in mixed["m"]["env"]["ANTHROPIC_AUTH_TOKEN"]
        attached.revoke()
    finally:
        relay.close()
        listener.close()
