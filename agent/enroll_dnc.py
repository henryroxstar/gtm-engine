"""The sequencer's own Do Not Contact list, read live before an approved enrolment.

Nobody is enrolled who is on that list, and nobody is enrolled until it has been read: a list that
cannot be read is not an empty list. The next attempt reads it again, so nothing is stored and nothing
has to be cleared by hand. A hosted run whose enrolment stops with one of :data:`REVIEW_AGAIN_CODES`
goes back to the same review instead of failing (``backend.services.runs.pack_executor``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, NamedTuple

from agent.dnc_read import DncRead, read_provider_dnc, split_values
from agent.enroll_suppression import questions, recipient_rows
from agent.sequencer_tools import read_tools
from gtm_core.sequencer_vocab import phrase
from gtm_core.suppression.model import _clean_email, _norm_domain

if TYPE_CHECKING:
    from agent.config import Config
    from agent.dnc_dispatch import DncDispatchOutcome
    from agent.ledgers import Ledgers
    from agent.mcp.sequencer.adapter import SequencerAdapter

log = logging.getLogger(__name__)

UNREADABLE_CODE = "dnc_list_unreadable"
LISTED_CODE = "dnc_listed"
OWED_CODE = "dnc_optouts_owed"
#: The refusals a person can clear and approve again.
REVIEW_AGAIN_CODES = frozenset({UNREADABLE_CODE, LISTED_CODE, OWED_CODE})

#: Waits between tries at an unreadable list: about a minute in all, so a short outage costs no review.
RETRY_DELAYS_S = (5, 15, 40)

#: ``(refusal, code)``, both ``None`` when the enrolment may go ahead. A refusal with a code is already
#: a full sentence; one without is a fragment the caller prefixes.
Verdict = tuple[str | None, str | None]


class AdapterVerdict(NamedTuple):
    """A :data:`Verdict`, and with :data:`OWED_CODE` the addresses the vendor's list is missing."""

    refusal: str | None
    code: str | None
    owed: tuple[str, ...] = ()


def unreadable_refusal(provider: str) -> str:
    """What the person who approved is told when ``provider``'s list could not be read."""
    noun = phrase(provider, "noun")
    return (
        f"Nobody was enrolled. We couldn't read the Do Not Contact list in {noun}, so we can't confirm "
        f"these people may be contacted. Approve again when {noun} is responding."
    )


def listed_refusal(provider: str, count: int) -> str:
    """A count, never a name: this becomes a history row, which an erasure cannot redact."""
    who = "1 of these people is" if count == 1 else f"{count} of these people are"
    return (
        f"Nobody was enrolled. {who} on the Do Not Contact list in {phrase(provider, 'noun')}. "
        "Remove them from this batch, then approve again."
    )


def owed_refusal(provider: str, count: int, *, can_add: bool) -> str:
    """Our own opt-outs are missing from ``provider``'s list. A count, for the reason above."""
    noun = phrase(provider, "noun")
    who = "1 person who opted out isn't" if count == 1 else f"{count} people who opted out aren't"
    if can_add:
        return (
            f"Nobody was enrolled. {who} on the Do Not Contact list in {noun} yet. "
            f"Approve again to add them to it and then enrol this batch."
        )
    return (
        f"Nobody was enrolled. {who} on the Do Not Contact list in {noun}, and we can't add them "
        f"for you. Add them in {phrase(provider, 'dnc_ui_path')}, then approve again."
    )


async def adapter_dnc_refusal(
    adapter: SequencerAdapter, cfg: Config, ledgers: Ledgers, draft: dict
) -> AdapterVerdict:
    """The check for a sequencer behind the shared adapter. One read also answers S13: our own open
    opt-outs must be on the vendor's list first."""

    async def read() -> DncRead:
        # A set on success and a sentence on failure, so anything that is not a set is unreadable.
        values = await adapter.dnc_values()
        if not isinstance(values, (set, frozenset)):
            return DncRead("error")
        return DncRead("ok", *split_values(values))

    try:
        listed = await _read_with_retries(read, adapter.PROVIDER)
        if listed is None:
            return AdapterVerdict(unreadable_refusal(adapter.PROVIDER), UNREADABLE_CODE)
        if owed := owed_optouts(listed, type(adapter), cfg, ledgers):
            refusal = owed_refusal(adapter.PROVIDER, len(owed), can_add=False)
            return AdapterVerdict(refusal, OWED_CODE, owed)
        verdict = _listed_verdict(listed, adapter.PROVIDER, draft, enrolled="prospect_list")
        return AdapterVerdict(*verdict)
    except Exception as exc:  # noqa: BLE001 — a check that could not finish refuses, never raises
        return AdapterVerdict(*_unfinished(exc))


async def saleshandy_dnc_refusal(cfg: Config, ledgers: Ledgers, draft: dict) -> Verdict:
    """The check for Saleshandy, whose list is paged through its own read tools."""

    async def read() -> DncRead:
        tools = read_tools(cfg, getattr(ledgers, "profile", ""))
        # The profile's sequencer was matched to the draft already; another vendor's list is no answer.
        if tools.provider != "saleshandy":
            return DncRead("error")
        return await read_provider_dnc(tools)

    try:
        listed = await _read_with_retries(read, "saleshandy")
        if listed is None:
            return unreadable_refusal("saleshandy"), UNREADABLE_CODE
        return _listed_verdict(listed, "saleshandy", draft, enrolled=None)
    except Exception as exc:  # noqa: BLE001 — a check that could not finish refuses, never raises
        return _unfinished(exc)


async def _read_with_retries(
    read: Callable[[], Awaitable[DncRead]], provider: str
) -> DncRead | None:
    """The first complete read, or ``None`` once every try failed."""
    for delay in (*RETRY_DELAYS_S, None):
        try:
            answer = await read()
        except Exception:  # noqa: BLE001 — any failed read is an unreadable list, never a pass
            log.exception("could not read the Do Not Contact list on %s", provider)
            answer = DncRead("error")
        if answer.status == "ok":
            return answer
        if delay is not None:
            await asyncio.sleep(delay)
    return None


def _listed_verdict(
    listed: DncRead, provider: str, draft: dict, *, enrolled: str | None
) -> Verdict:
    """Match everyone the draft enrols by address and under each domain :func:`questions` gives."""
    rows, refusal = recipient_rows(draft, enrolled=enrolled)
    if refusal is not None:
        return refusal, None
    count = sum(1 for row in rows if _is_listed(row, listed))
    return (listed_refusal(provider, count), LISTED_CODE) if count else (None, None)


def _is_listed(row: dict, listed: DncRead) -> bool:
    if _clean_email(row.get("email")) in listed.emails:
        return True
    return any(_norm_domain(q.get("company_domain")) in listed.domains for q in questions(row))


def _unfinished(exc: Exception) -> Verdict:
    log.exception("the Do Not Contact check before an enrolment did not finish")
    return f"could not check the Do Not Contact list before enrolling: {type(exc).__name__}", None


def _optout_evidence(cfg: Config, ledgers: Ledgers) -> set[str]:
    """Everyone our own records say opted out, under any sequencer, as the vendors spell an address."""
    from gtm_core.email_tool_set import open_optout_emails

    profile, root = getattr(ledgers, "profile", ""), getattr(cfg, "content_root", None)
    if not profile or not root:
        return set()
    return {_clean_email(e) for e in open_optout_emails(root, profile, ledgers=ledgers)}


def owed_optouts(
    listed: DncRead, adapter: type[SequencerAdapter], cfg: Config, ledgers: Ledgers
) -> tuple[str, ...]:
    """S13: who opted out and is not on this vendor's list, by address or by their whole company.

    Whoever is owed can be added (:func:`add_owed`). A record the vendor would refuse is left out and
    counted in the log: nobody could ever clear it, and our own suppression check still refuses that
    person before this one runs.
    """
    evidence = _optout_evidence(cfg, ledgers)
    usable = {e for e in evidence if adapter.is_dnc_address(e)}
    if len(usable) < len(evidence):
        log.warning(
            "%d opt-out record(s) hold no address %s can take",
            len(evidence - usable),
            adapter.PROVIDER,
        )
    return tuple(
        sorted(
            e
            for e in usable - listed.emails
            if _norm_domain(e.rpartition("@")[2]) not in listed.domains
        )
    )


async def add_owed(
    cfg: Config,
    ledgers: Ledgers,
    provider: str,
    addresses: Iterable[str],
    *,
    company_live: bool = True,
) -> DncDispatchOutcome:
    """Put ``addresses``, which a person approved, on ``provider``'s list: add only, kill switch first,
    recorded only once the list shows them.

    The one difference from a ``dnc_add`` gate is who may be named: anyone our records say opted out,
    including someone already on ANOTHER vendor's list, which is who a change of email tool leaves owed.
    """
    from agent.dnc_adapter import route_vendor
    from agent.dnc_dispatch import DncDispatchOutcome, enabled

    added = await route_vendor(
        cfg,
        ledgers,
        draft={"provider": provider, "addresses": list(addresses)},
        outcome_cls=DncDispatchOutcome,
        open_candidates=lambda led: _optout_evidence(cfg, led),
        enabled=enabled(),
        dry_run=False,
        approved_by="operator",
        company_live=company_live,
    )
    if added is None:  # Saleshandy: its opt-outs go through its own gate and are never owed here
        return DncDispatchOutcome(ok=False, status="dnc_add_failed", detail="not an adapter vendor")
    return added
