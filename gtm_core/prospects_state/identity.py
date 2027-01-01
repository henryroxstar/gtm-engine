"""Account identity keys — the single source of truth for merge + dedup addressing.

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import re

__all__ = ["ACCOUNT_ID_FIELD", "_norm", "_identity_key", "_identity_keys"]


#: The account's durable, opaque identity, stamped here and carried by every derived
#: view. Sticky by the same rule as an operator's status edit — an incoming item never
#: overwrites one, so the id an account was first given is the id it keeps.
#:
#: **Why an opaque id rather than one more derivation.** Account identity was implemented
#: six times across this pipeline with mutually non-derivable semantics: the domain-first
#: key here, a suffix-stripping normaliser, an org token, an account-folder slug, a person
#: slug, and a lowercased email. Every one is a reasonable answer to "what do we call this
#: account"; none of them can answer "is this the same account as that one" across two
#: files. Most of the state-loss incidents of the last two months are that gap — one
#: prospect's status, suppression, and research living under keys that cannot find each
#: other.
#:
#: The derivations stay: they are how an id is *assigned* to a row that has none. What
#: changes is that they stop being the join.
ACCOUNT_ID_FIELD = "account_id"


def _norm(company: str) -> str:
    n = company.lower().strip()
    n = re.sub(
        r"\b(inc|corp|corporation|ltd|llc|plc|group|holdings|company|co|limited|pte)\b",
        "",
        n,
    )
    n = re.sub(r"[^a-z0-9]+", " ", n).strip()
    return n


def _identity_key(item: dict) -> str:
    """The single source of truth for account identity across merge + dedup.

    Precise and non-lossy — unlike :func:`_norm`, it never strips corporate
    suffixes or non-ASCII characters, so genuinely-different companies can't
    collide and a non-Latin name can't collapse to an empty key.

    Precedence:
      * ``domain`` (the true unique business identifier) → ``"d:<domain>"``;
      * else ``id`` → ``"i:<id>"``;
      * else a whitespace-collapsed, lowercased company name (suffixes and
        non-ASCII preserved) → ``"c:<company>"``;
      * else ``""`` (caller must not drop an empty-key item — append it).

    Domain-first means two different companies can never merge (they can't share
    a domain). An existing domainless entry re-emitted *with* a domain still
    resolves, because the merge indexes and looks up every derivable key — see
    :func:`_identity_keys`.
    """
    keys = _identity_keys(item)
    return keys[0] if keys else ""


def _identity_keys(item: dict) -> list[str]:
    """Every key an item is reachable under, most-authoritative first.

    :func:`_identity_key` picks one key per item, which is the right answer for
    "what is this account called" and the wrong one for "have I seen it before":
    an account first stored under ``i:<id>`` and later re-emitted with a domain
    hashes to ``d:<domain>``, misses a single-key index, and is appended as a
    duplicate — stranding the operator's status on the orphan, invisibly, since
    the shrink tripwire only watches for the file getting smaller.

    Indexing an item under all of its keys, and looking an incoming item up under
    all of its keys, closes that gap in both directions (a key gained *or* lost).
    Two accounts can still never merge by accident: they would have to collide on
    a domain, an id, or an exact company name to share a bucket at all — and an
    exact-name collision is no longer enough on its own. ``AccountMatcher.find``
    refuses a name-only match whose domain differs from the candidate's, because two
    legal entities can share one name (a subsidiary and its parent, or two unrelated
    firms). Only a ``d:``/``i:``/``a:`` key — an identifier rather than a name — can
    merge rows that carry different domains.
    """
    keys: list[str] = []
    domain = str(item.get("domain") or "").strip().lower()
    if domain:
        keys.append(f"d:{domain}")
    cid = str(item.get("id") or "").strip().lower()
    if cid:
        keys.append(f"i:{cid}")
    company = " ".join(str(item.get("company") or "").split()).lower()
    if company:
        keys.append(f"c:{company}")
    # The stamped id, last in precedence because it is assigned rather than observed —
    # but present so a caller holding only an account_id (a derived CSV row, a writeback)
    # can address the account without re-deriving a key from fields it may not carry.
    account_id = str(item.get(ACCOUNT_ID_FIELD) or "").strip().lower()
    if account_id:
        keys.append(f"a:{account_id}")
    return keys
