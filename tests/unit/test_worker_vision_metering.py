"""DeepSeek worker and Haiku vision metering tests (PRD-113 M-R4 / T-M5).

Uses ``httpx.MockTransport`` (provider is mocked, never the metering property):
  1. 200 with ``usage`` and malformed ``choices``/``content`` records the cost row and returns error string.
  2. Ledger write failure logs ERROR + traceback, calls ``capture_exception``, and appends ``metering_lost``.
  3. Exhausted profile budget makes zero HTTP requests and returns ``budget exhausted``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import httpx
import pytest


def test_t_m5_worker_meters_usage_even_when_choices_malformed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-M5: DeepSeek 200 with usage + malformed choices records cost and returns worker-error."""
    from agent.mcp.worker import server as worker

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.setenv(worker._SPEC.api_key_env, "sk-test-fictional-key")
    monkeypatch.setattr(worker, "_budget_ok", lambda profile: True)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
                "choices": [],  # malformed: missing choices[0]
            },
        )

    transport = httpx.MockTransport(handler)
    out = asyncio.run(
        worker._chat([{"role": "user", "content": "hi"}], op="summarize", transport=transport)
    )
    assert calls == 1
    assert out.startswith("[worker-error]")
    assert "choices" in out

    costs_file = tmp_path / "acme-example" / "costs.jsonl"
    assert costs_file.exists(), "cost row must be written before choices extraction"
    rows = [
        json.loads(line) for line in costs_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(rows) == 1
    assert rows[0]["tool"] == "deepseek-worker"
    assert rows[0]["prompt_tokens"] == 1000
    assert rows[0]["completion_tokens"] == 500
    assert rows[0]["cost_usd"] > 0


def test_t_m5_worker_ledger_failure_logs_sentry_and_appends_metering_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """T-M5: metering write failure logs ERROR, calls capture_exception, and appends metering_lost."""
    import gtm_core.observability as obs
    from agent.mcp.worker import server as worker
    from gtm_core.ledgers import Ledgers

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))

    captured: list[BaseException] = []
    monkeypatch.setattr(obs, "capture_exception", lambda exc: captured.append(exc) or True)

    real_append = Ledgers.append_cost
    seen_calls = 0

    def flaky_append(self: Ledgers, record: dict, *, once: object = None) -> dict:
        nonlocal seen_calls
        seen_calls += 1
        if seen_calls == 1:
            raise OSError("transient ledger lock timeout")
        return real_append(self, record, once=once)

    monkeypatch.setattr(Ledgers, "append_cost", flaky_append)

    with caplog.at_level(logging.ERROR):
        worker._meter("draft", {"prompt_tokens": 200, "completion_tokens": 100})

    assert any(isinstance(exc, OSError) for exc in captured)
    assert any(rec.levelno >= logging.ERROR and rec.exc_info for rec in caplog.records)

    costs_file = tmp_path / "acme-example" / "costs.jsonl"
    rows = [
        json.loads(line) for line in costs_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(rows) == 1
    assert rows[0]["kind"] == "metering_lost"
    assert rows[0]["tool"] == "deepseek-worker"
    assert rows[0]["op"] == "draft"


def test_t_m5_worker_exhausted_budget_makes_zero_http_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-M5: exhausted profile budget refuses before any HTTP call."""
    from agent.mcp.worker import server as worker

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.setenv(worker._SPEC.api_key_env, "sk-test-fictional-key")
    monkeypatch.setattr(worker, "_budget_ok", lambda profile: False)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    transport = httpx.MockTransport(handler)
    out = asyncio.run(
        worker._chat([{"role": "user", "content": "hi"}], op="draft", transport=transport)
    )
    assert out == "[worker-error] budget exhausted"
    assert calls == 0


def test_t_m5_vision_meters_usage_on_malformed_content_and_respects_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-M5: vision worker meters before text extraction and stops on exhausted budget."""
    from agent.mcp.vision import server as vision

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.setenv(vision._SPEC.api_key_env, "sk-ant-test-fictional-key")

    img = tmp_path / "acme-example" / "uploads" / "shot.png"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

    # 1. Exhausted budget -> 0 HTTP calls
    monkeypatch.setattr(vision, "_budget_ok", lambda profile: False)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "usage": {"input_tokens": 800, "output_tokens": 120},
                "content": [],  # malformed: no text block
            },
        )

    transport = httpx.MockTransport(handler)
    out_exhausted = asyncio.run(vision._extract(str(img), "", transport=transport))
    assert out_exhausted == "[vision-error] budget exhausted"
    assert calls == 0

    # 2. Under budget + malformed content -> cost recorded, error string returned
    monkeypatch.setattr(vision, "_budget_ok", lambda profile: True)
    out_bad = asyncio.run(vision._extract(str(img), "", transport=transport))
    assert calls == 1
    assert out_bad.startswith("[vision-error]")

    costs_file = tmp_path / "acme-example" / "costs.jsonl"
    rows = [
        json.loads(line) for line in costs_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(rows) == 1
    assert rows[0]["tool"] == "vision-worker"
    assert rows[0]["input_tokens"] == 800
    assert rows[0]["cost_usd"] > 0


def test_t_m5_real_unmocked_vps_budget_guard_and_hosted_cap_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PRD-113 M-R4: exercise real _budget_ok (no monkeypatch) on operator & hosted runs."""
    from datetime import UTC, datetime

    from agent.mcp.vision import server as vision
    from agent.mcp.worker import server as worker
    from agent.mcp_stdio_env import stamp_stdio_children

    profile_dir = tmp_path / "profiles" / "acme-example"
    profile_dir.mkdir(parents=True)
    (profile_dir / "PROFILE.md").write_text("monthly_tool_budget_usd: 10.0\n", encoding="utf-8")

    content_dir = tmp_path / "content" / "acme-example"
    content_dir.mkdir(parents=True)
    now_iso = datetime.now(UTC).isoformat()
    (content_dir / "costs.jsonl").write_text(
        json.dumps({"ts": now_iso, "cost_usd": 60.0, "tool": "brain"}) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(tmp_path / "profiles"))
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path / "content"))
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("GTM_WORKSPACE_MONTHLY_CAP_USD", raising=False)

    # 1. Operator VPS run: real vps_budget_ok refuses ($60 spent > $10 PROFILE.md cap).
    assert worker._budget_ok("acme-example") is False
    assert vision._budget_ok("acme-example") is False

    # 2. Hosted run WITHOUT forwarded workspace cap: does NOT falsely refuse against $50 default.
    monkeypatch.setenv("GTM_WORKSPACE_ID", "00000000-0000-0000-0000-000000000001")
    assert worker._budget_ok("acme-example") is True
    assert vision._budget_ok("acme-example") is True

    # 3. Hosted run WITH forwarded workspace cap (e.g. $200 Pro+ vs $10 Starter): respects real cap.
    monkeypatch.setenv("GTM_WORKSPACE_MONTHLY_CAP_USD", "200.0")
    servers = {
        "worker": {"type": "stdio", "env": {"GTM_CONTENT_ROOT": str(tmp_path / "content")}},
    }
    stamp_stdio_children(servers, "run-123")
    assert servers["worker"]["env"]["GTM_WORKSPACE_MONTHLY_CAP_USD"] == "200.0"
    assert worker._budget_ok("acme-example") is True
    assert vision._budget_ok("acme-example") is True

    monkeypatch.setenv("GTM_WORKSPACE_MONTHLY_CAP_USD", "10.0")
    assert worker._budget_ok("acme-example") is False
    assert vision._budget_ok("acme-example") is False


def test_t_m5_missing_usage_logs_loudly_and_appends_metering_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """PRD-113 M-R4: HTTP 200 with missing/null usage logs ERROR + Sentry and writes metering_lost."""
    import gtm_core.observability as obs
    from agent.mcp.vision import server as vision
    from agent.mcp.worker import server as worker

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    captured: list[BaseException] = []
    monkeypatch.setattr(obs, "capture_exception", lambda exc: captured.append(exc) or True)

    with caplog.at_level(logging.ERROR):
        worker._meter("draft", None)
        vision._meter(None)

    assert len(captured) == 2
    assert any(rec.levelno >= logging.ERROR for rec in caplog.records)
    costs_file = tmp_path / "acme-example" / "costs.jsonl"
    rows = [
        json.loads(line) for line in costs_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert [r["kind"] for r in rows] == ["metering_lost", "metering_lost"]
    assert {r["tool"] for r in rows} == {"deepseek-worker", "vision-worker"}


def test_t_m5_single_store_unavailable_never_crashes_meter_budget_or_denial_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PRD-113 M-R4 & M-R6: RuntimeStateUnavailable is caught loudly and never crashes tool calls."""
    import gtm_core.observability as obs
    from agent import denial_log
    from agent.config import Config
    from agent.mcp.vision import server as vision
    from agent.mcp.worker import server as worker
    from gtm_core.ledgers import Ledgers
    from gtm_core.runtime_state import RuntimeStateUnavailable

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    captured: list[BaseException] = []
    monkeypatch.setattr(obs, "capture_exception", lambda exc: captured.append(exc) or True)

    def _boom(*_a, **_kw):
        raise RuntimeStateUnavailable("relay down")

    monkeypatch.setattr(Ledgers, "append_cost", _boom)
    monkeypatch.setattr(Ledgers, "append_denial", _boom)
    monkeypatch.setattr("agent.budget.vps_budget_ok", _boom)

    assert worker._budget_ok("acme-example") is True
    assert vision._budget_ok("acme-example") is True
    worker._meter("draft", {"prompt_tokens": 10, "completion_tokens": 5})
    vision._meter({"input_tokens": 10, "output_tokens": 5})
    denial_log.record_permission_event(
        Config.from_env(),
        "acme-example",
        tool_name="Bash",
        tool_input={"command": "curl https://example.com"},
        decision="deny",
        outcome="blocked",
        source="operator",
    )
    assert any(isinstance(exc, RuntimeStateUnavailable) for exc in captured)


def test_rt4_empty_null_bool_usage_and_single_store_misconfigured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PRD-113 RT-4: empty/null/bool/wrong-schema usage writes metering_lost;
    HostedSingleStoreMisconfigured is caught loudly instead of crashing."""
    import gtm_core.observability as obs
    from agent import denial_log
    from agent.config import Config
    from agent.mcp.vision import server as vision
    from agent.mcp.worker import server as worker
    from gtm_core.ledgers import Ledgers
    from gtm_core.runtime_state import HostedSingleStoreMisconfigured

    monkeypatch.setenv("GTM_PROFILE", "acme-example")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    captured: list[BaseException] = []
    monkeypatch.setattr(obs, "capture_exception", lambda exc: captured.append(exc) or True)

    for bad_worker_usage in (
        {},
        {"prompt_tokens": None, "completion_tokens": 5},
        {"prompt_tokens": True, "completion_tokens": 5},
        {"input_tokens": 5000, "output_tokens": 1200},
    ):
        worker._meter("draft", bad_worker_usage)

    for bad_vision_usage in (
        {},
        {"input_tokens": None, "output_tokens": 5},
        {"input_tokens": 5, "output_tokens": False},
        {"prompt_tokens": 5000, "completion_tokens": 1200},
    ):
        vision._meter(bad_vision_usage)

    costs_file = tmp_path / "acme-example" / "costs.jsonl"
    rows = [
        json.loads(line) for line in costs_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(rows) == 8
    assert all(r.get("kind") == "metering_lost" for r in rows)
    assert len(captured) == 8

    def _misconfigured(*_a, **_kw):
        raise HostedSingleStoreMisconfigured("missing workspace id")

    monkeypatch.setattr(Ledgers, "append_cost", _misconfigured)
    monkeypatch.setattr(Ledgers, "append_denial", _misconfigured)
    monkeypatch.setattr("agent.budget.vps_budget_ok", _misconfigured)

    assert worker._budget_ok("acme-example") is True
    assert vision._budget_ok("acme-example") is True
    worker._meter("draft", {"prompt_tokens": 10, "completion_tokens": 5})
    vision._meter({"input_tokens": 10, "output_tokens": 5})
    denial_log.record_permission_event(
        Config.from_env(),
        "acme-example",
        tool_name="Bash",
        tool_input={"command": "curl https://example.com"},
        decision="deny",
        outcome="blocked",
        source="operator",
    )
    assert any(isinstance(exc, HostedSingleStoreMisconfigured) for exc in captured)
