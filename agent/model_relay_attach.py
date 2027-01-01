"""Attach :class:`agent.model_key_relay.RelayLease` capability tokens to tenant sessions and stdio MCP servers."""

from __future__ import annotations

from typing import Any, TypedDict
from urllib.parse import urlsplit

from .model_key_relay import (
    DEFAULT_UPSTREAM_URL,
    TOKEN_PREFIX,
    RelayLease,
    get_model_key_relay,
)
from .model_relay_upstream import (
    PROVIDER_ANTHROPIC,
    PROVIDER_DEEPSEEK,
    anthropic_fallback_keys,
    is_aig_host,
)

DEFAULT_DEEPSEEK_UPSTREAM_URL = "https://api.deepseek.com"
_ALLOWED_CHAT_COMPLETIONS_PATHS = frozenset({"/chat/completions", "/v1/chat/completions"})

#: PRD-109 ``FS-R2``: the Cloudflare AI Gateway token and the Anthropic failover keys. Both are read
#: from the WORKER's environment and held by the relay; both are blanked in the tenant CLI's
#: environment below, because the ``ANTHROPIC_`` prefix exemption in ``gtm_core.secret_names`` exists
#: for the one key the CLI needs (``ANTHROPIC_API_KEY``) and would otherwise carry the platform's
#: spare keys into a tenant subprocess that has no use for them.
AIG_TOKEN_ENV = "GTM_CF_AIG_TOKEN"  # nosec B105 — an env-var *name*, not a credential
FALLBACK_KEYS_ENV = "ANTHROPIC_FALLBACK_API_KEYS"


class _GatewayKwargs(TypedDict, total=False):
    """The ``issue_lease`` keyword arguments that arm the AI Gateway headers.

    A TypedDict rather than ``dict[str, str]`` because these are splatted into ``issue_lease``: a
    plain string-keyed dict tells the checker only "every value is a str", which it then reads as a
    claim about EVERY parameter, ``allowed_paths: frozenset[str]`` included. Naming the keys keeps the
    splat honest, and ``total=False`` is what lets the not-a-gateway case return an empty mapping.
    """

    aig_token: str
    workspace_id: str
    run_id: str


def _gateway_scoped(
    aig_token: str, upstream: str, workspace_id: str, run_id: str
) -> _GatewayKwargs:
    """The ``issue_lease`` kwargs that arm the AI Gateway headers — empty unless the upstream IS it.

    Scoped at mint time as well as at send time: a lease pointed anywhere else does not carry the
    gateway token at all, so there is no copy of it sitting in a lease object that a later code path
    could read and forward somewhere it was never meant to go.
    """
    if not is_aig_host(urlsplit(upstream).hostname or ""):
        return {}
    return {"aig_token": aig_token, "workspace_id": workspace_id, "run_id": run_id}


def _resolve_relay_upstream_and_creds(
    env_overrides: dict[str, str],
    *,
    provider: str,
    default_base_url: str,
    getter: Any,
) -> tuple[str, str, str]:
    if provider != "anthropic":
        real_api_key = str(env_overrides.get("ANTHROPIC_API_KEY") or "").strip()
        real_auth_token = str(env_overrides.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
        if real_auth_token == real_api_key:
            real_auth_token = ""  # nosec B105 — deduplicate identical token/key pair
        upstream = str(
            env_overrides.get("ANTHROPIC_BASE_URL") or default_base_url or DEFAULT_UPSTREAM_URL
        ).strip()
        return real_api_key, real_auth_token, upstream

    real_api_key = str(getter("ANTHROPIC_API_KEY") or "").strip()
    real_auth_token = (
        str(getter("ANTHROPIC_AUTH_TOKEN") or "").strip()
        or str(getter("CLAUDE_CODE_OAUTH_TOKEN") or "").strip()
    )
    upstream = (
        str(getter("ANTHROPIC_BASE_URL") or "").strip() or default_base_url or DEFAULT_UPSTREAM_URL
    )
    return real_api_key, real_auth_token, upstream


def _attach_server_env_leases(
    srv_env: dict[str, object],
    *,
    default_deepseek_url: str,
    extra: list[RelayLease],
    fallback_keys: tuple[str, ...] = (),
    aig_token: str = "",
    workspace_id: str = "",
    run_id: str = "",
) -> None:
    relay = get_model_key_relay()
    srv_key = str(srv_env.get("ANTHROPIC_API_KEY") or "").strip()
    srv_auth = str(srv_env.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
    raw_key = srv_key if (srv_key and not srv_key.startswith(TOKEN_PREFIX)) else ""
    raw_auth = srv_auth if (srv_auth and not srv_auth.startswith(TOKEN_PREFIX)) else ""
    if raw_key or raw_auth:
        srv_upstream = str(srv_env.get("ANTHROPIC_BASE_URL") or "").strip() or DEFAULT_UPSTREAM_URL
        srv_lease = relay.issue_lease(
            api_key=raw_key,
            auth_token=raw_auth,
            upstream_url=srv_upstream,
            provider=PROVIDER_ANTHROPIC,
            fallback_api_keys=fallback_keys,
            **_gateway_scoped(aig_token, srv_upstream, workspace_id, run_id),
        )
        srv_env["ANTHROPIC_BASE_URL"] = srv_lease.base_url
        if raw_key:
            srv_env["ANTHROPIC_API_KEY"] = srv_lease.token
        if raw_auth:
            srv_env["ANTHROPIC_AUTH_TOKEN"] = srv_lease.token if not raw_key else ""
        extra.append(srv_lease)

    ds_key = str(srv_env.get("DEEPSEEK_API_KEY") or "").strip()
    if ds_key and not ds_key.startswith(TOKEN_PREFIX):
        ds_upstream = str(srv_env.get("DEEPSEEK_BASE_URL") or "").strip() or default_deepseek_url
        # provider=PROVIDER_DEEPSEEK is the whole of FS-T3 clause 3: it is what makes this lease get
        # one attempt, no Anthropic fallback key and no fleet cooldown — none of which are passed
        # here, so there is nothing for a later edit to accidentally start passing. No caller
        # re-derives the provider from the URL, so a DeepSeek-compatible proxy cannot talk its way
        # into the Anthropic path either.
        ds_lease = relay.issue_lease(
            auth_token=ds_key,
            upstream_url=ds_upstream,
            allowed_paths=_ALLOWED_CHAT_COMPLETIONS_PATHS,
            provider=PROVIDER_DEEPSEEK,
        )
        srv_env["DEEPSEEK_BASE_URL"] = ds_lease.base_url
        srv_env["DEEPSEEK_API_KEY"] = ds_lease.token
        extra.append(ds_lease)


def _attach_mcp_server_relays(
    mcp_servers: object,
    *,
    primary_lease: RelayLease | None,
    default_deepseek_url: str,
    fallback_keys: tuple[str, ...] = (),
    aig_token: str = "",
    workspace_id: str = "",
    run_id: str = "",
) -> RelayLease | None:
    """Replace raw Anthropic/DeepSeek model credentials in stdio MCP server env maps with relay leases."""
    if not isinstance(mcp_servers, dict):
        return primary_lease
    extra: list[RelayLease] = []
    for cfg in mcp_servers.values():
        srv_env = cfg.get("env") if isinstance(cfg, dict) else None
        if isinstance(srv_env, dict):
            _attach_server_env_leases(
                srv_env,
                default_deepseek_url=default_deepseek_url,
                extra=extra,
                fallback_keys=fallback_keys,
                aig_token=aig_token,
                workspace_id=workspace_id,
                run_id=run_id,
            )
    if not extra:
        return primary_lease
    head = primary_lease if primary_lease is not None else extra.pop(0)
    head._extra_leases.extend(extra)
    return head


def maybe_attach_tenant_relay(
    env_overrides: dict[str, str],
    *,
    provider: str,
    default_base_url: str,
    environ: object | None = None,
    mcp_servers: object = None,
    workspace_id: str = "",
    run_id: str = "",
) -> RelayLease | None:
    """Replace real model credentials in ``env_overrides`` and ``mcp_servers`` with loopback relay leases."""
    import os

    from gtm_core.deploy_env import is_hardened
    from gtm_core.settings import model_key_relay_enabled

    env_map = os.environ if environ is None else environ
    # Blank ambient Claude/Anthropic OAuth & custom headers on ALL tenant runs regardless of provider (F-08)
    env_overrides["ANTHROPIC_CUSTOM_HEADERS"] = ""
    env_overrides["CLAUDE_CODE_OAUTH_TOKEN"] = ""  # nosec B105 — explicit empty clear of inherited OAuth token
    # PRD-109 FS-R2: the platform's spare Anthropic keys and its AI Gateway token stay with the relay.
    # Both are secret-shaped, but ANTHROPIC_FALLBACK_API_KEYS carries the CLI-own prefix exemption that
    # keeps ANTHROPIC_API_KEY usable, so the shape-based scrub alone would hand it to the tenant CLI.
    env_overrides[FALLBACK_KEYS_ENV] = ""
    env_overrides[AIG_TOKEN_ENV] = ""
    getter = getattr(env_map, "get", None)
    if not callable(getter):
        env_overrides.setdefault("ANTHROPIC_API_KEY", "")
        env_overrides.setdefault("ANTHROPIC_AUTH_TOKEN", "")
        return None
    raw_env = getter("ENV")
    if not model_key_relay_enabled(env_map):
        if is_hardened(str(raw_env) if raw_env is not None else None):
            raise RuntimeError(
                "GTM_MODEL_KEY_RELAY_ENABLED=0 is local-development only; hardened tenant runs "
                "must never expose raw model credentials to subprocesses (PRD-100 HC-R1.3)."
            )
        return None
    real_api_key, real_auth_token, upstream = _resolve_relay_upstream_and_creds(
        env_overrides, provider=provider, default_base_url=default_base_url, getter=getter
    )
    # FS-R2's two platform credentials, resolved once from the worker's own environment and then
    # threaded down as plain values: the MCP-server leases below need the same two, and passing a
    # callable through three levels to read a constant is how a per-server env map ends up being
    # trusted as a source of platform config.
    fallback_keys = anthropic_fallback_keys(str(getter(FALLBACK_KEYS_ENV) or ""))
    aig_token = str(getter(AIG_TOKEN_ENV) or "").strip()
    primary_lease: RelayLease | None = None
    if real_api_key or real_auth_token:
        # `provider` is the session spec's, and it decides whether the fallback keys are armed at all.
        # A non-Anthropic spec still speaks the Messages API through this relay, but its upstream is
        # somebody else's endpoint — presenting ANTHROPIC_FALLBACK_API_KEYS there would hand Anthropic
        # credentials to a third party, so issue_lease zeroes them for any provider but "anthropic".
        primary_lease = get_model_key_relay().issue_lease(
            api_key=real_api_key,
            auth_token=real_auth_token,
            upstream_url=upstream,
            provider=provider,
            fallback_api_keys=fallback_keys,
            **_gateway_scoped(aig_token, upstream, workspace_id, run_id),
        )
        env_overrides["ANTHROPIC_BASE_URL"] = primary_lease.base_url
        env_overrides["ANTHROPIC_API_KEY"] = primary_lease.token
        env_overrides["ANTHROPIC_AUTH_TOKEN"] = ""  # nosec B105 — explicit empty clear alongside lease token
    default_ds_url = str(getter("DEEPSEEK_BASE_URL") or "").strip() or DEFAULT_DEEPSEEK_UPSTREAM_URL
    return _attach_mcp_server_relays(
        mcp_servers,
        primary_lease=primary_lease,
        default_deepseek_url=default_ds_url,
        fallback_keys=fallback_keys,
        aig_token=aig_token,
        workspace_id=workspace_id,
        run_id=run_id,
    )
