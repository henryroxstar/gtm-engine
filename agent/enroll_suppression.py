"""Who an approved enrolment is for, and the suppression re-check at dispatch (PRD-081 ``GE-R9(b)``).

Split out of ``agent/email_dispatch.py`` (§R10) when the PRD-081 verification (finding C4) found the
re-check partial: it dropped the name fields, so an opt-out held by name plus domain never matched at
dispatch; it skipped a lead-id draft, which carries no rows; and the shared adapter's path never ran it.
Every enrolment path now asks this module, before a vendor is asked anything:

  - the Saleshandy path (``agent.email_dispatch._prechecks``) and the shared adapter's path
    (``agent.enroll_adapter._prechecks``, which names the list it enrols) call :func:`suppression_refusal`;
  - the hosted wrapper (``backend.email_dispatch``) names the same people with :func:`recipient_rows`
    and :func:`questions` for the opt-out tombstones and the database suppression rows it holds, and
    words its refusal with :func:`held_refusal`.

What the approved rows say cannot steer the match (invariant review of the first fix, item 2): every label
is read as every enrol path reads it, each adapter through its own ``lead_field`` (so ``first_name`` and
``firstName`` are names here as they are to Instantly, Smartlead and lemlist), a row whose address, name
or domain readings disagree (``Email`` against ``Work Email``, ``Name`` against first plus last) is
refused, and a stated
``Company Domain`` is asked about beside the domain of the address, never instead of it, so it can only
add a block. A lead id is checked through the row the operator approved for it; that the sequencer holds
the same person under that id cannot be checked here (the security self-assessment, residual PD-10).

Nothing an enrolment writes to ``history.jsonl`` names a person (verify C-F4): its ``detail`` cannot be
redacted by an erasure (``gtm_core.ledger_redaction``), so an address there would tie the person to their
opt-out or erasure for as long as the chain is kept. :func:`held_refusal` counts and shows reasons from a
fixed set of codes, and :func:`safe_detail` drops a vendor's per-lead lists and masks any address.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any

from gtm_core.outreach_model import BOOKKEEPING_REASONS
from gtm_core.suppression import (  # the matcher's own normalisers, so a fold here is the match's
    COMPANY_SCOPED_REASONS,
    ERASED_REASON,
    HASH_UNAVAILABLE_REASON,
    PROVIDER_DNC_REASONS,
    _clean_email,
    _fold_name,
    _norm_domain,
    is_workspace_wide,
)

log = logging.getLogger("agent.email_dispatch")

#: The label naming a lead's id in an approved ``add_leads_to_sequence`` draft's ``leads`` rows.
_LEAD_ID_LABELS = frozenset({"lead id", "lead_id"})
#: The projected keys that identify a person; two approved fields for one of them must agree.
_IDENTITY_KEYS = frozenset({"email", "first", "last", "name", "company_domain"})
#: Every lead field a shipped adapter fills that names the person, as the matcher's key for it. A contract
#: test (``tests/contracts/test_enrol_check_reads_every_adapter_field.py``) classifies every field each
#: adapter can fill, so a new person field cannot be enrolled unread.
VENDOR_IDENTITY_FIELDS = {
    "email": "email",
    "first_name": "first",
    "firstName": "first",
    "last_name": "last",
    "lastName": "last",
    "companyDomain": "company_domain",
}
#: Every reason a refusal may show (:func:`reason_code`). Anything else — a free-text verdict, which keeps
#: its wording through the ledger reader (``gtm_core.suppression._norm_reason``) and can name a person —
#: shows as ``dnc-optout`` when it names an opt-out, else ``other``; a row with no reason, ``suppressed``.
#: The last four are the hosted ones (``backend.services.suppression``, ``.optout_tombstones``), named here
#: as text because ``agent`` does not import ``backend``; a test holds them together.
REASON_CODES = frozenset(
    {
        *PROVIDER_DNC_REASONS,
        *COMPANY_SCOPED_REASONS,
        *BOOKKEEPING_REASONS,
        ERASED_REASON,
        HASH_UNAVAILABLE_REASON,
        "suppressed",
        "open opt-out",
        "suppression-row-unreadable",
        "platform-do-not-contact",
        "platform-do-not-contact-unreadable",
    }
)
#: An address anywhere in a text: what :func:`safe_detail` masks.
_ADDRESS = re.compile(r"[^\s@<>()\[\]{}\"',;:]+@[^\s@<>()\[\]{}\"',;:]+")
#: The per-lead lists a vendor reply carries (``per_lead``; lemlist's ``payload.results`` and
#: ``payload.not_attempted``): each entry names a person, so a detail keeps only the counts.
_PER_LEAD_KEYS = ("per_lead", "results", "not_attempted")


def _lead_rows(draft: dict) -> tuple[list[dict], int]:
    """The approved row of each of ``draft["lead_ids"]``, and how many ids have no single row.

    A lead id is the sequencer's own number, with nobody readable behind it here, so a lead-id draft
    names its people in ``leads``: rows keyed by field label like ``prospect_list``'s, each with a
    ``Lead ID``. The row is what the operator approved for that id; nothing local can prove the
    sequencer holds the same person under it (the module docstring says where that residual is stated).
    An id that no row names, or that two rows name, cannot be checked."""
    by_id: dict[str, list[dict]] = {}
    leads = draft.get("leads")
    for row in leads if isinstance(leads, list) else ():
        if isinstance(row, dict):
            labels = {str(k).strip().casefold(): v for k, v in row.items()}
            lid = next((str(labels[k]).strip() for k in _LEAD_ID_LABELS if k in labels), "")
            if lid:
                by_id.setdefault(lid, []).append(row)
    ids = draft.get("lead_ids")
    found = [by_id.get(str(lead).strip(), []) for lead in (ids if isinstance(ids, list) else ())]
    return [rows[0] for rows in found if len(rows) == 1], sum(len(rows) != 1 for rows in found)


def _people(draft: dict, enrolled: str | None) -> tuple[list, str | None]:
    """The approved people as raw label-keyed rows, or why the draft cannot say who they are.

    ``enrolled`` names the list a path actually enrols (the shared adapter enrols ``prospect_list``
    whatever ``tool`` says); without it the list follows ``tool``, as the Saleshandy path enrols."""
    if "leads" in draft and "prospect_list" in draft:
        return [], (
            "the approved draft carries both `leads` and `prospect_list`; a vendor enrols one list, "
            "so a draft naming two cannot be checked"
        )
    if enrolled is None and draft.get("tool") == "add_leads_to_sequence":
        people, unresolved = _lead_rows(draft)
        if unresolved or not people:
            ids = len(people) + unresolved
            return [], (
                f"{unresolved} of {ids} lead ids have no single approved row giving the person "
                "(Lead ID and Email), so they cannot be checked against the suppression list"
                if ids
                else "the approved draft names no lead id to check against the suppression list"
            )
        return people, None
    people = draft.get(enrolled or "prospect_list")
    if not isinstance(people, list) or not people:
        return [], "the approved draft names nobody to check against the suppression list"
    return people, None


def _fold(key: str, value: object) -> str:
    """One field's value as the matcher compares it (``gtm_core.suppression``'s own normalisers, never a
    fold of our own: ``casefold`` makes ``ß`` equal ``ss`` where the matcher's ``lower`` does not), so
    only a disagreement the match would see counts as one. A domain is compared both as a company
    exclusion (``_norm_domain``) and as the person key folds it (lower-case, no leading ``@``)."""
    if key == "email":
        return _clean_email(value)
    if key == "company_domain":
        raw = str(value or "").strip().lower().lstrip("@")
        return f"{_norm_domain(value)}|{raw}" if raw else ""
    return _fold_name(str(value or ""))


def _label_readers() -> list[Callable[[object], str | None]]:
    """How every enrol path reads a row label as an identity key: the Saleshandy path's (the lane gate's
    map, ``agent.email_dispatch._LANE_ROW_ALIASES``) and each shipped adapter's own ``lead_field``
    (``agent.mcp.sequencer.adapters``), its lead field named as the matcher's key by
    :data:`VENDOR_IDENTITY_FIELDS`. Read from the adapters themselves, so the check cannot drift from what
    is enrolled (``tests/contracts/test_enrol_check_reads_every_adapter_field.py``)."""
    from agent.email_dispatch import _LANE_ROW_ALIASES
    from agent.mcp.sequencer.adapters import get_adapter_class
    from gtm_core.sequencer_vocab import PROVIDERS

    readers: list[Callable[[object], str | None]] = [
        lambda label: _LANE_ROW_ALIASES.get(str(label).strip().casefold())
    ]
    for provider in PROVIDERS:
        if (cls := get_adapter_class(provider)) is not None:
            read = cls.lead_field  # type: ignore[attr-defined]
            readers.append(lambda label, read=read: VENDOR_IDENTITY_FIELDS.get(read(label) or ""))
    return readers


def _identity(row: object, readers: list[Callable[[object], str | None]]) -> dict | None:
    """The person a row names (``email``, ``first``, ``last``, ``name``, ``company_domain``), every label
    read as every enrol path reads it, or ``None`` when two readings name the person two ways: two
    values for one key (``Email`` vs ``Work Email``, ``first_name`` vs ``First Name``), or a ``Name``
    that is not first plus last (the matcher reads the name first; a vendor enrols first and last)."""
    seen: dict[str, dict[str, str]] = {}
    for label, value in row.items() if isinstance(row, dict) else ():
        for key in {k for read in readers if (k := read(label)) in _IDENTITY_KEYS}:
            if folded := _fold(key, value):
                seen.setdefault(key, {}).setdefault(folded, str(value).strip())
    if any(len(values) > 1 for values in seen.values()):
        return None
    parts = [next(iter(seen[k])) for k in ("first", "last") if k in seen]
    if parts and "name" in seen and _fold_name(" ".join(parts)) not in seen["name"]:
        return None
    return {key: next(iter(values.values())) for key, values in seen.items()}


def _address_domain(row: dict) -> str:
    mailbox = _clean_email(row.get("email"))
    return mailbox.rsplit("@", 1)[1] if "@" in mailbox else ""


def _person(row: dict) -> dict:
    """A projected row with its name whole and, when no domain field was approved, the domain of its
    address: the person key (name plus domain) is what survives a re-sourced address, and a draft keyed
    by Saleshandy's labels rarely carries a domain field. It can only add a match, never remove one."""
    person = {k: str(v).strip() for k, v in row.items() if str(v or "").strip()}
    person.setdefault("name", " ".join(p for p in (person.get("first"), person.get("last")) if p))
    if not person.get("company_domain") and (domain := _address_domain(person)):
        person["company_domain"] = domain
    return {k: v for k, v in person.items() if v}


def questions(row: dict) -> list[dict]:
    """What to ask the suppression readers about one person: the row as approved and, when its stated
    ``company_domain`` is not the domain of its address, the row again under the address's domain. Every
    reader puts a stated domain in place of the address's (``gtm_core.suppression.LedgerIndex.match``),
    so asking both is what keeps a stated domain from hiding a company exclusion or a person key."""
    domain = _address_domain(row)
    if not domain or _fold("company_domain", row.get("company_domain")) == _fold(
        "company_domain", domain
    ):
        return [row]
    return [row, {**row, "company_domain": domain}]


def recipient_rows(draft: dict, *, enrolled: str | None = None) -> tuple[list[dict], str | None]:
    """Every person an approved draft would enroll, as the rows the suppression readers match
    (``email``, ``first``/``last``/``name``, ``company_domain``), or why they cannot all be named.

    One home for "who is this enrolment for" (the module docstring names who asks; ``enrolled`` is
    :func:`_people`'s). Each label is read as every enrol path reads it (:func:`_label_readers`). Fail
    closed: a draft naming two lists or nobody, a lead id with no single approved row
    (:func:`_lead_rows`), a row whose readings disagree (:func:`_identity`), or a person with no address
    refuses the whole enrolment, because a person who cannot be named cannot be checked."""
    people, refusal = _people(draft, enrolled)
    if refusal is not None:
        return [], refusal
    readers = _label_readers()
    named = [_identity(p, readers) for p in people]
    if split := sum(1 for n in named if n is None):
        return [], (
            f"{split} of {len(people)} approved people have address, name or domain fields that "
            "disagree (such as Email and Work Email), so they cannot be checked"
        )
    rows = [_person(n) for n in named if n is not None]
    if missing := sum(1 for r in rows if not r.get("email")):
        return [], (
            f"{missing} of {len(rows)} approved people carry no address, so they cannot be checked "
            "against the suppression list"
        )
    return rows, None


def reason_code(reason: str) -> str:
    """``reason`` as one of :data:`REASON_CODES`, ``dnc-optout`` or ``other`` (the set's note says which)."""
    text = str(reason or "").strip()
    if not text:
        return "suppressed"
    if text.lower() in REASON_CODES:
        return text.lower()
    # Asked as free text, so a one-word reason ("unsubscribed") gets the same whole-word opt-out test a
    # sentence does: the one home of the opt-out wording is ``gtm_core.suppression.is_workspace_wide``.
    return "dnc-optout" if is_workspace_wide(f"reason {text}") else "other"


def _strength(code: str) -> int:
    """An opt-out outranks everything; a company's own exclusion (or ``other``) ranks lowest, as
    ``gtm_core.suppression._outranks`` orders them."""
    if code in PROVIDER_DNC_REASONS or code == "open opt-out":
        return 3
    return 1 if code in COMPANY_SCOPED_REASONS or code == "other" else 2


def strongest(reasons: list[str]) -> str | None:
    """The strongest of one person's hits (under each domain, and an open opt-out), as a code."""
    return max((reason_code(r) for r in reasons), key=_strength, default=None)


def held_refusal(reasons: list[str], total: int) -> str | None:
    """The refusal for ``reasons`` (one per held person) among ``total`` approved people, or ``None``.

    It counts and shows each reason as a code (:func:`reason_code`), never a person (the module docstring
    says why). The operator finds who with the suppression check, which reads the live list."""
    if not reasons:
        return None
    why = ", ".join(sorted({reason_code(r) for r in reasons}))
    return f"{len(reasons)} of {total} approved people are suppressed ({why})"


def safe_detail(text: str) -> str:
    """``text`` (a refusal, or a vendor's reply) as it may be written to history or shown: a JSON reply
    keeps its counts and loses its per-lead lists, and any address left in it is masked."""
    try:
        body = json.loads(text)
    except (TypeError, ValueError):
        body = None
    if isinstance(body, dict):
        for holder in (body, body.get("payload")):
            if isinstance(holder, dict):
                for key in _PER_LEAD_KEYS:
                    holder.pop(key, None)
        text = json.dumps(body, ensure_ascii=False)
    return _ADDRESS.sub("<address>", str(text))


def _history_damaged(cfg: Any, profile: str) -> bool:
    """Does the profile's ``history.jsonl`` hold a line that does not parse? ``iter_history`` skips such
    a line, and it could be the open opt-out. Split on newlines only, as the ledger writes them. A file
    that cannot be read raises (the caller refuses)."""
    from gtm_core.load_preconditions import history_path

    path = history_path(getattr(cfg, "content_root", None), profile)
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            try:
                if not isinstance(json.loads(line), dict):
                    return True
            except ValueError:
                return True
    return False


def suppression_refusal(
    draft: dict, ledgers: Any, cfg: Any, *, enrolled: str | None = None
) -> str | None:
    """Refuse when any approved person is suppressed or has an open opt-out row (PRD-081 ``GE-R9(b)``).

    Re-read at dispatch, so an opt-out that lands while Gate 2 waits still stops the load: the
    suppression index (the one gate loader, so the company and workspace ledgers and an erased person's
    kept row) and every opt-out in history: the open ones, and those already added to a provider's list
    (that closes the work, not the opt-out, and the list may belong to a tool this company has left).
    Every person (:func:`recipient_rows`; ``enrolled`` names
    the list a path enrols) is matched by address and by name plus domain, under each domain
    :func:`questions` gives. Fail closed: no profile, a ledger or a history that cannot be read or holds a
    damaged line, or a person who cannot be named refuses rather than passes. A hosted workspace's
    database rows and opt-out tombstones are checked before this, by ``backend.email_dispatch``.
    """
    from gtm_core.optout_sets import optout_key, optout_sets
    from gtm_core.suppression import load_suppression_index

    rows, refusal = recipient_rows(draft, enrolled=enrolled)
    if refusal is not None:
        return refusal
    profile = getattr(ledgers, "profile", None)
    if not profile:
        return (
            "cannot check the suppression list: no profile on the ledger handed to the dispatcher"
        )
    if not callable(getattr(ledgers, "iter_history", None)):
        return (
            "cannot check open opt-outs: the history ledger handed to the dispatcher cannot be read"
        )
    try:
        damaged = _history_damaged(cfg, profile)
        detected, unreadable, mirrored, _ = optout_sets(ledgers.iter_history())
        index = load_suppression_index(profile, getattr(cfg, "content_root", None))
    except Exception as exc:  # noqa: BLE001 — an unreadable record refuses rather than passes
        log.exception("enrollment re-check: the suppression list or history could not be read")
        return f"the suppression list or the open opt-outs could not be read ({type(exc).__name__})"
    if damaged:
        return "cannot check open opt-outs: a line of the history ledger cannot be read"
    reasons: list[str] = []
    for row in rows:
        hits = [h.reason for q in questions(row) if (h := index.match(q)) is not None]
        key = optout_key(row.get("email"))
        if key in mirrored:
            hits.append("dnc-optout")
        elif key in detected or key in unreadable:
            hits.append("open opt-out")
        if (shown := strongest(hits)) is not None:
            reasons.append(shown)
    return held_refusal(reasons, len(rows))
