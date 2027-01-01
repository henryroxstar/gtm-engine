"""Relay HTTP client for runtime state: a hosted caller with no database credentials (PRD-107 SS-R2).

One of the three :class:`gtm_core.runtime_state.RuntimeStatePort` adapters, in its own module
because ``runtime_state.py`` sits at the 500-line ceiling. Pure stdlib (``urllib``): ``gtm_core``
may not import ``agent`` or ``backend`` (PRD-107 EA-15), and a stdio MCP worker child holds no
``DATABASE_URL`` — it posts to the loopback :mod:`agent.runtime_state_relay` and proves who it is
with a ``0400`` per-run lease.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path

from gtm_core.runtime_state import (
    LEASE_HEADER,
    STATE_RELAY_URL_ENV,
    AuditRow,
    ClaimOutcome,
    RuntimeStateUnavailable,
    _profile_of,
    audit_row_from_mapping,
    read_lease_token,
)

_MAX_RELAY_BODY_BYTES = 4 * 1024 * 1024
_RELAY_TIMEOUT_S = 30.0


class RelayHttpRuntimeStateAdapter:
    """A hosted caller with no database credentials: stdlib HTTP to the loopback relay.

    The lease travels in ``X-GTM-Run-Lease``. The relay derives the workspace from the *validated
    lease* — the ``workspace_id`` sent here is only a cross-check the relay refuses to disagree
    with, which is PRD-107 SS-T2's cross-tenant lease-spoof negative.
    """

    def __init__(
        self,
        base_url: str,
        lease_file: str | Path,
        profile: str,
        *,
        workspace_id: str = "",
        run_id: str | None = None,
    ) -> None:
        self._base = (base_url or "").rstrip("/")
        self._lease_file = Path(lease_file)
        self._profile = _profile_of(profile)
        self._workspace_id = workspace_id
        self._run_id = run_id
        if not self._base:
            raise RuntimeStateUnavailable(message=f"{STATE_RELAY_URL_ENV} is empty")

    def _call(self, path: str, body: Mapping | None = None) -> dict:
        payload = {
            "profile_name": self._profile,
            "workspace_id": self._workspace_id,
            "run_id": self._run_id,
            **dict(body or {}),
        }
        data = json.dumps(payload, default=str).encode("utf-8")
        if len(data) > _MAX_RELAY_BODY_BYTES:
            raise RuntimeStateUnavailable(message="relay request body exceeds 4 MiB")
        request = urllib.request.Request(  # nosec B310 — the URL is the loopback relay's, validated below
            f"{self._base}{path}",
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                LEASE_HEADER: read_lease_token(self._lease_file),
            },
        )
        if not _is_loopback_url(self._base):
            raise RuntimeStateUnavailable(
                message=f"{STATE_RELAY_URL_ENV} must be a loopback http:// URL, got {self._base!r}"
            )
        try:
            with urllib.request.urlopen(  # nosec B310  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected -- loopback-only, scheme and host checked above
                request, timeout=_RELAY_TIMEOUT_S
            ) as response:
                raw = response.read(_MAX_RELAY_BODY_BYTES + 1)
        except urllib.error.HTTPError as exc:
            detail = exc.read(2048).decode("utf-8", "replace")
            raise RuntimeStateUnavailable(
                message=f"runtime-state relay answered {exc.code} on {path}: {detail[:400]}"
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise RuntimeStateUnavailable(
                message=f"runtime-state relay unreachable at {self._base}: {exc}"
            ) from exc
        if len(raw) > _MAX_RELAY_BODY_BYTES:
            raise RuntimeStateUnavailable(message="relay response exceeds 4 MiB")
        try:
            parsed = json.loads(raw or b"{}")
        except ValueError as exc:
            raise RuntimeStateUnavailable(message="relay returned a non-JSON body") from exc
        return parsed if isinstance(parsed, dict) else {"value": parsed}

    def record_cost(self, record: Mapping) -> str:
        answer = self._call("/v1/state/cost", {"cost": dict(record)})
        return str(answer.get("record_id", ""))

    def unit_total(self, tool: str, unit_key: str, year_month: str | None = None) -> float:
        answer = self._call(
            "/v1/state/unit-total",
            {"tool": tool, "unit_kind": unit_key, "year_month": year_month},
        )
        return float(answer.get("total", 0.0))

    def run_spend_usd(self, run_id: str) -> Decimal:
        return Decimal(str(self._call("/v1/state/run-spend", {"run_id": run_id}).get("usd", "0")))

    def append_audit(
        self, event_type: str, payload: Mapping, *, run_id: str | None = None
    ) -> AuditRow:
        answer = self._call(
            "/v1/state/audit",
            {
                "event_type": event_type,
                "payload": dict(payload),
                "run_id": run_id if run_id is not None else self._run_id,
            },
        )
        return audit_row_from_mapping(answer)

    def audit_rows(self, *, limit: int | None = None) -> list[AuditRow]:
        answer = self._call("/v1/state/audit-query", {"limit": limit})
        return [
            audit_row_from_mapping(row) for row in answer.get("rows", []) if isinstance(row, dict)
        ]

    def published_content_hashes(self) -> set[str]:
        answer = self._call("/v1/state/audit-query", {"committed_hashes": True})
        return {str(h) for h in answer.get("hashes", [])}

    def append_denial(self, record: Mapping) -> None:
        self._call("/v1/state/denial", {"denial": dict(record)})

    def claim_dispatch(
        self,
        scope: str,
        recipients: Sequence[str],
        *,
        tool: str,
        label: str | None = None,
        provider: str = "saleshandy",
    ) -> ClaimOutcome:
        answer = self._call(
            "/v1/state/dispatch-claim",
            {
                "scope": scope,
                "recipients": list(recipients),
                "tool": tool,
                "label": label,
                "provider": provider,
            },
        )
        return ClaimOutcome(
            bool(answer.get("ok")),
            answer.get("batch_id"),
            answer.get("reason"),
            tuple(str(x) for x in answer.get("overlap", ())),
            str(answer.get("message", "")),
        )

    def record_dispatch_outcome(
        self, batch_id: str, state: str, *, detail: str | None = None
    ) -> None:
        self._call(
            "/v1/state/dispatch-outcome",
            {"batch_id": batch_id, "state": state, "detail": detail},
        )

    def dispatch_rows(self, scope: str | None = None) -> list[dict]:
        answer = self._call("/v1/state/dispatch-rows", {"scope": scope})
        return [row for row in answer.get("rows", []) if isinstance(row, dict)]

    def denials_summary(self, days: int = 7, recent: int = 10) -> dict:
        return self._call("/v1/state/denials-summary", {"days": days, "recent": recent})

    def month_cost_total(self, year_month: str | None = None) -> float:
        answer = self._call("/v1/state/month-cost", {"year_month": year_month})
        return float(answer.get("total", 0.0))


def _is_loopback_url(base_url: str) -> bool:
    """True only for ``http://127.0.0.1[:port]`` or ``http://localhost[:port]``.

    The relay binds loopback and nothing else; a client that would post a lease anywhere else is
    already misconfigured, and refusing here keeps the capability off the wire.
    """
    from urllib.parse import urlsplit

    parts = urlsplit(base_url)
    return parts.scheme == "http" and (parts.hostname or "") in {"127.0.0.1", "localhost", "::1"}
