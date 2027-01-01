"""Unit tests for systemd/host-health.py and pack_executor node_failed ERROR logging."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
HOST_HEALTH_PATH = REPO / "systemd" / "host-health.py"


def _load_host_health():
    if not HOST_HEALTH_PATH.is_file():
        pytest.skip("systemd/host-health.py not present (private deploy surface)")
    spec = importlib.util.spec_from_file_location("gtm_host_health", HOST_HEALTH_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_parse_sentry_dsn_valid_and_invalid():
    hh = _load_host_health()
    url, key = hh.parse_sentry_dsn("https://abc123@o1.ingest.sentry.io/4512316237283328")
    assert url == "https://o1.ingest.sentry.io/api/4512316237283328/store/"
    assert key == "abc123"
    with pytest.raises(ValueError):
        hh.parse_sentry_dsn("not-a-dsn")


def test_check_memory_triggers_above_threshold(tmp_path: Path):
    hh = _load_host_health()
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       1000000 kB\nMemAvailable:     50000 kB\n", encoding="utf-8")
    findings = hh.check_memory(meminfo, error_pct=92.0)
    assert len(findings) == 1
    assert findings[0].key == "memory_pressure"
    assert findings[0].level == "error"

    meminfo.write_text("MemTotal:       1000000 kB\nMemAvailable:    400000 kB\n", encoding="utf-8")
    assert hh.check_memory(meminfo, error_pct=92.0) == []


def test_evaluate_docker_inspect_catches_oom_unhealthy_failed_and_ignores_unrelated():
    hh = _load_host_health()
    records: list[dict[str, Any]] = [
        {
            "Name": "/gtm_infra_prd-worker-1",
            "Config": {"Labels": {"com.docker.compose.project": "gtm_infra_prd"}},
            "State": {
                "Status": "running",
                "ExitCode": 137,
                "OOMKilled": True,
                "Health": {"Status": "unhealthy"},
            },
            "RestartCount": 2,
        },
        {
            "Name": "/motion-renderer",
            "Config": {"Labels": {}},
            "State": {"Status": "exited", "ExitCode": 1, "OOMKilled": False},
            "RestartCount": 0,
        },
        {
            "Name": "/unrelated-container",
            "Config": {"Labels": {"com.docker.compose.project": "other"}},
            "State": {"Status": "exited", "ExitCode": 1, "OOMKilled": True},
            "RestartCount": 10,
        },
    ]
    findings = hh.evaluate_docker_inspect(records, restart_threshold=5)
    keys = {f.key for f in findings}
    assert "container_oom:gtm_infra_prd-worker-1" in keys
    assert "container_unhealthy:gtm_infra_prd-worker-1" in keys
    assert "container_failed:motion-renderer" in keys
    assert all("unrelated-container" not in k for k in keys)


def test_filter_with_cooldown_suppresses_repeat_and_resets_on_recovery(tmp_path: Path):
    hh = _load_host_health()
    state = tmp_path / "state.json"
    f = hh.Finding(key="disk_critical:/", level="error", message="disk full", extra={})

    # First occurrence fires immediately.
    assert len(hh.filter_with_cooldown([f], state, cooldown_s=21600, now_ts=1000.0)) == 1
    # Repeat within 6h is suppressed.
    assert hh.filter_with_cooldown([f], state, cooldown_s=21600, now_ts=2000.0) == []
    # After 6h it fires again.
    assert len(hh.filter_with_cooldown([f], state, cooldown_s=21600, now_ts=23000.0)) == 1
    # Recovery prunes the key, so a new failure right after fires immediately.
    assert hh.filter_with_cooldown([], state, cooldown_s=21600, now_ts=23100.0) == []
    assert len(hh.filter_with_cooldown([f], state, cooldown_s=21600, now_ts=23200.0)) == 1
