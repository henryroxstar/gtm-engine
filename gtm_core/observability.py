"""Error tracking (Sentry) and structured logging — optional, secret-safe, no-op by default.

Used across ``backend/main.py:create_app()``, ``backend/worker.py:run_worker()``,
``mcp_server/server.py:_lifespan()``, ``cockpit/bot.py``, and ``agent/__main__.py``.
Absent ``sentry-sdk`` or unset ``SENTRY_DSN`` -> silent no-op. ``send_default_pii=False``,
``include_local_variables=False``, ``max_request_body_size="never"``, ``before_send``, and
``before_send_log`` scrub auth headers, cookies, request bodies/queries, and PII/secret keys.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    # sentry-sdk is an optional extra; the hooks are dict-based, the SDK's processor types
    # are TypedDicts — the cast at the init call names that seam.
    from sentry_sdk._types import EventProcessor, LogProcessor

# Headers that must never reach Sentry — auth material, gateway secrets, and edge proxy secrets.
_SCRUB_HEADERS = frozenset(
    {"authorization", "cookie", "x-gtm-proxy-secret", "x-gateway-secret", "x-api-key", "set-cookie"}
)
#: ``SALT`` covers ``GTM_WORKSPACE_MATCH_SALT``, a hosted run's derived keyed-hash key (PRD-081
#: 081-OD-6 b): deliberately not secret-shaped for the tenant scrub, still never sent to the tracker.
_SECRET_KEY_RE = re.compile(
    r"KEY|KEK|SECRET|TOKEN|DSN|PASSWORD|PASSWD|CREDENTIAL|WEBHOOK|COOKIE|AUTHORIZATION|SALT",
    re.IGNORECASE,
)
_PII_FIELD_NAMES = frozenset(
    {
        "email",
        "lead_email",
        "recipient",
        "subject",
        "snippet",
        "message_text",
        "body",
        "phone",
        "linkedin_url",
        "full_name",
        "first_name",
        "last_name",
    }
)
_BEARER_OR_KEY_RE = re.compile(
    r"(?:Bearer\s+\S+|\bsk-[A-Za-z0-9_-]{8,}|\bdp\.pt\.[A-Za-z0-9_-]{8,})", re.IGNORECASE
)
_URL_CRED_RE = re.compile(r"(://)(?:([^/\s:@]+):[^/\s]+|(:?)[^/\s]+)@")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9.-]+\.[A-Za-z]{2,}", re.IGNORECASE)
_LOG_CTX: ContextVar[dict[str, Any] | None] = ContextVar("gtm_log_ctx", default=None)
# Non-PII correlation keys copied from bind_log_context() onto Sentry error-event tags.
_EVENT_CONTEXT_TAG_KEYS = frozenset(
    {"workspace_id", "run_id", "pack", "profile", "run_type", "request_id", "node"}
)
_HEALTH_LOG_PATHS = ("/health", "/health/ready", "/health/triggers")


def _is_sensitive_key(key: str) -> bool:
    low = key.lower()
    return low in _SCRUB_HEADERS or low in _PII_FIELD_NAMES or bool(_SECRET_KEY_RE.search(key))


def _replace_url_cred(m: re.Match[str]) -> str:
    scheme_sep, user, leading_colon = m.group(1), m.group(2), m.group(3)
    if user is not None:
        return f"{scheme_sep}{user}:[scrubbed]@"
    if leading_colon:
        return f"{scheme_sep}:[scrubbed]@"
    return f"{scheme_sep}[scrubbed]@"


def _scrub_str(value: str) -> str:
    scrubbed = _URL_CRED_RE.sub(_replace_url_cred, value)
    scrubbed = _BEARER_OR_KEY_RE.sub("[scrubbed]", scrubbed)
    return _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)


def _scrub_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _scrub_mapping(value)
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_value(item) for item in value)
    return _scrub_str(value) if isinstance(value, str) else value


def _scrub_query_string(qs: Any) -> Any:
    if isinstance(qs, bytes):
        qs = qs.decode("utf-8", errors="replace")
    if isinstance(qs, Mapping):
        return _scrub_mapping(qs)
    if not isinstance(qs, str) or not qs:
        return qs
    parts: list[str] = []
    for seg in qs.split("&"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            parts.append(f"{k}=[scrubbed]" if _is_sensitive_key(k) else f"{k}={_scrub_str(v)}")
        else:
            parts.append(_scrub_str(seg))
    return "&".join(parts)


def _scrub_mapping(data: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a copy of ``data`` with secret/PII keys and string patterns recursively scrubbed."""
    if not data:
        return {}
    return {
        str(k): ("[scrubbed]" if _is_sensitive_key(str(k)) else _scrub_value(v))
        for k, v in data.items()
    }


@contextlib.contextmanager
def bind_log_context(**fields: Any) -> Iterator[dict[str, Any]]:
    """Bind correlation fields (workspace_id, run_id, pack, node, etc.) into the current async/thread context."""
    prev = _LOG_CTX.get() or {}
    updates = {k: v for k, v in fields.items() if v is not None}
    merged = _scrub_mapping({**prev, **updates})
    token = _LOG_CTX.set(merged)
    try:
        yield merged
    finally:
        _LOG_CTX.reset(token)


def current_log_context() -> dict[str, Any]:
    """Return a copy of the currently bound structured log context."""
    return dict(_LOG_CTX.get() or {})


def update_log_context(**fields: Any) -> dict[str, Any]:
    """Update the currently active log context in place (reset when the enclosing ``bind_log_context`` exits)."""
    prev = _LOG_CTX.get() or {}
    updates = {k: v for k, v in fields.items() if v is not None}
    merged = _scrub_mapping({**prev, **updates})
    _LOG_CTX.set(merged)
    return dict(merged)


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON formatter that injects ``bind_log_context`` fields and scrubs secrets."""

    def format(self, record: logging.LogRecord) -> str:
        ctx = _scrub_mapping(_LOG_CTX.get() or {})
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _scrub_str(record.getMessage()),
            **ctx,
        }
        extra_fields = getattr(record, "gtm_fields", None)
        if isinstance(extra_fields, Mapping):
            payload.update(_scrub_mapping(extra_fields))
        if record.exc_info:
            payload["exc_info"] = _scrub_str(self.formatException(record.exc_info))
        return json.dumps(payload, default=str, ensure_ascii=False)


class ContextTextFormatter(logging.Formatter):
    """Human-legible text formatter that appends bound correlation fields when present."""

    def format(self, record: logging.LogRecord) -> str:
        base = _scrub_str(super().format(record))
        merged_ctx: dict[str, Any] = dict(_LOG_CTX.get() or {})
        extra_fields = getattr(record, "gtm_fields", None)
        if isinstance(extra_fields, Mapping):
            merged_ctx.update(extra_fields)
        ctx = _scrub_mapping(merged_ctx)
        if not ctx:
            return base
        tags = " ".join(f"{k}={v}" for k, v in sorted(ctx.items()))
        return f"{base} [{tags}]"


def configure_logging(default_level: int = logging.INFO) -> None:
    """Configure root logging with JSON (GTM_LOG_FORMAT=json) or human-legible context text."""
    root = logging.getLogger()
    root.setLevel(default_level)
    fmt_mode = os.getenv("GTM_LOG_FORMAT", "text").strip().lower()
    formatter: logging.Formatter = (
        JsonLogFormatter()
        if fmt_mode == "json"
        else ContextTextFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(formatter)


def _scrub_request(req: dict[str, Any]) -> None:
    if isinstance(req.get("headers"), Mapping):
        req["headers"] = _scrub_mapping(req["headers"])
    if req.get("cookies") is not None:
        req["cookies"] = "[scrubbed]"
    if req.get("query_string") is not None:
        req["query_string"] = _scrub_query_string(req["query_string"])
    if isinstance(req.get("url"), str):
        req["url"] = _scrub_str(req["url"])
    if req.get("data") is not None:
        req["data"] = _scrub_value(req["data"])


def _scrub_logentry(logentry: dict[str, Any]) -> None:
    """A logged error arrives as ``logentry``: the format string (``message``), the rendered line
    (``formatted``) and the arguments (``params``), so ``log.error("... %s", addr)`` carries the address
    twice (PRD-081 GE-R4.2; verify finding C-F3)."""
    for key in ("message", "formatted"):
        if isinstance(logentry.get(key), str):
            logentry[key] = _scrub_str(logentry[key])
    if logentry.get("params") is not None:
        logentry["params"] = _scrub_value(logentry["params"])


def _attach_context_tags(event: dict[str, object]) -> None:
    """Copy non-PII correlation keys from ``bind_log_context()`` onto ``event['tags']``."""
    ctx = current_log_context()
    if not ctx:
        return
    safe_tags = {
        k: str(v)
        for k, v in ctx.items()
        if k in _EVENT_CONTEXT_TAG_KEYS and v is not None and str(v) != ""
    }
    if not safe_tags:
        return
    tags = event.setdefault("tags", {})
    if isinstance(tags, dict):
        for k, v in safe_tags.items():
            tags.setdefault(k, v)


def _scrub(event: dict, _hint: dict) -> dict:
    """before_send hook: scrub headers, request data, query strings, locals, breadcrumbs, extra, and the
    logged message (``logentry``, and a captured message's ``message``), and attach safe bound context
    tags (``workspace_id``, ``run_id``, ``pack``, ``profile``, ``run_type``, ``request_id``, ``node``)."""
    try:
        if isinstance(event.get("request"), dict):
            _scrub_request(event["request"])
        if isinstance(event.get("logentry"), dict):
            _scrub_logentry(event["logentry"])
        if isinstance(event.get("message"), str):
            event["message"] = _scrub_str(event["message"])
        for exc_val in (event.get("exception") or {}).get("values") or []:
            if isinstance(exc_val, dict):
                if isinstance(exc_val.get("value"), str):
                    exc_val["value"] = _scrub_str(exc_val["value"])
                for frame in (exc_val.get("stacktrace") or {}).get("frames") or []:
                    if isinstance(frame, dict):
                        frame.pop("vars", None)
        if isinstance(event.get("extra"), Mapping):
            event["extra"] = _scrub_mapping(event["extra"])
        if event.get("breadcrumbs") is not None:
            event["breadcrumbs"] = _scrub_value(event["breadcrumbs"])
        _attach_context_tags(event)
    except Exception:  # noqa: BLE001 — scrubbing must never break error reporting
        pass  # nosec B110 — intentional best-effort swallow
    return event


_before_send = _scrub
_SENTRY_LOGS_FALSY = frozenset({"0", "false", "no", "off"})


def _is_health_access_log(logger_name: str, body: str) -> bool:
    if logger_name == "uvicorn.access":
        return any(f'"GET {p}' in body or f" {p}" in body for p in _HEALTH_LOG_PATHS)
    if logger_name == "backend.request":
        return any(f"GET {p} -> 2" in body or f"GET {p} -> 3" in body for p in _HEALTH_LOG_PATHS)
    return False


def _before_send_log(log: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any] | None:
    """before_send_log hook: drop /health* probe logs, bind context correlation fields, and scrub secrets."""
    try:
        attrs = log.setdefault("attributes", {})
        logger_name = str(attrs.get("logger.name") or "")
        body = str(log.get("body") or "")
        if _is_health_access_log(logger_name, body):
            return None
        if log.get("body") is not None:
            log["body"] = _scrub_str(body)
        for k, v in current_log_context().items():
            attrs.setdefault(k, v)
        log["attributes"] = _scrub_mapping(attrs)
    except Exception:  # noqa: BLE001 — scrubbing/filtering must never break logging
        pass  # nosec B110 — intentional best-effort swallow
    return log


class CooldownThrottle:
    """Per-key cooldown gate to avoid repeating identical periodic ERRORs every poll cycle."""

    def __init__(self, interval_s: float) -> None:
        self.interval_s = interval_s
        self._last_at: dict[str, datetime] = {}

    def allow(self, key: str, *, now: datetime | None = None) -> bool:
        """Return True and record ``now`` if ``key`` has not fired within ``interval_s``."""
        stamp = now or datetime.now(UTC)
        prev = self._last_at.get(key)
        if prev is not None and (stamp - prev).total_seconds() < self.interval_s:
            return False
        self._last_at[key] = stamp
        return True

    def reset(self, key: str) -> None:
        self._last_at.pop(key, None)

    def clear(self) -> None:
        self._last_at.clear()


def capture_exception(exc: BaseException) -> bool:
    """Report ``exc`` to Sentry if active (for caught exceptions). Safe no-op otherwise."""
    try:
        import sentry_sdk
    except ImportError:
        return False
    try:
        if not sentry_sdk.get_client().is_active():
            return False
        sentry_sdk.capture_exception(exc)
        return True
    except Exception:  # noqa: BLE001 — telemetry must never break the path it observes
        return False  # nosec B110 — intentional best-effort capture


def audit_write_failed(exc: BaseException, where: str) -> None:
    """Log an audit/ledger write failure loudly (ERROR + traceback) and report it to Sentry.

    Best-effort by construction: never raises so the caller's policy decision or resolution is
    preserved while the failure stays visible in logs and Sentry (PRD-113 M-R6).
    """
    logging.getLogger("gtm_core.observability").error(
        "audit write failed at %s: %s: %s",
        where,
        type(exc).__name__,
        exc,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    capture_exception(exc)


def report_node_failure(node: str, error: str) -> None:
    """Emit a scrubbed ERROR log for unexpected pack-node failures so Sentry captures container/CLI failures."""
    logging.getLogger("backend.services.runs.pack_executor").error(
        "pack node failed: node=%s error=%s", node or "unknown", _scrub_str(error)[:300]
    )


def attach_telemetry_attributes(
    telemetry: object,
    *,
    input_tokens: int = 0,
    model_role: str | None = None,
    effort: str | None = None,
) -> dict[str, int | float | str]:
    """Build scrubbed non-PII latency telemetry attributes and attach them to the active Sentry span."""
    from gtm_core.telemetry import derive_cache_hit_ratio

    attrs: dict[str, int | float | str] = {}
    for field_name in ("duration_ms", "ttft_ms", "mcp_startup_ms", "turn_count", "tool_call_count"):
        val = getattr(telemetry, field_name, None)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            attrs[f"gtm.telemetry.{field_name}"] = val
    cache_read = getattr(telemetry, "cache_read_tokens", 0)
    cache_write = getattr(telemetry, "cache_write_tokens", 0)
    if isinstance(cache_read, int) and isinstance(cache_write, int):
        ratio = derive_cache_hit_ratio(input_tokens, cache_write, cache_read)
        if ratio is not None:
            attrs["gtm.telemetry.cache_hit_ratio"] = ratio
    if model_role:
        attrs["gtm.telemetry.model_role"] = _scrub_str(model_role)[:64]
    if effort:
        attrs["gtm.telemetry.effort"] = _scrub_str(effort)[:16]
    try:
        import sentry_sdk
    except ImportError:
        return attrs
    try:
        span = sentry_sdk.get_current_span()
        if span is not None:
            for k, v in attrs.items():
                span.set_data(k, v)
    except Exception:  # noqa: BLE001 — telemetry span tagging must never break the caller
        pass  # nosec B110 — intentional best-effort span tagging
    return attrs


def flush_sentry(timeout: float = 2.0) -> None:
    """Flush pending Sentry events if Sentry is active. Safe no-op otherwise."""
    try:
        import sentry_sdk
    except ImportError:
        return
    try:
        client = sentry_sdk.get_client()
        if client.is_active():
            sentry_sdk.flush(timeout=timeout)
    except Exception:  # noqa: BLE001
        pass  # nosec B110 — intentional best-effort flush


def init_sentry(service: str | None = None) -> bool:
    """Initialise Sentry if configured. Returns True when active, else False (no-op).

    Safe to call unconditionally at app creation. Absent SDK or unset DSN → no-op.
    When ``service`` (or ``GTM_SERVICE_NAME``) is provided, tags events with ``service=<name>``.
    """
    dsn = os.getenv("SENTRY_DSN")
    if not dsn:
        return False
    try:
        import sentry_sdk
    except ImportError:
        return False

    logs_enabled = (
        os.getenv("SENTRY_LOGS_ENABLED", "true").strip().lower() not in _SENTRY_LOGS_FALSY
    )

    sentry_sdk.init(
        dsn=dsn,
        environment=os.getenv("ENV", "production"),
        release=os.getenv("SENTRY_RELEASE") or None,
        # Error-only by default; opt into a small perf-trace sample via env.
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.0")),
        # send_default_pii=False omits user IP and cookies; include_local_variables=False
        # and max_request_body_size="never" prevent attaching frame locals and request bodies.
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        before_send=cast("EventProcessor", _scrub),
        enable_logs=logs_enabled,
        before_send_log=cast("LogProcessor", _before_send_log),
    )
    resolved_service = (service or os.getenv("GTM_SERVICE_NAME") or "").strip()
    if resolved_service:
        sentry_sdk.set_tag("service", resolved_service)
    return True
