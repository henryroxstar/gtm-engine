"""Which sequencer an approved enrollment draft is bound to, and whether this deployment may use it.

Split out of ``agent/email_dispatch.py`` (complexity cap) — it is the vendor-binding half of the
enrollment dispatcher: a draft's vendor, the emergency switch, the deployment's admitted list, and
the profile's ``email_tool`` must all agree before any key is touched.
"""

from __future__ import annotations

from typing import Any

from gtm_core.sequencer_admission import enroll_enabled, sequencer_admitted
from gtm_core.sequencer_vocab import PROVIDERS, phrase

#: Per-provider enrol dispatchers for sequencers that live behind the shared adapter
#: (``agent.mcp.sequencer``). Empty until a vendor ships; a provider with no entry refuses.
#: Each takes the same arguments as ``dispatch_approved_enrollment`` and returns its outcome.
ADAPTER_ENROLL_DISPATCHERS: dict[str, Any] = {}


def draft_provider(draft: dict) -> str:
    """The vendor an approved draft is bound to. A draft staged before the provider field existed
    (and so carries none) was necessarily a Saleshandy draft."""
    return str(draft.get("provider") or "saleshandy").strip().casefold()


def profile_email_tool(ledgers: Any) -> str | None:
    """The profile's ``email_tool`` if it names a known sequencer, else ``None`` (unreadable or not
    a sequencer — the caller decides how strict to be)."""
    profile = getattr(ledgers, "profile", None)
    if not profile or not isinstance(profile, str):
        return None
    from pathlib import Path

    p_root = getattr(ledgers, "profiles_root", None)
    if not isinstance(p_root, (Path, str)):
        cfg = getattr(ledgers, "_cfg", None)
        p_root = getattr(cfg, "profiles_root", None)
        if not isinstance(p_root, (Path, str)):
            cfg = getattr(ledgers, "cfg", None)
            p_root = getattr(cfg, "profiles_root", None)
    profiles_root = Path(p_root) if isinstance(p_root, (Path, str)) else None

    try:
        from gtm_core.capability_preflight import read_email_tool

        tool = read_email_tool(profile, profiles_root=profiles_root)
    except (FileNotFoundError, ValueError, OSError):
        return None
    return tool if tool in PROVIDERS else None


def _has_adapter(provider: str) -> bool:
    from agent.mcp.sequencer.adapters import get_adapter_class

    return provider in ADAPTER_ENROLL_DISPATCHERS or get_adapter_class(provider) is not None


def adapter_for(provider: str) -> Any:
    """The enrol dispatcher for a non-Saleshandy ``provider`` (``provider_refusal`` has already
    established there is one): an explicit registration, else the shared adapter path."""
    if provider in ADAPTER_ENROLL_DISPATCHERS:
        return ADAPTER_ENROLL_DISPATCHERS[provider]
    from agent.enroll_adapter import dispatch_adapter_enrollment

    return dispatch_adapter_enrollment


def provider_refusal(ledgers: Any, draft: dict, outcome_cls: Any) -> Any | None:
    """Refuse unless the emergency switch is on, the draft's vendor is known and admitted on this
    deployment, and it is the vendor the profile currently names (``email_tool``). Reading the
    profile fresh here — not trusting the approval-time stamp alone — is what stops an approval for
    one vendor being dispatched with another vendor's key after a switch. ``outcome_cls`` is
    ``EnrollDispatchOutcome`` (passed in so this module does not import its caller)."""

    def refuse(detail: str) -> Any:
        return outcome_cls(ok=False, status="enroll_failed", detail=detail)

    if not enroll_enabled():
        return refuse("nothing enrolled — enrolment is switched off on this deployment")
    provider = draft_provider(draft)
    if provider not in PROVIDERS:
        return refuse(f"nothing enrolled — unrecognised sequencer {provider!r}")
    noun = phrase(provider, "noun")
    if not sequencer_admitted(provider, "enroll"):
        return refuse(f"nothing enrolled — {noun} isn't available on this deployment yet")
    bound = profile_email_tool(ledgers)
    if bound is not None and bound != provider:
        return refuse(
            f"nothing enrolled — this approval was for {noun} but the profile now uses "
            f"{phrase(bound, 'noun')}. Run the pack again."
        )
    if provider == "saleshandy":
        return None
    if bound is None:
        return refuse(f"nothing enrolled — could not confirm the profile uses {noun}")
    if not _has_adapter(provider):
        return refuse(
            f"nothing enrolled — enrolling into {noun} is not available on this deployment yet"
        )
    return None
