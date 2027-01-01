"""gtm_core.errors — shared typed error hierarchy across gtm_core, backend, and mcp_server (PRD-095 ER-R4)."""

from __future__ import annotations

from typing import Any

from .error_codes import ErrorCode


class GtmError(Exception):
    """Base error carrying a machine code, HTTP status, details, and optional next_step."""

    default_http_status: int = 500
    default_code: ErrorCode | str = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        code: ErrorCode | str | None = None,
        message: str = "",
        *,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
        next_step: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        resolved_code = code if code is not None else self.default_code
        self.code: str = str(
            resolved_code.value if isinstance(resolved_code, ErrorCode) else resolved_code
        )
        self.http_status: int = self.default_http_status if http_status is None else http_status
        self.message: str = message
        self.details: dict[str, Any] | None = details
        self.next_step: str | None = next_step
        self.headers: dict[str, str] | None = headers
        super().__init__(message or self.code)

    @property
    def status_code(self) -> int:
        return self.http_status


class NotFound(GtmError):
    default_http_status = 404
    default_code = "not_found"


class Refused(GtmError):
    default_http_status = 403
    default_code = "forbidden"


class ApprovalRequired(GtmError):
    default_http_status = 409
    default_code = ErrorCode.HUMAN_APPROVAL_REQUIRED

    def __init__(
        self,
        code: ErrorCode | str | None = None,
        message: str = "",
        *,
        approval_url: str,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
        next_step: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        merged_details = dict(details or {})
        merged_details.setdefault("approval_url", approval_url)
        self.approval_url = approval_url
        super().__init__(
            code,
            message,
            http_status=http_status,
            details=merged_details,
            next_step=next_step,
            headers=headers,
        )


class BudgetExceeded(GtmError):
    default_http_status = 429
    default_code = ErrorCode.INSUFFICIENT_CREDIT


class UpstreamFailed(GtmError):
    default_http_status = 502
    default_code = ErrorCode.SERVICE_UNAVAILABLE


class InvalidInput(GtmError):
    default_http_status = 422
    default_code = ErrorCode.VALIDATION_ERROR


class ValidationError(InvalidInput, ValueError):
    """Typed validation error that is also a ``ValueError`` for callers expecting one."""

    def __init__(
        self,
        message: str = "",
        *,
        code: ErrorCode | str | None = None,
        http_status: int | None = None,
        next_step: str | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=http_status,
            next_step=next_step,
        )
