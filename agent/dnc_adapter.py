"""The do-not-contact ADD for a sequencer behind the shared adapter (Instantly, Smartlead, lemlist).

The vendor-neutral twin of the Saleshandy path in ``agent/dnc_dispatch.py``, with every property kept:
ADD ONLY (no removal call exists here or in any adapter's allowed routes), the draft is INTERSECTED with
the opt-outs the caller allows (a gate: open rows; an enrolment review: anyone who opted out) so the
brain can narrow the list and never widen it, the kill switch
(``GTM_DNC_ADD_ENABLED``) is checked before anything is attempted, and **a ledger row is written only after
a re-read shows the address on the vendor's list** — a vendor accepting the call is not evidence it applied
it.

Unlike the enrol path, a do-not-contact add stays possible for a vendor this deployment has switched off for
new work: delaying a suppression is the compliance risk, adding one the safe direction (PRD §5). It needs a
stored key and the vendor to be one the profile names.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, cast

from agent.enroll_provider import draft_provider, profile_email_tool
from agent.mcp.sequencer.adapter import SequencerAdapter
from agent.mcp.sequencer.adapters import get_adapter_class
from agent.permissions import dnc_context
from gtm_core.optout_sets import DNC_ADDED_EVENT
from gtm_core.sequencer_admission import sequencer_admitted
from gtm_core.sequencer_vocab import PROVIDERS, is_error, phrase

log = logging.getLogger("agent.dnc_adapter")


def resolve_provider(ledgers: Any, draft: dict, outcome_cls: Any, enabled: bool) -> tuple[str, Any]:
    """``(provider, refusal_or_None)``. Order matters: the kill switch is checked FIRST, so a deployment
    that has not opted in cannot reach any vendor by any path."""
    if not enabled:
        return "", outcome_cls(
            ok=False,
            status="disabled",
            detail="GTM_DNC_ADD_ENABLED is not set to a recognised true",
        )
    bound = profile_email_tool(ledgers)
    provider = draft_provider({"provider": draft.get("provider") or bound})
    if provider not in PROVIDERS:
        return provider, outcome_cls(
            ok=False, status="dnc_add_failed", detail=f"unrecognised sequencer {provider!r}"
        )
    if bound is not None and bound != provider:
        return provider, outcome_cls(
            ok=False,
            status="dnc_add_failed",
            detail=(
                f"this approval was for {phrase(provider, 'noun')} but the profile now uses "
                f"{phrase(bound, 'noun')}"
            ),
        )
    return provider, None


async def route_vendor(
    cfg: Any,
    ledgers: Any,
    *,
    draft: dict,
    outcome_cls: Any,
    open_candidates: Any,
    enabled: bool,
    dry_run: bool,
    approved_by: str,
    company_live: bool = True,
) -> Any | None:
    """``None`` when the draft is a Saleshandy one (the caller keeps its own path); otherwise the outcome
    of the vendor path, or the refusal that stopped it. The kill switch is checked first."""
    provider, refusal = resolve_provider(ledgers, draft, outcome_cls, enabled)
    if refusal is not None:
        return refusal
    if provider == "saleshandy":
        return None
    return await dispatch_adapter_dnc_add(
        cfg,
        ledgers,
        draft=draft,
        provider=provider,
        outcome_cls=outcome_cls,
        open_candidates=open_candidates,
        dry_run=dry_run,
        approved_by=approved_by,
        company_live=company_live,
    )


def _precheck(
    cfg: Any, ledgers: Any, draft: dict, provider: str, outcome_cls: Any, open_candidates: Any
) -> tuple[Any, list[str], tuple[str, ...]]:
    """``(refusal, addresses, refused)``: the refusals that precede any call to the vendor."""
    noun = phrase(provider, "noun")
    if get_adapter_class(provider) is None or not getattr(cfg, f"{provider}_api_key", None):
        refusal = outcome_cls(
            ok=False, status="not_configured", detail=f"no {noun} API key for this profile"
        )
        return refusal, [], ()
    if not sequencer_admitted(provider, "read", has_key=True, recent_enrollment=True):
        refusal = outcome_cls(
            ok=False, status="dnc_add_failed", detail=f"{noun} isn't available on this deployment"
        )
        return refusal, [], ()
    proposed = [str(a).strip().casefold() for a in (draft.get("addresses") or []) if str(a).strip()]
    allowed = open_candidates(ledgers)
    addresses = sorted(a for a in proposed if a in allowed)
    refused = tuple(sorted(a for a in proposed if a not in allowed))
    if not addresses:
        detail = (
            "the draft names no address"
            if not proposed
            else "no proposed address has an open optout_detected/optout_unreadable row"
        )
        return (
            outcome_cls(ok=False, status="nothing_to_do", detail=detail, refused=refused),
            [],
            refused,
        )
    return None, addresses, refused


async def dispatch_adapter_dnc_add(
    cfg: Any,
    ledgers: Any,
    *,
    draft: dict,
    provider: str,
    outcome_cls: Any,
    open_candidates: Any,
    dry_run: bool = False,
    approved_by: str = "operator",
    company_live: bool = True,
) -> Any:
    """Add exactly the approved-and-evidenced addresses to ``provider``'s list, or refuse. Never raises.
    ``company_live=False`` (D29) records to the workspace ledger only."""
    refusal, addresses, refused = _precheck(
        cfg, ledgers, draft, provider, outcome_cls, open_candidates
    )
    if refusal is not None:
        return refusal
    if dry_run:
        return outcome_cls(
            ok=True,
            status="dry_run",
            detail=f"would add {len(addresses)} address(es)",
            added=tuple(addresses),
            refused=refused,
        )
    noun = phrase(provider, "noun")
    # _precheck above already refused an unknown provider, so the class is present here.
    adapter_cls = cast("type[SequencerAdapter]", get_adapter_class(provider))
    adapter = adapter_cls(
        api_key=getattr(cfg, f"{provider}_api_key"), limiter=getattr(cfg, "sequencer_limiter", None)
    )
    failure, after = await _write_and_read_back(adapter, addresses)
    missing = [a for a in addresses if not isinstance(after, set) or a not in after]
    if failure is None and not isinstance(after, set):
        failure = f"could not re-read {noun}'s list to confirm the add — nothing recorded"
    elif failure is None and missing:
        failure = (
            f"{noun} accepted the add but a re-read does not show {len(missing)} "
            "address(es) — nothing recorded, so the next run retries"
        )
    if failure is not None:
        shown = tuple(a for a in addresses if isinstance(after, set) and a in after)
        return outcome_cls(
            ok=False, status="dnc_add_failed", detail=failure[:200], added=shown, refused=refused
        )
    ledger_error = await asyncio.to_thread(
        _record, cfg, ledgers, addresses, provider, approved_by, company_live
    )
    return outcome_cls(
        ok=True,
        # The vendor holds the address either way; a failed local write is surfaced, not swallowed.
        status="added_ledger_failed" if ledger_error else "added",
        detail=ledger_error
        or f"added {len(addresses)} address(es) to {noun}'s {phrase(provider, 'dnc_list_name')}",
        added=tuple(addresses),
        refused=refused,
    )


async def _write_and_read_back(adapter: Any, addresses: list[str]) -> tuple[str | None, Any]:
    """The only place a write reaches the vendor: inside ``dnc_context()``. Sends only what the list does
    not already hold (an unreadable pre-read means everything is sent — the safe direction), in batches
    the vendor accepts; the first batch it refuses stops the rest. Returns
    ``(failure_or_None, the_read_back)``."""
    with dnc_context():
        before = await adapter.dnc_values()
        to_add = [a for a in addresses if a not in (before if isinstance(before, set) else set())]
        for start in range(0, len(to_add), adapter.MAX_DNC_ADD):
            raw = await adapter.dnc_add(to_add[start : start + adapter.MAX_DNC_ADD])
            if is_error(raw):
                return raw, None
        return None, await adapter.dnc_values()


def _system_history(cfg: Any):
    """The workspace's ``_system`` history writer, for the D29 event when a company is not live."""
    from agent.ledgers import Ledgers

    return Ledgers(cfg, "_system").append_history


def _record(
    cfg: Any,
    ledgers: Any,
    addresses: list[str],
    provider: str,
    approved_by: str,
    company_live: bool = True,
) -> str | None:
    """Record the add locally. Returns ``None``, or a one-line description of why the ledger write failed."""
    from gtm_core import suppression

    for addr in addresses:
        ledgers.append_history(
            {
                "event": DNC_ADDED_EVENT,
                "skill": "dnc-add",
                "provider": provider,
                "email": addr,
                "dnc_list_id": f"{provider}:global",
                "confirmed_by_read_back": True,
                "approved_by": approved_by,
            }
        )
    try:
        # The company ledger, and on C1 the workspace ledger too (PRD-075 A1-R13.4).
        suppression.record_optouts(
            ledgers.profile,
            cfg.content_root,
            [
                suppression.Suppression(email=a, reason="dnc-optout", note="mirrored by dnc_add")
                for a in addresses
            ],
            company_live=company_live,
            history=None if company_live else _system_history(cfg),
        )
    except Exception as exc:  # noqa: BLE001 — the vendor write already succeeded
        log.error("dnc_adapter: local suppression write failed: %s", exc)
        error = f"{type(exc).__name__}: {str(exc)[:160]}"
        # D-G: the next sweep and the boot reconcile repair it locally, with no vendor call.
        from agent.dnc_ledger_repair import record_failure

        record_failure(cfg, ledgers, addresses, company_live=company_live, error=error)
        return error
    return None
