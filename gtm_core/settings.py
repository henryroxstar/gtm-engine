"""Central typed startup settings for api, worker, and mcp (PRD-096 / PRD-100 HC-R1.2 & HC-R3.2).

Single hardened isolation invariant: ``ENV in {"development", "test"}`` is ``lenient`` (process mode
permitted for local laptop and CI unit tests); any hardened ``ENV`` (``production``, ``staging``, or an
unrecognised name) unconditionally requires ``GTM_TENANT_LAUNCHER=1`` with zero ``ALLOW_*`` or
``GTM_SETTINGS_ENFORCE`` bypass variables.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from .deploy_env import flag_truthy, is_hardened, unisolated_workspaces
from .settings_guards import parse_rlimit_as, require_signup_grant_key

log = logging.getLogger(__name__)
_OVERRIDE_ENVIRON: ContextVar[bool] = ContextVar("_OVERRIDE_ENVIRON", default=False)
_TRUTHY_LITERALS = frozenset({"1", "true", "yes", "on"})
_FALSY_LITERALS = frozenset({"0", "false", "no", "off"})
# Literal env var tuples so scripts/env_registry.py and test_service_env_reachability.py see every var.
SETTINGS_ENVS: tuple[str, ...] = (
    "ENV",
    "OAUTH_ISSUER_URL",
    "GTM_TENANT_LAUNCHER",
    "GTM_UNISOLATED_WORKSPACE_IDS",
    "GTM_RLIMIT_AS",
    "GTM_OUTBOUND_ALLOWLIST",
    "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB",
    "GTM_MODEL_KEY_RELAY_ENABLED",
    "GTM_DNC_ADD_ENABLED",
    "HERMES_SCHEDULE_ENABLED",
    "HERMES_PUBLISH_ENABLED",
    "REPLY_SEND_ENABLED",
    "COST_RESERVATION_ENABLED",
    "GTM_COMPANY_TURN_ENABLED",
    "GTM_MCP_RESERVATION_ENABLED",
    "GTM_AGENT_PROVISION_ENABLED",
    "GTM_EMAIL_ENROLL_ENABLED",
    "GTM_RUN_CHARGING_ENABLED",
    "QUEUE_WORKER_ENABLED",
    "RATELIMIT_ENABLED",
    "BILLING_SERVICE_ENABLED",
    "GTM_SEQUENCER_PROVIDERS_ENABLED",
)

KNOWN_ENABLED_ENVS: frozenset[str] = frozenset(
    {
        "GTM_MODEL_KEY_RELAY_ENABLED",
        "GTM_DNC_ADD_ENABLED",
        "HERMES_SCHEDULE_ENABLED",
        "HERMES_PUBLISH_ENABLED",
        "REPLY_SEND_ENABLED",
        "COST_RESERVATION_ENABLED",
        "GTM_COMPANY_TURN_ENABLED",
        "GTM_MCP_RESERVATION_ENABLED",
        "GTM_AGENT_PROVISION_ENABLED",
        "GTM_EMAIL_ENROLL_ENABLED",
        "GTM_RUN_CHARGING_ENABLED",
        "QUEUE_WORKER_ENABLED",
        "RATELIMIT_ENABLED",
        "BILLING_SERVICE_ENABLED",
        "GTM_SEQUENCER_PROVIDERS_ENABLED",
        "GTM_AGENT_TRIGGERS_ENABLED",
        "GTM_PUSH_DIGEST_ENABLED",
        "GTM_REVIEW_REMINDER_ENABLED",
        "GTM_HANDOFFS_ENABLED",
        "GTM_AGENT_PROPOSALS_ENABLED",
        "GTM_OAUTH_CIMD_ENABLED",
        "GTM_WEB_SESSION_COOKIE_ENABLED",
        "GTM_WEB_EXTRACT_ENABLED",
        "GTM_CXO_SIGNAL_GATE_ENABLED",
        "GTM_SCREEN_UI_HTML_ENABLED",
        "GTM_RETENTION_SWEEP_ENABLED",
        "GTM_ARTIFACT_REDIRECT_ENABLED",
        "GTM_CAPABILITY_AUTOSET_ENABLED",
    }
)


def _parse_bool_flag(
    raw: Any,
    *,
    default: bool,
    truthy: frozenset[str] = _TRUTHY_LITERALS,
    falsy: frozenset[str] = _FALSY_LITERALS,
) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    text = str(raw).strip()
    if not text:
        return default
    lowered = text.lower()
    if lowered not in truthy and lowered not in falsy:
        raise ValueError(f"invalid boolean flag value: {raw!r}")
    return lowered in truthy


def _f(
    default: Any,
    *,
    alias: str,
    section: str,
    direction: str,
    description: str,
) -> Any:
    return Field(
        default=default,
        validation_alias=alias,
        description=description,
        json_schema_extra={
            "env_var": alias,
            "section": section,
            "direction": direction,
        },
    )


class Settings(BaseSettings):
    """Flat typed startup settings loaded once per service process."""

    model_config = SettingsConfigDict(
        extra="ignore",
        populate_by_name=True,
        case_sensitive=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        if _OVERRIDE_ENVIRON.get():
            return (init_settings,)
        return (init_settings, env_settings, dotenv_settings, file_secret_settings)

    # Environment
    env: str = _f(
        "production",
        alias="ENV",
        section="Environment",
        direction="hardened",
        description="Deploy environment name (development/test are lenient; all others hardened).",
    )
    oauth_issuer_url: str = _f(
        "",
        alias="OAUTH_ISSUER_URL",
        section="Auth",
        direction="closed",
        description="Canonical https OAuth issuer URL (required at api startup when hardened).",
    )

    # Isolation
    gtm_tenant_launcher: bool = _f(
        False,
        alias="GTM_TENANT_LAUNCHER",
        section="Isolation",
        direction="closed",
        description="Enable per-workspace OS UID tenant launcher isolation (mandatory when hardened).",
    )
    gtm_unisolated_workspace_ids: str = _f(
        "",
        alias="GTM_UNISOLATED_WORKSPACE_IDS",
        section="Isolation",
        direction="closed",
        description="Comma-separated <uuid>:<YYYY-MM-DD> allowlist for unisolated dev/test process runs.",
    )
    gtm_rlimit_as: str = _f(
        "",
        alias="GTM_RLIMIT_AS",
        section="Isolation",
        direction="closed",
        description="Tenant-run address-space ceiling in bytes (empty/0 = unset; else 16 GiB..128 GiB).",
    )

    # Egress
    gtm_outbound_allowlist: str = _f(
        "",
        alias="GTM_OUTBOUND_ALLOWLIST",
        section="Egress",
        direction="open",
        description="Comma-separated outbound host allowlist for web_extract (empty = SSRF-guarded public hosts).",
    )

    # Subprocess & Model Key Relay
    claude_code_subprocess_env_scrub: bool = _f(
        False,
        alias="CLAUDE_CODE_SUBPROCESS_ENV_SCRUB",
        section="Subprocess",
        direction="closed",
        description="Scrub environment variables in Claude Code subprocesses via bubblewrap.",
    )
    gtm_model_key_relay_enabled: bool = _f(
        True,
        alias="GTM_MODEL_KEY_RELAY_ENABLED",
        section="Subprocess",
        direction="open",
        description="Route tenant Anthropic turns through loopback ModelKeyRelay capability tokens.",
    )

    # Kill switches (default closed)
    gtm_dnc_add_enabled: bool = _f(
        False,
        alias="GTM_DNC_ADD_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable adding contacts to DNC lists.",
    )
    hermes_schedule_enabled: bool = _f(
        False,
        alias="HERMES_SCHEDULE_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable Hermes scheduled publishing.",
    )
    hermes_publish_enabled: bool = _f(
        False,
        alias="HERMES_PUBLISH_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable Hermes publishing.",
    )
    reply_send_enabled: bool = _f(
        False,
        alias="REPLY_SEND_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable sending outbound replies.",
    )
    cost_reservation_enabled: bool = _f(
        True,
        alias="COST_RESERVATION_ENABLED",
        section="KillSwitches",
        direction="open",
        description="Enable upfront cost reservation checks.",
    )
    gtm_company_turn_enabled: bool = _f(
        False,
        alias="GTM_COMPANY_TURN_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable per-company turn parking (mutually exclusive with COST_RESERVATION_ENABLED).",
    )
    gtm_mcp_reservation_enabled: bool = _f(
        False,
        alias="GTM_MCP_RESERVATION_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable upfront credit reservations on MCP tool calls.",
    )
    gtm_agent_provision_enabled: bool = _f(
        False,
        alias="GTM_AGENT_PROVISION_ENABLED",
        section="KillSwitches",
        direction="closed",
        description="Enable automated agent provisioning.",
    )

    # Kill switches (default open)
    gtm_email_enroll_enabled: bool = _f(
        True,
        alias="GTM_EMAIL_ENROLL_ENABLED",
        section="KillSwitches",
        direction="open",
        description="Enable enrolling prospects into email sequences.",
    )
    gtm_run_charging_enabled: bool = _f(
        True,
        alias="GTM_RUN_CHARGING_ENABLED",
        section="KillSwitches",
        direction="open",
        description="Enable wallet charging for runs.",
    )
    queue_worker_enabled: bool = _f(
        True,
        alias="QUEUE_WORKER_ENABLED",
        section="KillSwitches",
        direction="open",
        description="Enable background queue worker execution.",
    )
    ratelimit_enabled: bool = _f(
        True,
        alias="RATELIMIT_ENABLED",
        section="KillSwitches",
        direction="open",
        description="Enable HTTP rate limiting.",
    )
    billing_service_enabled: bool = _f(
        True,
        alias="BILLING_SERVICE_ENABLED",
        section="KillSwitches",
        direction="open",
        description="Enable billing service integration.",
    )
    gtm_sequencer_providers_enabled: str = _f(
        "saleshandy",
        alias="GTM_SEQUENCER_PROVIDERS_ENABLED",
        section="KillSwitches",
        direction="scoped",
        description="Comma-separated enabled sequencer providers.",
    )

    @field_validator("env", mode="before")
    @classmethod
    def _validate_env(cls, v: Any) -> str:
        if v is None:
            return "production"
        if not isinstance(v, str):
            raise ValueError("ENV must be a string")
        return v.strip()

    @field_validator("gtm_unisolated_workspace_ids", mode="before")
    @classmethod
    def _validate_unisolated(cls, v: Any) -> str:
        text = "" if v is None else str(v)
        unisolated_workspaces(text)
        return text

    @field_validator("gtm_tenant_launcher", mode="before")
    @classmethod
    def _validate_launcher_bool(cls, v: Any) -> bool:
        return _parse_bool_flag(
            v,
            default=False,
            truthy=frozenset({"1", "true"}),
            falsy=frozenset({"0", "false", "no"}),
        )

    @field_validator(
        "claude_code_subprocess_env_scrub",
        "gtm_dnc_add_enabled",
        "hermes_schedule_enabled",
        "hermes_publish_enabled",
        "reply_send_enabled",
        "gtm_company_turn_enabled",
        "gtm_mcp_reservation_enabled",
        "gtm_agent_provision_enabled",
        mode="before",
    )
    @classmethod
    def _validate_closed_bool(cls, v: Any) -> bool:
        return _parse_bool_flag(v, default=False)

    @field_validator(
        "gtm_model_key_relay_enabled",
        "gtm_email_enroll_enabled",
        "gtm_run_charging_enabled",
        "cost_reservation_enabled",
        "queue_worker_enabled",
        "ratelimit_enabled",
        "billing_service_enabled",
        mode="before",
    )
    @classmethod
    def _validate_open_bool(cls, v: Any) -> bool:
        return _parse_bool_flag(v, default=True)


_cached_settings: Settings | None = None


def _warn_unknown_enabled_flags(environ: Mapping[str, str]) -> None:
    for key in sorted(environ):
        if (key.startswith("GTM_") or key.startswith("HERMES_")) and key.endswith(
            ("_ENABLED", "_ENABLD", "_ENABLE")
        ):
            if key not in KNOWN_ENABLED_ENVS:
                log.warning(
                    "Unrecognised kill-switch env var %s is set; check for typos against KNOWN_ENABLED_ENVS.",
                    key,
                )


def compute_security_posture(
    settings: Settings,
    *,
    service: Literal["api", "worker", "mcp"] = "api",
) -> dict[str, Any]:
    """Compute security posture and per-choice status without leaking secrets or UUIDs."""
    hardened = is_hardened(settings.env)
    choices: dict[str, str] = {
        "isolation": "stated" if settings.gtm_tenant_launcher else "unstated",
        "egress": "not_applicable" if service == "mcp" else "stated",
        "subprocess_scrub": (
            "not_applicable"
            if service == "mcp"
            else (
                "stated"
                if settings.claude_code_subprocess_env_scrub or settings.gtm_model_key_relay_enabled
                else "unstated"
            )
        ),
    }
    posture = "enforced" if hardened else "lenient"
    return {"security_posture": posture, "choices": choices}


def validate_security_posture(
    settings: Settings,
    *,
    service: Literal["api", "worker", "mcp"] = "api",
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Enforce mandatory startup invariants (reservation interlock + hardened tenant launcher)."""
    env_map = os.environ if environ is None else environ
    parse_rlimit_as(settings.gtm_rlimit_as)  # PC-R1: refuse a ceiling the CLI cannot start under
    if settings.cost_reservation_enabled and settings.gtm_company_turn_enabled:
        raise RuntimeError(
            "COST_RESERVATION_ENABLED=1 and GTM_COMPANY_TURN_ENABLED=1 cannot both be enabled "
            "(PRD-085 RT-2 / PRD-100 HC-R3.2: parking a company turn releases the worker slot "
            "before reservation settlement)."
        )
    posture_info = compute_security_posture(settings, service=service)
    if not is_hardened(settings.env):
        return posture_info
    if not settings.gtm_tenant_launcher:
        raise RuntimeError(
            f"Hardened ENV={settings.env!r} ({service}) requires GTM_TENANT_LAUNCHER=1 "
            "(provision gtm-launch on Linux hosts) — or set ENV=development for local laptop runs."
        )
    if not settings.gtm_model_key_relay_enabled:
        raise RuntimeError(
            f"Hardened ENV={settings.env!r} ({service}) requires GTM_MODEL_KEY_RELAY_ENABLED=1 "
            "so tenant subprocesses never receive raw model credentials — set to 0 only in ENV=development."
        )
    require_signup_grant_key(settings.env, service, env_map)
    return posture_info


def load_settings(
    *,
    service: Literal["api", "worker", "mcp"] = "api",
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Load, validate, and cache startup Settings once per service."""
    global _cached_settings
    env_map = os.environ if environ is None else environ
    init_kwargs: dict[str, Any] = {}
    for env_name in SETTINGS_ENVS:
        if env_name in env_map:
            init_kwargs[env_name] = env_map[env_name]
    if environ is not None:
        token = _OVERRIDE_ENVIRON.set(True)
        try:
            settings = Settings(**init_kwargs)
        finally:
            _OVERRIDE_ENVIRON.reset(token)
    else:
        settings = Settings(**init_kwargs)
    _warn_unknown_enabled_flags(env_map)
    validate_security_posture(settings, service=service, environ=env_map)
    if environ is None:
        _cached_settings = settings
    return settings


def get_settings() -> Settings:
    """Return cached Settings, or a read-only Settings snapshot when load_settings() has not run."""
    if _cached_settings is not None:
        return _cached_settings
    return Settings()


def subprocess_env_scrub_flag(environ: Mapping[str, str]) -> str:
    """Return '1' or '0' for CLAUDE_CODE_SUBPROCESS_ENV_SCRUB, delegating to _cached_settings when loaded."""
    if _cached_settings is not None and environ is os.environ:
        return "1" if _cached_settings.claude_code_subprocess_env_scrub else "0"
    return "1" if flag_truthy(environ.get("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB")) else "0"


def model_key_relay_enabled(environ: Any = None) -> bool:
    """Return True when GTM_MODEL_KEY_RELAY_ENABLED is truthy or unset (default-open)."""
    if (environ is None or environ is os.environ) and _cached_settings is not None:
        return _cached_settings.gtm_model_key_relay_enabled
    getter = getattr(environ, "get", None)
    raw = (
        getter("GTM_MODEL_KEY_RELAY_ENABLED")
        if callable(getter)
        else os.getenv("GTM_MODEL_KEY_RELAY_ENABLED")
    )
    return _parse_bool_flag(raw, default=True)


def signup_grant_hmac_key() -> str:
    """Call-time read of ``SIGNUP_GRANT_HMAC_KEY`` (PI-R3.4); empty triggers HKDF fallback."""
    return os.environ.get("SIGNUP_GRANT_HMAC_KEY", "")
