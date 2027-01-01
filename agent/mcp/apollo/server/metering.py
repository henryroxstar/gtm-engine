"""The Apollo worker's finite-unit boundary: monthly credit cap guard + cost metering.

Split out of the pre-split ``server.py`` (PRD-101 PI-R4.1); the functions are unchanged.
The tools reach ``_meter`` through this module (``metering._meter``) so a test patch on
the module intercepts every call site.
"""

from __future__ import annotations

import os

from .wiring import _MONTHLY_CREDIT_CAP_ENV, _PRICING

__all__ = ["_allowance_remaining", "_cap_guard", "_meter", "_monthly_credit_cap"]


def _monthly_credit_cap() -> int | None:
    """The configured monthly credit allowance, or ``None`` when uncapped/misconfigured."""
    raw = (os.getenv(_MONTHLY_CREDIT_CAP_ENV) or "").strip()
    if not raw:
        return None
    try:
        cap = int(raw)
    except ValueError:
        return None
    return cap if cap > 0 else None


def _allowance_remaining() -> int | None:
    """Credits remaining under this month's allowance, or ``None`` when uncapped.

    The VPS / a tenant's own account keep the legacy reading (unset ⇒ uncapped; a ledger read error
    fails OPEN, the per-call caps below bounding the blast radius). A tenant on the pooled house key
    (``APOLLO_KEY_SOURCE=house``) is the opposite: the cap is its workspace's allocated share, and no
    share / no usable cap / an unreadable ledger leaves NOTHING remaining (MM4) — see
    :meth:`gtm_core.provider_registry.Pricing.allowance_remaining`. A value ``<= 0`` is a refusal.
    """
    return _PRICING.allowance_remaining(
        cap_env=_MONTHLY_CREDIT_CAP_ENV, tool="apollo", unit_key="credits"
    )


def _cap_guard(needed: int) -> str | None:
    """Return an ``[apollo-cap] …`` refusal string if ``needed`` credits would
    exceed the remaining allowance, else ``None`` (proceed)."""
    remaining = _allowance_remaining()
    if remaining is None:
        return None
    if remaining <= 0:
        _PRICING.record_quota_denial("apollo_credits", _monthly_credit_cap())
        return (
            "[apollo-cap] monthly credit allowance exhausted. Person/company SEARCH "
            "remains free — do NOT retry enrichment/search-with-intent calls; report "
            "to the operator."
        )
    if needed > remaining:
        return (
            f"[apollo-cap] this call needs ~{needed} credits, exceeding the remaining "
            f"allowance ({remaining}); resubmit a smaller batch or wait for next month."
        )
    return None


def _meter(credits: int, op: str) -> None:
    """Append a cost record for ``credits`` to the owning profile's ledger.

    Always records the CREDIT COUNT (the finite unit); the dollars are the registry price x count, or 0
    on a tenant's own key. A failure to record never breaks a call or the MCP connection — but on the
    POOLED house key it stops every further paid call (:meth:`Pricing.record_meter_failure`): an
    unrecorded credit is neither billed nor counted against the workspace's share. The VPS and a tenant
    on their own account keep the plain swallow.
    """
    if credits <= 0:
        return
    try:
        profile = (os.getenv("GTM_PROFILE") or "").strip()
        if not profile:
            raise RuntimeError("no GTM_PROFILE: nowhere to record the call")
        from agent.config import Config
        from agent.ledgers import Ledgers

        Ledgers(Config.from_env(), profile).append_cost(
            {
                "tool": "apollo",
                "op": op,
                "units": {"credits": credits},
                "cost_usd": round(credits * _PRICING.usd_per_unit(), 6),
            }
        )
    except Exception:  # noqa: BLE001 — a failed record never breaks a call; see the docstring
        _PRICING.record_meter_failure("apollo_meter")
