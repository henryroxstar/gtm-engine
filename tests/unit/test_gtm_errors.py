"""Unit tests for gtm_core.errors and gtm_core.error_codes (PRD-095 ER-T9)."""

from __future__ import annotations

from gtm_core.error_codes import ErrorCode
from gtm_core.errors import (
    ApprovalRequired,
    BudgetExceeded,
    GtmError,
    InvalidInput,
    NotFound,
    Refused,
    UpstreamFailed,
)


def test_gtm_error_subclasses_defaults_and_fields() -> None:
    nf = NotFound(ErrorCode.PROFILE_NOT_FOUND, "missing profile", details={"slug": "acme"})
    assert isinstance(nf, GtmError)
    assert nf.http_status == 404
    assert nf.status_code == 404
    assert nf.code == "profile_not_found"
    assert nf.details == {"slug": "acme"}

    ref = Refused(ErrorCode.AGENT_PAUSED, "agent is paused", next_step="Resume the agent")
    assert ref.http_status == 403
    assert ref.code == "agent_paused"
    assert ref.next_step == "Resume the agent"

    app = ApprovalRequired(
        ErrorCode.HUMAN_APPROVAL_REQUIRED,
        "needs approval",
        approval_url="https://app.example/approve/1",
    )
    assert app.http_status == 409
    assert app.approval_url == "https://app.example/approve/1"
    assert app.details == {"approval_url": "https://app.example/approve/1"}

    budget = BudgetExceeded(message="over cap", headers={"Retry-After": "30"})
    assert budget.http_status == 429
    assert budget.code == "insufficient_credit"
    assert budget.headers == {"Retry-After": "30"}

    upstream = UpstreamFailed(message="db down")
    assert upstream.http_status == 502
    assert upstream.code == "service_unavailable"

    invalid = InvalidInput(message="bad input")
    assert invalid.http_status == 422
    assert invalid.code == "validation_error"
