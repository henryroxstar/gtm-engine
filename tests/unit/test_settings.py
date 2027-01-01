"""Unit tests for gtm_core.settings (PRD-096 / PRD-100 HC-R1.2, HC-R3.2, HC-T2, HC-T10)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from gtm_core import settings as settings_mod
from gtm_core.deploy_env import ISOLATION_MODES, isolation_mode
from gtm_core.settings import SETTINGS_ENVS, get_settings, load_settings

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> None:
    settings_mod._cached_settings = None


def test_retired_isolation_and_bypass_flags_and_orphan_dirs_are_deleted() -> None:
    """HC-T2 (PRD-100 HC-R1.2): container_runner, orphan dirs, and all ALLOW_*/GTM_SETTINGS_ENFORCE vars are gone."""
    assert not (REPO / "agent" / "container_runner.py").exists()
    assert not (REPO / "tests" / "agent" / "test_container_runner.py").exists()
    assert not (REPO / "telegram").exists()
    assert not (REPO / "mcp_servers").exists()
    # PRD-108 ES-R5 added `ephemeral`, strictest first. It was pinned at two members to prove no
    # container_runner mode came back; `ephemeral` is not that mode — it is a per-run container
    # the sandboxd broker creates, with no in-process runner and no uid pool.
    assert ISOLATION_MODES == ("ephemeral", "launcher", "process")

    retired_vars = {
        "GTM_RUN_ISOLATION",
        "GTM_REQUIRE_SANDBOX_IN_PROD",
        "ALLOW_PROCESS_ISOLATION",
        "ALLOW_PROCESS_ISOLATION_REASON",
        "ALLOW_OPEN_EGRESS",
        "ALLOW_UNSCRUBBED_SUBPROCESS_ENV",
        "GTM_SETTINGS_ENFORCE",
    }
    assert not (retired_vars & set(SETTINGS_ENVS))
    assert not any(v.startswith("ALLOW_") for v in SETTINGS_ENVS)


def test_invalid_values_refuse_boot() -> None:
    """ST-T1: invalid unisolated UUIDs or non-bool kill switches raise."""
    with pytest.raises((ValidationError, ValueError)):
        load_settings(
            environ={"ENV": "development", "GTM_UNISOLATED_WORKSPACE_IDS": "not-a-uuid:2026-12-01"}
        )

    with pytest.raises((ValidationError, ValueError)):
        load_settings(environ={"ENV": "development", "GTM_DNC_ADD_ENABLED": "maybe"})

    with pytest.raises((ValidationError, ValueError)):
        load_settings(environ={"ENV": 123})  # type: ignore[dict-item]


def test_reservation_and_company_turn_interlock() -> None:
    """HC-T10 (PRD-100 HC-R3.2): COST_RESERVATION_ENABLED=1 + GTM_COMPANY_TURN_ENABLED=1 is refused."""
    with pytest.raises(RuntimeError, match="COST_RESERVATION_ENABLED"):
        load_settings(
            environ={
                "ENV": "development",
                "COST_RESERVATION_ENABLED": "1",
                "GTM_COMPANY_TURN_ENABLED": "1",
            }
        )
    # Either one alone is permitted (PRD-101: COST_RESERVATION_ENABLED defaults True,
    # so GTM_COMPANY_TURN_ENABLED=1 needs explicit COST_RESERVATION_ENABLED=0)
    assert (
        load_settings(
            environ={"ENV": "development", "COST_RESERVATION_ENABLED": "1"}
        ).cost_reservation_enabled
        is True
    )
    assert (
        load_settings(
            environ={
                "ENV": "development",
                "COST_RESERVATION_ENABLED": "0",
                "GTM_COMPANY_TURN_ENABLED": "1",
            }
        ).gtm_company_turn_enabled
        is True
    )


def test_kill_switch_defaults_and_typo_detection(caplog: pytest.LogCaptureFixture) -> None:
    """ST-T2: default-closed vs default-open switches and near-miss typo warning."""
    caplog.set_level(logging.WARNING)
    s = load_settings(
        environ={
            "ENV": "development",
            "GTM_EMAIL_ENROLL_ENABLED": "",
            "GTM_AGENT_TRIGGERS_ENABLED": "1",
            "GTM_EMAIL_ENROLL_ENABLD": "0",
        }
    )
    # Default closed
    assert s.gtm_dnc_add_enabled is False
    assert s.hermes_schedule_enabled is False
    assert s.hermes_publish_enabled is False
    assert s.reply_send_enabled is False
    # PRD-101 PI-R1.2: cost_reservation_enabled defaults to True
    assert s.cost_reservation_enabled is True
    assert s.gtm_company_turn_enabled is False
    assert s.gtm_mcp_reservation_enabled is False
    assert s.gtm_agent_provision_enabled is False
    # Default open
    assert s.gtm_model_key_relay_enabled is True
    assert s.gtm_email_enroll_enabled is True
    assert s.gtm_run_charging_enabled is True
    assert s.queue_worker_enabled is True
    assert s.ratelimit_enabled is True
    assert s.billing_service_enabled is True
    assert s.gtm_sequencer_providers_enabled == "saleshandy"

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("GTM_EMAIL_ENROLL_ENABLD" in m for m in warnings)
    assert not any("GTM_AGENT_TRIGGERS_ENABLED" in m for m in warnings)


def test_existing_readers_delegate_to_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """ST-T3: deploy_env, ssrf_guard, agent/session, and Config.from_env coexist cleanly."""
    from agent.config import Config
    from agent.session import _tenant_env
    from gtm_core.ssrf_guard import SSRFProhibitedError, validate_and_resolve_url

    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("GTM_TENANT_LAUNCHER", "1")
    monkeypatch.setenv("GTM_OUTBOUND_ALLOWLIST", "api.example.com")
    monkeypatch.setenv("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", "1")
    s = load_settings()
    assert isolation_mode() == "launcher"
    assert get_settings().gtm_outbound_allowlist == "api.example.com"
    assert s.claude_code_subprocess_env_scrub is True

    with pytest.raises(SSRFProhibitedError, match="allowlist"):
        validate_and_resolve_url("https://other.example.net/v1")

    cfg = Config.from_env(repo_root=tmp_path)
    assert cfg.repo_root == tmp_path
    sub_env = _tenant_env({"PATH": "/usr/bin"}, cfg)
    assert sub_env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "0"
    assert sub_env["PYTHONNOUSERSITE"] == "1"
    assert sub_env["PYTHONSAFEPATH"] == "1"


@pytest.mark.parametrize("env_name", ["production", "staging", "Staging", "unknown-env"])
@pytest.mark.parametrize("service", ["api", "worker", "mcp"])
def test_hardened_unconditionally_requires_tenant_launcher(env_name: str, service: str) -> None:
    """HC-T2: hardened env unconditionally refuses process mode and names both GTM_TENANT_LAUNCHER=1 and ENV=development."""
    with pytest.raises(RuntimeError) as exc_info:
        load_settings(
            service=service,  # type: ignore[arg-type]
            environ={"ENV": env_name, "GTM_TENANT_LAUNCHER": "0"},
        )
    msg = str(exc_info.value)
    assert env_name in msg
    assert "GTM_TENANT_LAUNCHER=1" in msg
    assert "ENV=development" in msg

    s = load_settings(
        service=service,  # type: ignore[arg-type]
        environ={"ENV": env_name, "GTM_TENANT_LAUNCHER": "1"},
    )
    assert s.gtm_tenant_launcher is True


def test_synthetic_environ_does_not_pollute_global_settings_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PRD-100 HC-R1.2 / HC-R1.3: synthetic environ leaves global cache intact and the hardened relay cannot be disabled."""
    monkeypatch.setenv("ENV", "test")
    settings_mod._cached_settings = None
    base = load_settings(service="api")
    assert base.env == "test"

    # Passing explicit `environ=` validates without overwriting `_cached_settings`
    synth = load_settings(
        service="worker", environ={"ENV": "production", "GTM_TENANT_LAUNCHER": "1"}
    )
    assert synth.env == "production"
    assert get_settings().env == "test"

    # Hardened stack refuses GTM_MODEL_KEY_RELAY_ENABLED=0
    with pytest.raises(RuntimeError, match="GTM_MODEL_KEY_RELAY_ENABLED=1"):
        load_settings(
            service="worker",
            environ={
                "ENV": "production",
                "GTM_TENANT_LAUNCHER": "1",
                "GTM_MODEL_KEY_RELAY_ENABLED": "0",
            },
        )


# ── ES-T9 (PRD-108 ES-R5): the sandbox mode selector and the posture it implies ─────────────────


def test_es_t9_a_development_stack_defaults_to_local_and_a_hardened_one_to_process() -> None:
    """ES-T9 positive leg: `ENV=development` gets no boundary; a hosted box keeps gtm-launch.

    `local` on a laptop is the point — there is no broker, no bridge and no firewall unit there.
    `process` on a hosted box is the shipped PRD-106 posture, so a stack that has never heard of
    `GTM_SANDBOX_MODE` keeps exactly the isolation it has today. `ephemeral` is never a default: it
    needs a broker socket and a host firewall, and defaulting to it would turn a missing `sandboxd`
    into a boot failure on every box that has not been provisioned for one.
    """
    from gtm_core.sandbox_mode import default_sandbox_mode, sandbox_mode

    assert default_sandbox_mode("development") == "local"
    assert default_sandbox_mode("production") == "process"
    assert default_sandbox_mode("staging") == "process"
    assert sandbox_mode("development", {}) == "local"
    assert sandbox_mode("production", {}) == "process"
    assert sandbox_mode("production", {"GTM_SANDBOX_MODE": "ephemeral"}) == "ephemeral"
    # `none` and `disabled` are accepted spellings of `local`, so an env file written against the
    # implementation plan is not silently ignored over a synonym.
    assert sandbox_mode("production", {"GTM_SANDBOX_MODE": "none"}) == "local"
    assert sandbox_mode("production", {"GTM_SANDBOX_MODE": "disabled"}) == "local"


def test_es_t9_production_with_local_sandbox_mode_raises() -> None:
    """ES-T9 negative leg, exactly as the test plan states it.

    `local` means tenant code in the worker's own process, sharing its network namespace, cgroup and
    uid. Refusing at boot rather than reporting it from `/health/ready` is the difference between an
    operator finding it at deploy time and a tenant's run finding it first.
    """
    from gtm_core.deploy_env import check_sandbox_mode

    with pytest.raises(RuntimeError, match="no isolation boundary"):
        check_sandbox_mode("local", "production")
    with pytest.raises(RuntimeError, match="no isolation boundary"):
        check_sandbox_mode("none", "production")
    # A laptop may, and a hosted box may run either of the two real boundaries.
    assert check_sandbox_mode("local", "development") == "local"
    assert check_sandbox_mode("process", "production") == "process"
    assert check_sandbox_mode("ephemeral", "production") == "ephemeral"


def test_es_t9_isolation_mode_follows_the_selector_and_short_circuits_the_launcher_check() -> None:
    """What `/health/ready` reports is what the guards decided on — never a second copy.

    `ephemeral` short-circuits `GTM_TENANT_LAUNCHER` on purpose (EA-21): the container IS the
    boundary, so a box running every run in a disposable CapDrop=ALL container must not be refused
    for lacking a setuid launcher it does not use. Requiring both would mean `ephemeral` could never
    be turned on without also turning on the thing it replaces.
    """
    settings_mod._cached_settings = None
    monkey_env = os.environ
    saved = {
        k: monkey_env.get(k)
        for k in ("GTM_SANDBOX_MODE", "GTM_SANDBOX_CANARY_PCT", "GTM_TENANT_LAUNCHER", "ENV")
    }
    try:
        monkey_env["ENV"] = "production"
        monkey_env.pop("GTM_SANDBOX_MODE", None)
        monkey_env.pop("GTM_SANDBOX_CANARY_PCT", None)
        monkey_env.pop("GTM_TENANT_LAUNCHER", None)
        assert isolation_mode() == "process"
        monkey_env["GTM_TENANT_LAUNCHER"] = "1"
        assert isolation_mode() == "launcher"
        monkey_env["GTM_SANDBOX_MODE"] = "ephemeral"
        # Partial canary (default 0%) must not short-circuit the launcher posture.
        assert isolation_mode() == "launcher"
        monkey_env["GTM_SANDBOX_CANARY_PCT"] = "100"
        assert isolation_mode() == "ephemeral", "the container boundary outranks the launcher flag"
        monkey_env["GTM_SANDBOX_MODE"] = "local"
        assert isolation_mode() == "launcher"
    finally:
        for key, value in saved.items():
            if value is None:
                monkey_env.pop(key, None)
            else:
                monkey_env[key] = value


@pytest.mark.private_tree
def test_es_t9_every_admitting_service_sees_the_same_mode_variable() -> None:
    """api, worker and mcp all admit runs, so all three must read the same selector.

    The compose-level version of this is
    ``tests/contracts/test_admitting_services_share_isolation_env.py``; this is the code-level half —
    the variable name has one home, and `SETTINGS_ENVS` is where a boot-time setting is declared.
    """
    from gtm_core.sandbox_mode import SANDBOX_MODE_ENV

    assert SANDBOX_MODE_ENV == "GTM_SANDBOX_MODE"
    compose = (REPO / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert compose.count("GTM_SANDBOX_MODE: ${GTM_SANDBOX_MODE:-}") == 3, (
        "api, worker and mcp must each forward GTM_SANDBOX_MODE with an identical default"
    )
