"""The merge-never-replace upsert — sticky fields, shrink tripwire, account-id stamping.

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from gtm_core.prospects_item import IDENTITY_FIELDS, VocabularyRefusal, check_vocabulary
from gtm_core.prospects_lock import serialised
from gtm_core.prospects_merge import AccountMatcher, merge_onto

from .identity import ACCOUNT_ID_FIELD, _identity_keys
from .scope import LedgerFitRefused, _is_second_product
from .storage import _atomic_write, latest_path, load_latest, snapshot

__all__ = ["STICKY_FIELDS", "_hold_back_fit", "_merge_existing_item", "upsert_latest"]


# Fields that belong to the operator / dashboard and must survive a re-merge.
STICKY_FIELDS = ("status", "priority", "notes", "owner", "last_touched")


def _hold_back_fit(
    items: list[dict], *, product: str, identity_only: bool
) -> tuple[list[dict], int]:
    """Apply the second-product write guard to incoming items.

    Refuses (naming the fields) when any incoming value outside :data:`IDENTITY_FIELDS` is
    populated, unless ``identity_only`` — which drops those values and reports how many. A blank
    value is a no-op in the merge, so it is never counted.
    """
    from gtm_core.prospects_merge import is_blank

    held: dict[str, int] = {}
    kept: list[dict] = []
    for item in items:
        clean: dict = {}
        for field, value in item.items():
            if field in IDENTITY_FIELDS:
                clean[field] = value
            elif not is_blank(value):
                held[field] = held.get(field, 0) + 1
        kept.append(clean)
    if held and not identity_only:
        raise LedgerFitRefused(
            f"a run for {product!r} may not write fit fields to the shared ledger yet "
            f"({', '.join(sorted(held))}): one row per account would overwrite the default "
            "product's tier, score, verdict and lane. Keep them in the run's own files, or pass "
            "--identity-only to write identity and contact fields and drop the rest."
        )
    return kept, sum(held.values())


def _merge_existing_item(
    prior: dict,
    item: dict,
    keep: tuple[str, ...],
    name_disagreed: list[dict],
) -> dict:
    """Merge ``item`` onto existing ``prior``, honoring name disagreement if present."""
    if "name_disagreed" in keep:
        domain = str(item.get("domain") or prior.get("domain") or "").strip().lower()
        name_disagreed.append(
            {
                "domain": domain,
                "kept": prior.get("company"),
                "incoming": item.get("company"),
            }
        )
        filtered = {k: v for k, v in item.items() if k in IDENTITY_FIELDS}
        return merge_onto(prior, filtered, sticky=STICKY_FIELDS, keep=("company", "market"))
    return merge_onto(prior, item, sticky=STICKY_FIELDS, keep=keep)


@serialised(latest_path, create=True)
def upsert_latest(
    profile: str,
    new_items: list[dict],
    source_run: str,
    *,
    generated_at: str | None = None,
    allow_shrink: bool = False,
    content_root: Path | None = None,
    new_account_defaults: Callable[[dict], dict] | None = None,
    on_merged: Callable[[list[dict]], None] | None = None,
    product: str | None = None,
    identity_only: bool = False,
) -> dict:
    """Merge ``new_items`` into latest.json by :func:`_identity_key`.

    ``product`` names the product the run is for. A **second** product may write identity and
    contact fields only (:data:`IDENTITY_FIELDS`); see :func:`_hold_back_fit`. ``None`` — the
    default product, or any caller that predates the run scope — is unguarded.

    Merge-only by construction: the result starts from *every* existing account
    and only appends/updates — it can never drop a prior account, so a full-file
    overwrite is impossible through this path. Existing accounts keep their
    STICKY_FIELDS (operator status edits, etc.); other fields refresh only where the
    incoming item is populated (:func:`merge_onto`), so ``new_account_defaults`` — the
    fill for a NEW account — never reaches one. A keyless incoming item is appended
    (never dropped). Snapshots the current file first, writes atomically. Refuses
    to shrink the item count unless ``allow_shrink=True``. Returns a summary dict.

    ``on_merged`` is how a caller learns WHICH account each item landed on: it is called
    once, before anything is written, with a list parallel to ``new_items`` — element ``i``
    is a copy of the merged ledger row ``new_items[i]`` belongs to (``account_id`` already
    stamped). An exception from it propagates and leaves the ledger untouched.
    """
    fit_held_back = 0
    second_product = _is_second_product(profile, product)
    if second_product:
        assert product is not None
        new_items, fit_held_back = _hold_back_fit(
            new_items, product=product, identity_only=identity_only
        )
        if new_account_defaults is not None:
            _defaults = new_account_defaults
            new_account_defaults = lambda item: {  # noqa: E731
                k: v for k, v in _defaults(item).items() if k in IDENTITY_FIELDS
            }
    # A second product never changes a row that already exists: every field on it is either the
    # default product's decision (tier, verdict, lane, the contact it chose) or a company fact
    # with its own blank-only writer (`fill_accounts`). It may only ADD companies nobody has yet.
    untouched = 0

    current = load_latest(profile, content_root)
    existing_items = current.get("items", [])

    # Sanitize every incoming item's closed-vocabulary fields BEFORE merging any of them —
    # blank the bad FIELD, never abort the whole BATCH: `merge --items <file>` (Step 10's
    # documented hand-assembled-items route) and signal_backfill.py's --promote path both
    # call this ONE function with many items in ONE call, so "the batch" IS this call's
    # new_items, not something an outer loop chunks up — refusing the whole call over one
    # bad row would abort an unattended run exactly as R7 (PRD §2.5) forbids. A bad field
    # is dropped (blanked, the same "no opinion" state a brand-new account already has),
    # its OTHER fields on the same item still merge, and every other item is unaffected.
    vocab_refused: list[dict] = []
    sanitized_items: list[dict] = []
    for i, item in enumerate(new_items):
        clean = dict(item)
        for field, value in item.items():
            try:
                check_vocabulary(field, value, where=f"merge item {i} ({item.get('company')!r})")
            except VocabularyRefusal as exc:
                clean[field] = ""
                vocab_refused.append(
                    {"index": i, "company": item.get("company"), "field": field, "reason": str(exc)}
                )
        sanitized_items.append(clean)
    new_items = sanitized_items

    # Start from ALL existing items — none is ever dropped, even a pre-existing duplicate
    # key (the matcher merges into the first occurrence and leaves the duplicate listed).
    result_items = [dict(it) for it in existing_items]
    matcher = AccountMatcher(result_items, _identity_keys)

    added, updated, keyless_appended, ids_stamped = 0, 0, 0, 0
    name_disagreed: list[dict] = []
    landed_at: list[int] = []  # new_items[i] landed on result_items[landed_at[i]]
    created_at: set[int] = set()  # positions of the rows THIS call created
    for item in new_items:
        # Un-keyable (e.g. a pure-non-ASCII name with no domain/id): append rather than
        # silently drop, and report it — an invisible append is how duplicates accumulate.
        keyless = not _identity_keys(item)
        pos, keep = (None, ()) if keyless else matcher.find(item)
        is_new = pos is None
        if pos is None:
            result_items.append(new_account_defaults(item) if new_account_defaults else dict(item))
            pos = len(result_items) - 1
            added += 1
            keyless_appended += keyless
        elif second_product:
            untouched += 1
        else:
            result_items[pos] = _merge_existing_item(result_items[pos], item, keep, name_disagreed)
            updated += 1
        matcher.note(pos, new=is_new)
        landed_at.append(pos)
        if is_new:
            created_at.add(pos)

    # Stamp an account_id on anything that lacks one — including pre-existing rows, so a
    # file written before this field existed gains ids on its next merge rather than
    # needing a migration. Never overwrites: the id is the account's identity, and
    # reassigning it would break every join that already quotes it.
    timestamp_str = generated_at or datetime.now(UTC).isoformat()
    # ``added_at`` is different: it dates the row for retention, so a second product, which never
    # changes a row that exists, dates only the rows it created (fresh audit, B2).
    for pos, item in enumerate(result_items):
        if not str(item.get(ACCOUNT_ID_FIELD) or "").strip():
            item[ACCOUNT_ID_FIELD] = f"a-{uuid.uuid4().hex[:10]}"
            ids_stamped += 1
        if not str(item.get("added_at") or "").strip() and (
            not second_product or pos in created_at
        ):
            item["added_at"] = timestamp_str

    if on_merged is not None:
        on_merged([dict(result_items[pos]) for pos in landed_at])  # raising here writes nothing

    if not allow_shrink and len(result_items) < len(existing_items):
        raise ValueError(
            f"refusing to shrink latest.json: {len(existing_items)} -> "
            f"{len(result_items)} items; pass allow_shrink=True to override"
        )

    snap = snapshot(profile, content_root)

    out = dict(current)
    out["kind"] = "prospects"
    out["profile"] = profile
    out["source_run"] = source_run
    out["generated_at"] = generated_at or datetime.now(UTC).isoformat()
    out["items"] = result_items

    _atomic_write(latest_path(profile, content_root), out)

    return {
        "profile": profile,
        "source_run": source_run,
        "existing": len(existing_items),
        "added": added,
        "updated": updated,
        "keyless_appended": keyless_appended,
        "ids_stamped": ids_stamped,
        "total": len(result_items),
        "vocab_refused": vocab_refused,
        "snapshot": str(snap) if snap else None,
        "name_disagreed": name_disagreed,
        **({"fit_held_back": fit_held_back} if identity_only and product else {}),
        **({"existing_untouched": untouched} if second_product else {}),
    }
