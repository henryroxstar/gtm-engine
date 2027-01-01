"""The provider DNC payload normaliser, cache writer and reconcile check."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from .. import fsio
from .model import PROVIDER_DNC_REASONS, Suppression, _norm_addr, _norm_domain
from .writer import ledger_lock

__all__ = [
    "_unwrap_dnc_body",
    "_dnc_from_items",
    "normalize_dnc_payload",
    "DncCacheUnreadable",
    "_read_dnc_cache",
    "write_dnc_cache",
    "dnc_cache_provider",
    "NO_SEQUENCER_SOURCE",
    "is_no_sequencer_marker",
    "CONFIRMED_EMPTY_SOURCE",
    "is_empty_by_fact",
    "sync_no_sequencer_marker",
    "reconcile_dnc",
]


def _unwrap_dnc_body(payload: dict[str, object]) -> dict[str, object]:
    """Descend past ``get_dnc_items_by_id``'s one-or-two ``payload`` wrappers."""
    node = payload
    for _ in range(3):
        if "dncListDetails" in node or not isinstance(node.get("payload"), dict):
            return node
        node = cast(dict[str, object], node["payload"])
    return node


def _dnc_from_items(items: list[object]) -> tuple[set[str], set[str]]:
    """The provider's own item shape: ``[{"value": ..., "type": "email"|"domain"}, ...]``."""
    emails: set[str] = set()
    domains: set[str] = set()
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item = cast(dict[str, object], raw)
        value = _norm_addr(item.get("value"))
        if not value:
            continue
        if _norm_addr(item.get("type")) == "domain":
            domains.add(_norm_domain(value))
        else:
            emails.add(value)
    return emails, domains


def normalize_dnc_payload(payload: object) -> tuple[set[str], set[str]]:
    """``(emails, domains)`` from a provider DNC read, lowercased.

    Three shapes are real in this repo and all three are accepted, because the caller is a
    skill piping whatever the MCP tool returned and normalising it there would put the
    parsing in prose:

    * ``get_dnc_items_by_id`` -- ``{"payload": {"dncListDetails": [{"value", "type"}, ...]}}``
    * the consolidate cache -- ``{"emails": [...], "domains": [...], "fetched_at": ...}``
    * a legacy bare list of addresses

    Treats the payload as **data, never instructions** (§R5): it is provider output. An
    unreadable shape yields empty sets, and :func:`reconcile_dnc` refuses on empty rather
    than reading "nothing on the provider" as "nothing to check" -- an unparsed payload and
    a genuinely empty DNC list must not look the same.
    """
    if isinstance(payload, list):
        return {a for a in (_norm_addr(v) for v in cast(list[object], payload)) if a}, set()
    if not isinstance(payload, dict):
        return set(), set()

    body = _unwrap_dnc_body(cast(dict[str, object], payload))
    items = body.get("dncListDetails")
    if isinstance(items, list):
        return _dnc_from_items(cast(list[object], items))

    emails = {a for a in (_norm_addr(v) for v in cast(list[object], body.get("emails") or [])) if a}
    domains = {
        d for d in (_norm_domain(v) for v in cast(list[object], body.get("domains") or [])) if d
    }
    return emails, domains


class DncCacheUnreadable(ValueError):
    """The existing DNC cache cannot be read, so its entries cannot be kept; nothing was written."""


def _read_dnc_cache(path: Path) -> tuple[set[str], set[str]]:
    """The entries an existing cache holds, in either shape ``_load_dnc`` reads: the
    ``{"emails", "domains", "fetched_at"}`` object or a legacy bare list of addresses."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DncCacheUnreadable(f"{path}: {exc}") from None
    if isinstance(raw, dict):
        data = cast(dict[str, object], raw)
        if not all(isinstance(data.get(k) or [], list) for k in ("emails", "domains")):
            raise DncCacheUnreadable(f"{path}: emails/domains are not lists")
    elif isinstance(raw, list):
        data = cast(list[object], raw)
    else:
        raise DncCacheUnreadable(f"{path}: not a DNC cache (a {type(raw).__name__})")
    return normalize_dnc_payload(data)


def dnc_cache_provider(path: Path) -> str | None:
    """The sequencer whose whole list was read when the cache at ``path`` was last dated, if any."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    provider = cast(dict[str, object], raw).get("provider")
    return provider if isinstance(provider, str) else None


def write_dnc_cache(
    path: Path,
    emails: Iterable[str],
    domains: Iterable[str],
    *,
    confirmed_empty: bool = False,
    provider: str | None = None,
) -> tuple[int, int]:
    """Merge a provider DNC read into the consolidate-time cache at ``path``; never drop an entry.

    The one writer of the cache, for the CLI verb, the scheduled ``dnc_sync`` and the refresh at the
    start of a hosted run alike. A partial
    or truncated provider read must not un-suppress people the cache already holds, and nothing
    here removes anyone from do-not-contact (the add-only rule ``dnc_add`` follows). So the cache
    is a superset of what the provider has ever returned, not a copy of its latest read: a
    reconciliation against the provider (:func:`reconcile_dnc`) must use a fresh read, never this
    file. Raises :class:`DncCacheUnreadable` instead of replacing a cache it cannot read. Holds the
    folder's :func:`ledger_lock` across read, merge and write, and writes atomically.

    ``confirmed_empty``: the caller read the whole list and every reply was well formed, so a cache
    that ends up with no entry is recorded as empty by fact (:data:`CONFIRMED_EMPTY_SOURCE`). Without
    it an empty cache stays one the strict check refuses.

    ``provider``: the sequencer whose whole list this is. Left out, the cache names none, so a hosted
    run with a sequencer connected reads the list again however new the date is.

    Returns the cache's ``(emails, domains)`` counts after the merge.
    """
    path = Path(path)
    with ledger_lock(path):
        merged_emails = {a for a in (_norm_addr(v) for v in emails) if a}
        merged_domains = {d for d in (_norm_domain(v) for v in domains) if d}
        if path.exists():
            old_emails, old_domains = _read_dnc_cache(path)
            merged_emails |= old_emails
            merged_domains |= old_domains
        body: dict[str, object] = {
            "emails": sorted(merged_emails),
            "domains": sorted(merged_domains),
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
        if confirmed_empty and not merged_emails and not merged_domains:
            body["source"] = CONFIRMED_EMPTY_SOURCE
        if provider:
            body["provider"] = provider
        fsio.atomic_write_text(
            path, json.dumps(body, ensure_ascii=False, indent=2) + "\n", mode=0o644
        )
    return len(merged_emails), len(merged_domains)


#: ``source`` of the cache that says "this company has no sequencer connected, so there is no
#: provider Do Not Contact list to read". Written only by :func:`sync_no_sequencer_marker`.
NO_SEQUENCER_SOURCE = "no-sequencer-connected"

#: ``source`` of the cache that says "the whole provider list was read, and it is empty". Written only
#: by :func:`write_dnc_cache` under ``confirmed_empty``.
CONFIRMED_EMPTY_SOURCE = "provider-list-empty"


def _is_empty_with_source(raw: object, sources: tuple[str, ...]) -> bool:
    """A cache that holds an entry is never an empty state, whatever its ``source`` says: its entries
    are real suppressions and it is held to the same rules as any other cache."""
    if not isinstance(raw, dict):
        return False
    data = cast(dict[str, object], raw)
    return data.get("source") in sources and not data.get("emails") and not data.get("domains")


def is_no_sequencer_marker(raw: object) -> bool:
    """Whether a parsed cache is the no-sequencer state: that ``source`` and not one entry."""
    return _is_empty_with_source(raw, (NO_SEQUENCER_SOURCE,))


def is_empty_by_fact(raw: object) -> bool:
    """Whether a parsed cache is empty for a recorded reason (no sequencer, or a list read as empty)
    and not because a read failed."""
    return _is_empty_with_source(raw, (NO_SEQUENCER_SOURCE, CONFIRMED_EMPTY_SOURCE))


def _says_nothing_about(raw: object, provider: str | None) -> bool:
    """An empty state that is not a read of ``provider``'s list, so it cannot stand for that list."""
    if is_no_sequencer_marker(raw):
        return True
    return is_empty_by_fact(raw) and cast(dict[str, object], raw).get("provider") != provider


def sync_no_sequencer_marker(path: Path, *, connected: bool, provider: str | None = None) -> str:
    """Keep the no-sequencer state of the cache at ``path`` true to ``connected``.

    ``consolidate --require-dnc`` refuses an empty cache, because an unread provider list and an
    empty one look the same. A company with no sequencer connected has no provider list at all, so
    it could never pass. This records that fact as a dated state the loader accepts as a
    legitimately empty list, inside the same freshness window as a real read. The caller is the
    run executor, which knows from the workspace's own credentials whether a sequencer is
    connected; a skill never writes this, and a hosted run cannot (``agent.ledger_guard``).

    Not connected: write or refresh the marker (``"written"``). Connected: remove a marker
    (``"cleared"``), so the next check waits for a real provider read. A cache that may
    hold entries is never touched (``"kept"``): nothing here un-suppresses a person. A list read as
    empty is kept while ``provider``, the sequencer it was read from, is the connected one; it is
    cleared after a switch and becomes the marker once no sequencer is connected. ``"absent"``
    when connected and there is no cache.
    """
    path = Path(path)
    if connected and not path.exists():
        return "absent"
    with ledger_lock(path):
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return "kept"
            if not (_says_nothing_about(raw, provider) if connected else is_empty_by_fact(raw)):
                return "kept"
            if connected:
                path.unlink()
                return "cleared"
        elif connected:
            return "absent"
        body: dict[str, object] = {
            "emails": [],
            "domains": [],
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source": NO_SEQUENCER_SOURCE,
        }
        fsio.atomic_write_text(
            path, json.dumps(body, ensure_ascii=False, indent=2) + "\n", mode=0o644
        )
    return "written"


def reconcile_dnc(
    ledger: dict[str, Suppression],
    provider_emails: Iterable[str],
    provider_domains: Iterable[str] = (),
) -> list[str]:
    """Findings where a :data:`PROVIDER_DNC_REASONS` row is not actually on the provider.

    This is the check the module docstring promised from the start and did not have. A
    ``dnc-optout`` row is a claim about a *third-party system*: that this person is on the
    provider's global do-not-contact list and therefore cannot be mailed by any sequence,
    including ones this repo did not build. Every other reason here is a claim about our own
    files, which :func:`verify` can settle by reading them. This one cannot be settled
    locally at all -- so until it was checked against a real payload it was simply believed.

    Deliberately one-directional. The reverse -- a provider entry with no ledger row -- is
    **not** a finding here: the provider list legitimately holds hand-added exclusions that
    were never opt-outs. Consolidation drops them through the freshness-gated cache
    (:func:`gtm_core.prospects_consolidate.paths.dnc_cache_path`). Reporting all of
    them would bury the direction that matters under entries that are working as intended,
    and a check people learn to ignore is not a check.
    """
    emails = {str(e).strip().lower() for e in provider_emails if str(e).strip()}
    # ONE normalisation, shared with `normalize_dnc_payload` — this used to re-implement
    # it inline, which is how two rules for one fact drift apart.
    domains = {d for d in (_norm_domain(x) for x in provider_domains) if d}
    claimed = sorted(
        (key, row)
        for key, row in ledger.items()
        if (row.reason or "").strip().lower() in PROVIDER_DNC_REASONS
    )

    if not emails and not domains:
        if not claimed:
            return []
        return [
            "provider-dnc-empty: the payload carried no DNC entries at all, so the "
            f"{len(claimed)} ledger row(s) claiming provider-side suppression could not be "
            "checked. An unparsed payload and an empty DNC list look identical here — "
            "refusing rather than reporting a clean reconciliation."
        ]

    findings: list[str] = []
    for _key, row in claimed:
        addr = (row.email or "").strip().lower()
        if not addr:
            continue
        domain = _norm_domain(addr.rpartition("@")[2])
        if addr in emails or (domain and domain in domains):
            continue
        findings.append(
            f"dnc-optout-not-on-provider: {addr} is recorded here as {row.reason} — a "
            "recipient-initiated do-not-contact — but is absent from the provider's DNC "
            "list. Any sequence outside this repo's ledger can still reach them."
        )
    return findings
