"""The row model, its reasons, normalisers and keys (the matcher's shared vocabulary)."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from ..erasure_fold import fold_for_probe, probe_spellings
from ..keyed_hash import SINGLE_TENANT_SCOPE, key_id, keyed_hash

log = logging.getLogger("gtm_core.suppression")

__all__ = [
    "COLUMNS",
    "LEGACY_COLUMNS",
    "PROVIDER_DNC_REASONS",
    "EVAL_DISQUALIFIED",
    "EVAL_WRONG_PERSON",
    "COMPANY_REASONS",
    "COMPANY_SCOPED_REASONS",
    "WORKSPACE_COLUMNS",
    "ERASED_REASON",
    "HASH_COLUMNS",
    "HASH_UNAVAILABLE_REASON",
    "OPTOUT_WORDS",
    "OPTOUT_PHRASES",
    "is_workspace_wide",
    "_report",
    "Suppression",
    "_fold_name",
    "person_key",
    "person_probe_keys",
    "hashed_person_keys",
    "_clean_email",
    "email_key",
    "hashed_keys",
    "erased_row",
    "_hash_scope",
    "_row_name",
    "row_person_key",
    "_norm_reason",
    "_outranks",
    "_index_keys",
    "has_key",
    "_norm_addr",
    "_norm_domain",
]


#: The ledger's columns. ``name``/``company_domain`` were added 2026-08-27 to carry the
#: person-level key; a ledger written before that has :data:`LEGACY_COLUMNS` and still
#: loads — the two new fields simply come back empty and the row keeps its address key.
COLUMNS = ("email", "name", "company_domain", "reason", "date", "note")


LEGACY_COLUMNS = ("email", "reason", "date", "note")


#: Reasons that must also exist on the provider-side DNC list.
PROVIDER_DNC_REASONS = frozenset({"dnc-optout"})


#: Written by ``gtm_core.eval_writeback`` when a human eval label says this account is not
#: a fit. Deliberately NOT in :data:`PROVIDER_DNC_REASONS`: a fit judgment is not a legal
#: do-not-contact. The provider's Global DNC list is global, permanent, and has no removal
#: tool — putting "we decided they were the wrong buyer this quarter" on it forfeits the
#: company forever, and would push a private commercial judgment to a third party.
EVAL_DISQUALIFIED = "eval-disqualified"


#: Same shape, person-level: the label said this individual is not the right contact. The
#: company may still be right, so this suppresses the address and never the account.
EVAL_WRONG_PERSON = "eval-wrong-person"


#: Reasons that represent an exclusion of the whole company, covering all contacts at that domain.
#:
#: NOT ``eval-disqualified``: that is the reason a hold-sheet "suppress" writes for ONE person
#: (``lanes.decisions.apply``), and from 2026-10-04 to 2026-10-06 listing it here made every such
#: entry block the whole domain — removing a senior duplicate also removed the junior colleague
#: the operator chose to keep, while the tool reported no account retired. Closing a company is
#: the account's ledger status (``prospects_state.CLOSED_TO_SENDING``) or an entry that names
#: no person (the domain-only branch in :meth:`LedgerIndex.add`).
COMPANY_REASONS = frozenset({"competitor", "customer", "partner"})


#: The closed set of reasons that stay with the company that wrote them (PRD-075 A1-R13.5). **Every other
#: reason CODE goes workspace-wide on C1**, including ``dnc-optout`` and any code no list names: a code nobody
#: anticipated is treated as an opt-out, because the cost of treating an opt-out as local is contacting a
#: person who asked us to stop. A free-text reason (it contains a space) stays with its company unless it
#: names an opt-out (owner, 2026-11-04; :func:`is_workspace_wide`). The local exclusions: the company exclusions, the eval and research fit
#: judgments, and the bookkeeping reasons ``gtm_core.outreach_model.BOOKKEEPING_REASONS`` (a test holds the
#: two sets together). Company-scoped rows are deleted with the company (D19).
COMPANY_SCOPED_REASONS = COMPANY_REASONS | frozenset(
    {
        EVAL_DISQUALIFIED,
        EVAL_WRONG_PERSON,
        "role-mismatch",
        "dropped-in-research",
        "cross-sequence-overlap",
        "contacted-no-reply",
        "contacted-bounced",
    }
)


#: The workspace ledger's columns: the match keys, the reason, the date, and the company the row came from
#: (its display name when written). No note: a note is the company's own working text.
WORKSPACE_COLUMNS = ("email", "name", "company_domain", "reason", "date", "from_company")


#: The row an erasure keeps for a person (PRD-081 GE-R3; owner decision 2026-11-15, 081-OD-6 b), one per
#: address the erasure removed: the keyed hashes of that address and of the person key
#: (:func:`hashed_keys`), the key id it was made under (:func:`gtm_core.keyed_hash.key_id`), this reason and
#: a date, and nothing readable. Workspace-wide (:func:`is_workspace_wide`). The columns are added to a
#: ledger only when it first holds such a row, so an untouched ledger keeps its header; a reader from
#: before them counts a hash-only row as a row with no usable key and refuses the whole file — fail closed.
ERASED_REASON = "gdpr-erased"


HASH_COLUMNS = ("email_hash", "person_hash", "key_id")


#: What a check answers for EVERY row when the ledger holds a hashed row it cannot compare — no key, or a
#: row made under another key (gtm_core.keyed_hash says why that is never a rotation): the erased person
#: may be any of them, so none passes (the stance of a ledger that cannot be read).
HASH_UNAVAILABLE_REASON = "suppression-hash-unavailable"


_EMAIL_LABEL, _PERSON_LABEL = "suppression-email", "suppression-person"


#: Words that make a free-text reason an opt-out (owner default: err toward not contacting), matched as
#: whole hyphen-joined tokens after :func:`is_workspace_wide` normalises the separators.
OPTOUT_WORDS = PROVIDER_DNC_REASONS | frozenset(
    {"optout", "opt-out", "unsubscribe", "unsubscribed", "do-not-contact", "dnc"}
)


#: Multi-word phrases that name an opt-out in free text (D-A, 2026-11-05), matched the same way, as whole
#: hyphen-joined words. Never a bare prefix stem: ``opt`` would also catch "not an optimal fit".
OPTOUT_PHRASES = frozenset(
    {
        "opted-out",
        "opted-out-of",
        "asked-to-be-removed",
        "remove-me",
        "do-not-email",
        "stop-emailing",
        "stop-contacting",
        "erasure-request",
        "gdpr-erasure",
        "no-further-contact",
        "no-more-emails",
        "take-me-off",
        # Natural wording (re-audit items 5/6). Apostrophes are folded out first, so "don't" is "dont".
        "opting-out",
        "opts-out",
        "unsubscribing",
        "dont-email",
        "dont-contact",
        "never-contact",
        "never-email",
        "stop-sending",
        "removal-request",
        "delete-my-data",
        "right-to-be-forgotten",
        "leave-me-alone",
        "no-longer-wish",
        "do-not-solicit",
        "spam-complaint",
    }
)


def is_workspace_wide(reason: str) -> bool:
    """True unless ``reason`` is in :data:`COMPANY_SCOPED_REASONS` or is free text. An empty reason or
    an unknown reason CODE (one token) is wide. A free-text reason (one containing whitespace) is the
    company's own judgment and stays with it (owner, 2026-11-04) **unless it names an opt-out**: lower-cased,
    apostrophes (straight and curly) removed so "don't" reads "dont", every run of separators (space, NBSP, tab, ``_``, punctuation) made one ``-``, it holds an
    :data:`OPTOUT_WORDS` entry (``unsubscribed via reply``, ``dnc optout``) or :data:`OPTOUT_PHRASES` entry
    (``asked to be removed``, ``GDPR erasure request``) and goes workspace-wide."""
    text = (reason or "").strip()
    if any(c.isspace() for c in text):
        folded = re.sub("['‘’ʼ`´]", "", text.lower())
        joined = "-" + "-".join(t for t in re.split(r"[^0-9a-z]+", folded) if t) + "-"
        return any(f"-{w}-" in joined for w in (*OPTOUT_WORDS, *OPTOUT_PHRASES))
    return text.lower() not in COMPANY_SCOPED_REASONS


def _report(event: str, **fields: object) -> dict[str, object]:
    """One structured log line for something an operator should see: a write that failed, a fold that
    removed files and added nothing, a merge that upgraded rows, a reconcile that had to add rows."""
    body = {"event": event, **fields}
    log.warning("%s", json.dumps(body, sort_keys=True, default=str))
    return body


@dataclass(frozen=True)
class Suppression:
    email: str
    reason: str
    date: str = ""
    note: str = ""
    #: The person, for the address-independent key. Optional: a row backfilled from an
    #: address alone keeps working on its email key.
    name: str = ""
    company_domain: str = ""
    #: Workspace rows only: the company that recorded it, by display name (PRD-075 A1-R13.4).
    from_company: str = ""
    #: The erased person's kept row only (:data:`ERASED_REASON`): keyed hashes, never a readable value.
    email_hash: str = ""
    person_hash: str = ""
    key_id: str = ""

    @property
    def person(self) -> str:
        return person_key(self.name, self.company_domain)


def _fold_name(name: str) -> str:
    """Case-, spacing- and diacritic-insensitive form of a person's name."""
    v = unicodedata.normalize("NFKD", name or "")
    v = "".join(ch for ch in v if not unicodedata.combining(ch))
    return " ".join(v.lower().replace(".", " ").split())


def _person_key_of(folded: str, company_domain: str) -> str:
    """``p:<folded name>@<domain>`` from an ALREADY folded name; the two folds share this shape."""
    domain = (company_domain or "").strip().lower().lstrip("@")
    return f"p:{folded}@{domain}" if folded and domain else ""


def person_key(name: str, company_domain: str) -> str:
    """``p:<folded name>@<domain>`` — the address-independent identity of a contact.

    Empty unless BOTH halves are known. A name alone is not an identity (two people
    share one), and a domain alone is a company, not a person; guessing from half the
    pair would suppress the wrong person, which is worse than missing one.
    """
    return _person_key_of(_fold_name(name), company_domain)


def person_probe_keys(name: str, company_domain: str) -> tuple[str, ...]:
    """Every person key a LOOKUP of this name must probe (PRD-106 ``PC-R7`` item 3).

    Two folds, because a tombstone holds only a digest and never the name it was made from:
    :func:`_fold_name` made every ``person_hash`` written before ``PRD-106`` and is unchanged, and
    :func:`gtm_core.erasure_fold.fold_for_probe` is the ``v2`` fold the Art. 17 name lookup uses.
    Probing only the new one would silently reopen every historical ``gdpr-erased`` and
    ``optout_tombstones`` digest; probing only the old one would miss a row written under the new.

    Over each fold's own spellings of ``ß`` too (:func:`gtm_core.erasure_fold.probe_spellings`):
    the ``v2`` fold expands ``ß`` to ``"ss"`` on the way in, so a digest made pre-``PRD-106`` from
    ``"Lukas Weiß"`` is reachable from the ASCII ``"Lukas Weiss"`` only by enumerating that one
    expansion backwards. Writing still uses :func:`person_key` alone — one digest per row, the
    shape every existing ledger holds.
    """
    keys: list[str] = []
    for spelling in probe_spellings(name or ""):
        for fold in (_fold_name, fold_for_probe):
            if (key := _person_key_of(fold(spelling), company_domain)) and key not in keys:
                keys.append(key)
    return tuple(keys)


def hashed_person_keys(name: str, company_domain: str, *, scope: str) -> tuple[str, ...]:
    """The keyed hash of every key :func:`person_probe_keys` names, in its order, empties dropped.

    The person half of :func:`hashed_keys`, widened for a lookup; raises
    :class:`gtm_core.keyed_hash.KeyedHashUnavailable` without a key, exactly as :func:`hashed_keys`
    does, so a caller that must fail closed keeps failing closed."""
    return tuple(
        digest
        for key in person_probe_keys(name, company_domain)
        if (digest := keyed_hash(_PERSON_LABEL, key, scope=scope))
    )


def _clean_email(email: object) -> str:
    """The mailbox of an address as a gate meets it: ``Jane <jane@x.test>`` is ``jane@x.test``, a trailing
    dot (``jane@x.test.``) is dropped, case is folded. A plus-address is deliberately NOT folded: ``jane+x@``
    is a different mailbox by contract."""
    e = str(email or "").strip()
    if e.endswith(">") and "<" in e:
        e = e[e.rindex("<") + 1 : -1]
    return e.strip().rstrip(".").lower()


def email_key(email: str) -> str:
    e = _clean_email(email)
    return f"e:{e}" if e else ""


def hashed_keys(email: str, name: str, company_domain: str, *, scope: str) -> tuple[str, str]:
    """``(email_hash, person_hash)``: the keyed hashes of :func:`email_key`'s mailbox and of
    :func:`person_key`, so a hashed row matches exactly what a readable one would. Empty where that
    half is unknown. Raises :class:`gtm_core.keyed_hash.KeyedHashUnavailable` without a key."""
    mailbox, person = _clean_email(email), person_key(name, company_domain)
    return (
        keyed_hash(_EMAIL_LABEL, mailbox, scope=scope) if mailbox else "",
        keyed_hash(_PERSON_LABEL, person, scope=scope) if person else "",
    )


def erased_row(email: str, name: str, company_domain: str, *, scope: str, date: str) -> Suppression:
    """The kept row for one address of an erased person: hashes, the key id, :data:`ERASED_REASON` and
    ``date``; nothing readable."""
    email_hash, person_hash = hashed_keys(email, name, company_domain, scope=scope)
    return Suppression(
        email="",
        reason=ERASED_REASON,
        date=date,
        email_hash=email_hash,
        person_hash=person_hash,
        key_id=key_id(scope),
    )


def _hash_scope(content_root: Path) -> str:
    """The keyed-hash scope of a content root: its workspace id when hosted, else the single tenant."""
    from ..paths import workspace_of

    return workspace_of(content_root) or SINGLE_TENANT_SCOPE


def _row_name(row: dict[str, str]) -> str:
    return (row.get("name") or "").strip() or " ".join(
        p for p in ((row.get("first") or "").strip(), (row.get("last") or "").strip()) if p
    )


def row_person_key(row: dict[str, str]) -> str:
    """Person key for a pool row, which spells the name as ``first``/``last``."""
    return person_key(_row_name(row), row.get("company_domain") or "")


def _norm_reason(value: object) -> str:
    """Reasons compare case-blind everywhere (the provider reconcile, ``dnc_sync`` and ``wave_gate``
    already lower-case): a hand-typed ``DNC-OptOut`` is an opt-out, never a weaker reason. Only a
    reason CODE (one token) is folded; a free-text verdict reason keeps its wording for display, and
    no code it could be mistaken for contains a space."""
    text = str(value or "").strip()
    return text if any(c.isspace() for c in text) else text.lower()


def _outranks(new_reason: str, held_reason: str) -> bool:
    """An opt-out beats a weaker, local reason, and a workspace-wide reason beats a company-scoped one
    (PRD-075 A1-R13.8). Nothing replaces an opt-out. Reasons compare case-blind."""
    new, held = _norm_reason(new_reason), _norm_reason(held_reason)
    if new in PROVIDER_DNC_REASONS:
        return held not in PROVIDER_DNC_REASONS
    return is_workspace_wide(new) and not is_workspace_wide(held)


def _index_keys(entry: Suppression) -> tuple[str, str, str, str, str]:
    """``(email key, person key, domain key, email hash, person hash)``: the keys :meth:`LedgerIndex.add`
    holds ``entry`` under, empty where it has none. A domain is a key only for a company reason or a row
    naming nobody. The one home of what a row is indexed by, so :func:`has_key` judges exactly that."""
    company = entry.reason in COMPANY_REASONS or (not entry.email and not entry.name)
    domain = _norm_domain(entry.company_domain) if company else ""
    return email_key(entry.email), entry.person, domain, entry.email_hash, entry.person_hash


def has_key(entry: Suppression) -> bool:
    """Can any gate ever match this entry? An address, a person (name with domain), a domain, or an
    erased person's keyed hash. Public since D12: the hosted reader and writer
    (``backend.services.suppression``) hold or refuse a row without one, as a gate refuses its ledger.

    Only a key the index holds the row under (:func:`_index_keys`) that is well formed counts (D12 review,
    finding 3): an address with a ``.`` after its ``@``, a person or a domain whose domain has a ``.``.
    Raw text that normalises to nothing or to junk (``.``, ``<>``, ``@``, ``/``, ``http://``, a dotless
    domain, or a junk address beside a domain the index does not key) matches nobody, so it is no key."""
    email, person, domain, email_hash, person_hash = _index_keys(entry)
    mailbox = email[2:]
    return bool(
        ("@" in mailbox and "." in mailbox.rpartition("@")[2])
        or (person and "." in _norm_domain(entry.company_domain))
        or "." in domain
        or email_hash
        or person_hash
    )


def _norm_addr(value: object) -> str:
    return str(value or "").strip().lower()


def _norm_domain(value: object) -> str:
    """Fold a domain to the form an email address's domain part would take.

    Strips the scheme/path/port, `@`/`.` prefixes, trailing dots, and `www.` host label."""
    v = _norm_addr(value)
    if "://" in v:
        v = v.split("://", 1)[1]
    v = v.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    v = v.split(":", 1)[0]
    v = v.lstrip("@").lstrip(".").rstrip(".")
    return v[4:] if v.startswith("www.") else v
