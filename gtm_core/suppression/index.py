"""LedgerIndex — every entry reachable by person key, domain and address."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from ..keyed_hash import MASTER_ENV, SINGLE_TENANT_SCOPE, KeyedHashUnavailable, key_id
from .model import (
    COMPANY_REASONS,
    HASH_UNAVAILABLE_REASON,
    Suppression,
    _clean_email,
    _index_keys,
    _norm_domain,
    _outranks,
    _row_name,
    email_key,
    hashed_keys,
    hashed_person_keys,
    row_person_key,
)

log = logging.getLogger("gtm_core.suppression")

__all__ = [
    "LedgerIndex",
]


class LedgerIndex:
    """Every ledger entry, reachable by person key and by address.

    Person-first, address-second. An address-keyed exclusion is only as durable as the
    provider's guess at the address format: a contact suppressed as
    ``firstname.lastname@<domain>`` returned from a later re-sourcing as
    ``firstname@<domain>``, hashed to a different key, and was enrolled again. The person
    key survives that; the address key stays live because a backfill cannot resolve every
    historical row to a name.
    """

    __slots__ = ("by_email", "by_person", "by_domain", "by_hash", "scope")

    def __init__(self, entries: Iterable[Suppression] = (), *, scope: str = SINGLE_TENANT_SCOPE):
        self.by_email: dict[str, Suppression] = {}
        self.by_person: dict[str, Suppression] = {}
        self.by_domain: dict[str, Suppression] = {}
        #: An erased person's kept row, under each of its keyed hashes; ``scope`` names their key.
        self.by_hash: dict[str, Suppression] = {}
        self.scope = scope
        for entry in entries:
            self.add(entry)

    def add(self, entry: Suppression) -> None:
        """Index ``entry`` under each of its keys. A key already held by a weaker reason (``eval-disqualified``)
        goes to the stronger one (``dnc-optout``), whichever row came first in the file."""
        email, person, domain, email_hash, person_hash = _index_keys(entry)
        keys = [(self.by_email, email), (self.by_person, person), (self.by_hash, email_hash)]
        keys += [(self.by_hash, person_hash), (self.by_domain, domain)]
        for table, k in keys:
            if not k:
                continue
            held = table.setdefault(k, entry)
            if held is not entry and _outranks(entry.reason, held.reason):
                self.supersede(held, entry)

    def supersede(self, old: Suppression, new: Suppression) -> None:
        """Make ``new`` the entry every key of ``old`` resolves to (a stronger duplicate in one batch)."""
        for table in (self.by_email, self.by_person, self.by_domain, self.by_hash):
            for key in [k for k, v in table.items() if v is old]:
                table[key] = new
        self.add(new)

    def match(self, row: dict[str, str]) -> Suppression | None:
        """The ledger entry covering this row, or None. Person key wins, then domain, then address."""
        if (k := row_person_key(row)) and (hit := self.by_person.get(k)):
            return hit
        d = _norm_domain(row.get("company_domain"))
        if not d and (em := _clean_email(row.get("email"))):
            if "@" in em:
                d = _norm_domain(em.split("@", 1)[1])
        if d:
            if hit := self.by_domain.get(d):
                return hit
            parts = d.split(".")
            for i in range(1, len(parts) - 1):
                parent = ".".join(parts[i:])
                if hit := self.by_domain.get(parent):
                    return hit
        return self.by_email.get(email_key(row.get("email") or "")) or self._hashed_match(row)

    def _hashed_match(self, row: dict[str, str]) -> Suppression | None:
        """An erased person's kept row covering ``row`` (PRD-081 GE-R13). Without a key while the ledger
        holds one, every row is answered as held (:data:`HASH_UNAVAILABLE_REASON`), never let through.

        PRD-106 ``PC-R7`` item 3: the person half is probed under BOTH folds, so a digest written
        before the Art. 17 fold existed still holds the person, and one written under it holds every
        spelling that folds to it (:func:`gtm_core.suppression.hashed_person_keys`)."""
        if not self.by_hash:
            return None
        email, domain = row.get("email") or "", row.get("company_domain") or ""
        try:
            name = _row_name(row)
            email_hash, _legacy_person = hashed_keys(email, name, domain, scope=self.scope)
            keys = [email_hash, *hashed_person_keys(name, domain, scope=self.scope)]
            current = key_id(self.scope)
        except KeyedHashUnavailable:
            return Suppression(email="", reason=HASH_UNAVAILABLE_REASON)
        if any(e.key_id != current for e in self.by_hash.values()):
            # Made under another key: no digest here can be compared, so nobody passes. The name of
            # the variable is logged, never its value (gtm_core.keyed_hash: the key is never rotated).
            log.error(
                "suppression: a kept row was hashed under a different %s than this process holds; "
                "every row is held until the original key is restored",
                MASTER_ENV,
            )
            return Suppression(email="", reason=HASH_UNAVAILABLE_REASON)
        return next((self.by_hash[k] for k in keys if k and k in self.by_hash), None)

    def held_by(self, entry: Suppression) -> Suppression | None:
        """The existing entry that already holds this person or company, under either key.

        A kept row's person digest is probed under both folds (PRD-106 ``PC-R7`` item 3), so an
        entry whose name folds to a held one is held — whichever fold wrote the digest. A ledger
        with no key is answered from the digests the entry itself carries, never by hashing."""
        d = _norm_domain(entry.company_domain)
        is_company = entry.reason in COMPANY_REASONS or (not entry.email and not entry.name)
        if entry.person and (hit := self.by_person.get(entry.person)):
            return hit
        hashed = [entry.email_hash, entry.person_hash]  # a kept row merged twice is one row
        if self.by_hash and (entry.name or entry.company_domain):
            try:
                hashed += list(
                    hashed_person_keys(entry.name, entry.company_domain, scope=self.scope)
                )
            except KeyedHashUnavailable:
                pass  # no key here: the entry's own digests are all a reader can compare
        for digest in hashed:
            if digest and (hit := self.by_hash.get(digest)):
                return hit
        if hit := self.by_email.get(email_key(entry.email)):
            return hit
        if is_company and d:
            return self.by_domain.get(d)
        return None

    def covers(self, entry: Suppression) -> bool:
        """Is this person or company already held, under either key?"""
        return self.held_by(entry) is not None

    def holds(self, entry: Suppression) -> bool:
        """Is this entry held, under every key a reader may look it up by?

        A person match is how a suppression survives a change of address format, but it is not proof
        that this address is written: every address-only check (a lookup by email, a pool row with no
        name, the provider reconcile) reads the address key alone. So an entry whose person is held at
        the same strength or weaker, while its own address is not, is not held: :func:`record` writes
        it, and the fold and the company delete count it as missing until it is (2026-11-05 audit F3).
        A person held by a *stronger* reason (an opt-out) does hold a weaker row at another address:
        writing it would make an address lookup answer with the weaker reason."""
        hit = self.held_by(entry)
        if hit is None:
            return False
        key = email_key(entry.email)
        if key and key not in self.by_email and not _outranks(hit.reason, entry.reason):
            return False
        return True

    def __len__(self) -> int:
        return len(self.by_email) or len(self.by_person) or len(self.by_domain) or len(self.by_hash)

    def __bool__(self) -> bool:
        return bool(self.by_email or self.by_person or self.by_domain or self.by_hash)
