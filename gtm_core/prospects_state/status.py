"""Status vocabulary and the deliberate status-write verb (plus the reply delegation).

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from gtm_core.prospects_lock import serialised

from .identity import _identity_keys
from .scope import LedgerFitRefused, _is_second_product
from .storage import _atomic_write, latest_path, load_latest, snapshot

__all__ = ["LEDGER_STATUSES", "RETIRED_STATUSES", "CLOSED_TO_SENDING", "set_status", "mark_replied"]


#: The ledger's whole status vocabulary. ``new``/``disqualified``/``contact-resolved``/
#: ``contact-defective`` are the values live today (confirmed via a ``Counter`` over
#: ``content/<profile>/prospects/latest.json``); ``replied``/``do-not-contact``/
#: ``closed-lost`` are added for the lifecycle PS6 wires up. :func:`set_status` refuses
#: anything outside this set rather than let a typo'd status silently sit in the file —
#: e.g. it is exactly what the ``engaged-account`` hold trigger
#: (``gtm_core.lanes.context.DEFAULT_ENGAGED_STATUSES``) reads.
LEDGER_STATUSES = frozenset(
    {
        "new",
        "contact-resolved",
        "contact-defective",
        "disqualified",
        "replied",
        "meeting",
        "engaged",
        "in-conversation",
        "customer",
        "partner",
        "do-not-contact",
        "closed-lost",
    }
)

#: Statuses a positive reply must never override. Each is a deliberate, already-decided
#: exit from the pipeline (an eval disqualification, an opt-out, a closed-lost call) — a
#: reply arriving afterward does not undo it.
RETIRED_STATUSES = frozenset({"disqualified", "do-not-contact", "closed-lost"})

#: Statuses that close an account to sending: the retired ones plus the opt-out spellings and
#: the underscore variant of closed-lost. One set for the send-list build
#: (``prospects_consolidate``) and the send gate (``enrollment_gate``), which until 2026-10-06
#: disagreed — the gate refused a batch over colleagues of an opted-out account that the build
#: kept putting back on the list.
CLOSED_TO_SENDING = RETIRED_STATUSES | frozenset({"opt-out", "optout", "closed_lost"})


@serialised(latest_path)
def set_status(
    profile: str,
    updates: dict[str, str],
    *,
    reason: str = "",
    source: str = "",
    content_root: Path | None = None,
    product: str | None = None,
) -> dict:
    """Set ``status`` on existing accounts, keyed by :func:`_identity_key`.

    **Why this is not :func:`upsert_latest`.** That path treats ``status`` as a STICKY
    field: an existing account keeps its prior status and the incoming one is discarded.
    That rule is correct and load-bearing — it is what stops a routine prospect run from
    reverting an operator's hand-made edit. But it also means a merge can never *deliver*
    a status change, so pushing an eval disqualification through it would report success
    and change nothing. A deliberate, operator-approved status write needs its own verb
    that says so, rather than a flag that quietly weakens the merge contract for everyone.

    ``updates`` maps an identity key to a new status. Accounts not named are untouched;
    a key that matches no account is returned under ``unmatched`` rather than created —
    inventing an account from a writeback would be the same data-fabrication risk in the
    other direction. Snapshots first, writes atomically, and can never change the item
    count.

    Raises ``ValueError`` for any status outside :data:`LEDGER_STATUSES` — this is the
    ledger's whole vocabulary, so a typo here would otherwise sit in the file silently
    and be invisible to every reader (the dashboard, the engaged-account hold trigger).
    ``disqualified_reason``/``disqualified_by`` are stamped only when the new status IS
    ``disqualified`` — writing them for any other status would misleadingly imply an
    account was disqualified when it was not.
    """
    if product is not None and _is_second_product(profile, product):
        # `status` is account-wide: disqualifying an account retires it for every product, so a
        # run for a second product cannot decide it on the strength of its own fit. A caller with
        # no product (a reply, an opt-out) is recording an account-wide FACT, not a product's
        # judgment, so it is not a product run and is not refused.
        raise LedgerFitRefused(
            f"a run for {product!r} may not set an account's status: status is account-wide and "
            "would retire the account for the default product too."
        )
    bad = {s for s in updates.values() if s not in LEDGER_STATUSES}
    if bad:
        raise ValueError(
            f"unknown status {sorted(bad)!r}; must be one of {sorted(LEDGER_STATUSES)}"
        )

    current = load_latest(profile, content_root)
    items = [dict(it) for it in current.get("items", [])]

    by_key: dict[str, list[int]] = {}
    for pos, item in enumerate(items):
        for key in _identity_keys(item):
            by_key.setdefault(key, []).append(pos)

    changed, unchanged, unmatched = [], [], []
    for key, status in updates.items():
        positions = by_key.get(key)
        if not positions:
            unmatched.append(key)
            continue
        # One account, one verdict — even where a pre-existing duplicate key put it
        # at several positions. Every position is still written (they are the same
        # account, so leaving one stale would re-introduce the disagreement), but
        # the caller is told about accounts, not rows.
        wrote = False
        for pos in positions:
            if items[pos].get("status") == status:
                continue
            items[pos]["status"] = status
            if status == "disqualified":
                if reason:
                    items[pos]["disqualified_reason"] = reason
                if source:
                    items[pos]["disqualified_by"] = source
            wrote = True
        (changed if wrote else unchanged).append(key)

    if changed:
        snap = snapshot(profile, content_root)
        out = dict(current)
        out["items"] = items
        # A status write is a write: leaving the prior stamp makes the file claim it
        # has not changed since the last merge.
        out["generated_at"] = datetime.now(UTC).isoformat()
        _atomic_write(latest_path(profile, content_root), out)
    else:
        snap = None

    return {
        "profile": profile,
        "changed": len(changed),
        "unchanged": len(unchanged),
        "unmatched": sorted(set(unmatched)),
        "total": len(items),
        "snapshot": str(snap) if snap else None,
    }


def mark_replied(
    profile: str,
    emails: list[str] | set[str],
    *,
    source: str,
    content_root: Path | None = None,
) -> dict:
    """Set ``status: replied`` in ``latest.json`` for the accounts that own these emails.

    Implementation and candidate-key resolution across sources (ledger, ready-to-load,
    master-list, cells.toml) live in :func:`gtm_core.reply_mark.mark_replied`.
    """
    from ..reply_mark import mark_replied as _mark_replied

    return _mark_replied(profile, emails, source=source, content_root=content_root)
