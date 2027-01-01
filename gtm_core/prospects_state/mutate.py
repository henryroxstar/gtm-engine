"""Account mutation and the fill-only firmographics writer.

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from gtm_core.prospects_item import VocabularyRefusal, check_vocabulary
from gtm_core.prospects_lock import serialised

from .identity import ACCOUNT_ID_FIELD, _identity_keys
from .scope import LedgerFitRefused, _is_second_product
from .storage import _atomic_write, latest_path, load_latest, snapshot

__all__ = [
    "mutate_account",
    "mutate_accounts_unattended",
    "_PROTECTED_ACCOUNT_FIELDS",
    "_fill_field",
    "fill_accounts",
]


@serialised(latest_path)
def mutate_account(
    profile: str,
    account: str,
    updates: dict[str, str],
    *,
    content_root: Path | None = None,
    product: str | None = None,
) -> dict:
    """Mutate arbitrary fields on an account by its slug, id, or domain.

    This provides chat-native CRUD capability (e.g. dropping a zombie row).
    Snapshots first, writes atomically, and returns a summary. A **second** product may not use it
    at all: it only edits a row that exists, and a second product never changes one.
    """
    if _is_second_product(profile, product):
        # `mutate` only ever edits a row that exists, and a second product never changes one.
        raise LedgerFitRefused(
            f"a run for {product!r} may not edit an existing account: every field on it is the "
            "default product's decision or a company fact (fill blanks with `firmographics "
            "apply`). Keep this product's view of the account in its own files."
        )
    current = load_latest(profile, content_root)
    items = [dict(it) for it in current.get("items", [])]

    # Validate before touching anything — this is the CLI's `--set field=value` route,
    # the closed-vocabulary hole a bad HubSpot import once used to write "prospect" into
    # 41 verdict cells with no barrier at all.
    for field, value in updates.items():
        check_vocabulary(field, value, where=f"mutate {account}")

    changed = False
    found = False

    target_keys = {
        f"i:{account.lower()}",
        f"d:{account.lower()}",
        f"a:{account.lower()}",
        f"c:{account.lower()}",
    }

    for pos, item in enumerate(items):
        item_keys = set(_identity_keys(item))
        # Match by explicit ID, or any of the identity keys matching the account string
        if (
            item.get("id") == account
            or item.get(ACCOUNT_ID_FIELD) == account
            or (target_keys & item_keys)
        ):
            found = True
            for k, v in updates.items():
                if items[pos].get(k) != v:
                    items[pos][k] = v
                    changed = True

    if not found:
        return {"profile": profile, "account": account, "status": "not_found", "changed": False}

    if changed:
        snap = snapshot(profile, content_root)
        out = dict(current)
        out["items"] = items
        out["generated_at"] = datetime.now(UTC).isoformat()
        _atomic_write(latest_path(profile, content_root), out)
    else:
        snap = None

    return {
        "profile": profile,
        "account": account,
        "status": "ok",
        "changed": changed,
        "snapshot": str(snap) if snap else None,
    }


def mutate_accounts_unattended(
    profile: str,
    updates_by_account: dict[str, dict[str, str]],
    *,
    content_root: Path | None = None,
    product: str | None = None,
) -> dict:
    """Apply :func:`mutate_account` to many accounts, one call each — for a daily-cron or any
    other automated caller that must never abort a whole run over one account's bad field.

    PRD-2026-09-28 §2.5: "The refusal must be scoped to the one write attempted — the calling
    script catches it, records the refusal ..., and continues with the rest of its batch. It
    must never abort an entire unattended run over one bad row." Unlike :func:`upsert_latest`
    (where a single call already carries a batch of many items), ``mutate_account`` is
    one-account-per-call by construction, so THIS is the "calling script" the PRD describes —
    a required deliverable of Phase 2, not left to whoever eventually writes an automated
    caller. No caller uses this yet (grepped: neither ``preflight_report.py`` nor
    ``account_integrity.py`` calls ``mutate_account`` today); it exists so the first one that
    does gets R7-compliant behavior for free instead of reinventing this loop.
    """
    applied: list[dict] = []
    refused: list[dict] = []
    for account, updates in updates_by_account.items():
        try:
            result = mutate_account(
                profile,
                account,
                updates,
                content_root=content_root,
                product=product,
            )
        except VocabularyRefusal as exc:
            refused.append({"account": account, "updates": updates, "reason": str(exc)})
            continue
        applied.append(result)
    return {"profile": profile, "applied": applied, "refused": refused}


_PROTECTED_ACCOUNT_FIELDS = frozenset(
    {
        "id",
        "domain",
        "company",
        ACCOUNT_ID_FIELD,
        "status",
        "notes",
        "owner",
        "priority",
        "created_at",
        "updated_at",
        "suppression",
        "suppressed",
    }
)


def _fill_field(
    item: dict, k: str, v: object, *, overwrite: bool, where: str
) -> tuple[str, str | None]:
    """One field of one fill_accounts row: (status, value-if-update-else-None).

    status is one of "skip" (blank incoming, nothing to do), "vocab_refused" (a closed
    vocabulary field carrying a value outside its allowed set — a firmographics-enrichment
    row is external data, the same gate merge/mutate/signal_freshness apply, or this fill-only
    writer becomes a fourth hole a bad export can write "prospect" through), "conflict" (a
    populated field disagrees with a non-blank incoming value), or "update".
    """
    try:
        check_vocabulary(k, v, where=where)
    except VocabularyRefusal:
        return "vocab_refused", None

    existing_val = str(item.get(k) or "").strip()
    incoming_val = str(v or "").strip()
    if not incoming_val:
        return "skip", None
    if existing_val and not overwrite:
        if existing_val != incoming_val:
            return "conflict", incoming_val
        return "skip", None
    return "update", incoming_val


@serialised(latest_path)
def fill_accounts(
    profile: str,
    rows: list[dict],
    *,
    source: str,
    overwrite: bool = False,
    content_root: Path | None = None,
) -> dict:
    """Batch fill-only writer for firmographics.

    * one snapshot, whose path is printed as the rollback point;
    * match count evaluated inside the lock: zero or more than one match refuses that row;
    * fill-only: a populated field is never changed;
    * a differing value is a conflict.
    """
    current = load_latest(profile, content_root)
    existing_items = current.get("items", [])

    result_items = [dict(it) for it in existing_items]

    # We need to map identity keys to lists of positions to check for multiple matches
    by_key: dict[str, list[int]] = {}
    for pos, item in enumerate(result_items):
        for key in _identity_keys(item):
            by_key.setdefault(key, []).append(pos)

    refused = []
    conflicts = []
    vocab_refused = []
    changed_any = False

    for row in rows:
        row_keys = _identity_keys(row)
        if not row_keys:
            refused.append(row)
            continue

        # find matching positions
        matches = set()
        for key in row_keys:
            matches.update(by_key.get(key, []))

        if len(matches) != 1:
            refused.append(row)
            continue

        pos = matches.pop()
        item = result_items[pos]

        updates = {}
        where = f"fill_accounts {row.get('domain') or row.get('company')!r}"
        for k, v in row.items():
            if k in _PROTECTED_ACCOUNT_FIELDS:
                continue
            status, value = _fill_field(item, k, v, overwrite=overwrite, where=where)
            if status == "update":
                updates[k] = value
            elif status == "conflict":
                conflicts.append(
                    {"row": row, "field": k, "existing": item.get(k), "incoming": value}
                )
            elif status == "vocab_refused":
                vocab_refused.append({"row": row, "field": k, "value": v})

        if updates:
            for k, v in updates.items():
                item[k] = v
            changed_any = True

    if changed_any:
        snap = snapshot(profile, content_root)
        out = dict(current)
        out["items"] = result_items
        out["generated_at"] = datetime.now(UTC).isoformat()
        _atomic_write(latest_path(profile, content_root), out)
    else:
        snap = None

    return {
        "profile": profile,
        "source": source,
        "refused": refused,
        "conflicts": conflicts,
        "vocab_refused": vocab_refused,
        "snapshot": str(snap) if snap else None,
    }
