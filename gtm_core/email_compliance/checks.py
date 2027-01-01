"""The three pre-load checks (postal address, opt-out, markets) and their report render.

PRD-101 PI-R4.1 Batch 6.6: split from the email_compliance.py monolith; bodies verbatim
except the lazy ``_safe_segment`` import, re-rooted one package level up.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..paths import inside_workspace, resolve_content_root
from .gazetteer import city_country
from .markets import normalize_market
from .payloads import _plain

__all__ = [
    "CODE_UNSUB_LINK",
    "CODE_UNSUB_TEXT",
    "CODE_UNSUB_HEADER",
    "ONE_CLICK_SETTING",
    "Result",
    "one_click_required",
    "check_addresses",
    "check_optout",
    "check_markets",
    "render",
]


# Saleshandy sequence-setting codes (see plugin/skills/email-sequence/references/providers/saleshandy.md)
CODE_UNSUB_LINK = 1
CODE_UNSUB_TEXT = 2
CODE_UNSUB_HEADER = 13

# Per-company switch in content/<profile>/settings.json (the writable root, never profiles/): true
# means check_optout accepts the one-click header (code 13) only ON. Read by one_click_required,
# which also owns the default — always on for a hosted (C1) workspace, which reads no file, and
# off for an operator checkout unless its settings.json says true.
ONE_CLICK_SETTING = "one_click_unsubscribe_required"


@dataclass
class Result:
    """One named check with a verdict and human-readable detail lines."""

    name: str
    status: str  # PASS | FAIL | WARN
    detail: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return self.status == "FAIL"


def one_click_required(profile: str | None, content_root: Path | None = None) -> bool:
    """The per-company one-click switch: must the List-Unsubscribe header (code 13) be ON?

    A hosted (C1) run is always ON and reads no file: ``content/<profile>/settings.json`` sits
    inside the tree a hosted run may write, so a ``false`` there could be the run turning off the
    check it just failed, and workspace settings are a person's to change. Hosted is the session's
    ``GTM_WORKSPACE_ID`` OR a content root anywhere inside a workspace tree
    (:func:`gtm_core.paths.inside_workspace`, not the exact-shape :func:`~gtm_core.paths.workspace_of`):
    a run that blanks the variable and points ``GTM_CONTENT_ROOT`` at a folder below its content
    root is still inside its own tree. What this guards is a run that follows the procedure: it is
    not a control against a run that rewrites its own inputs, which supplies the sequencer settings
    this check reads and can clear both variables in its shell (both gaps are in ``PENDING.md``).
    Turning the switch off for one hosted company waits on a person-only setting; until then its
    tenants' senders,
    who have no standing rule of their own, get the RFC 8058 one-click the bulk-sender rules ask
    for. An operator checkout reads ``ONE_CLICK_SETTING``
    from ``content/<profile>/settings.json``; only a real boolean counts, and absent, unreadable or
    not a boolean is OFF, so the 2026-10-07 rule in :func:`check_optout` keeps the owner's passing
    sequences passing. A profile that is not a bare name is ON: the switch is never read from a
    path that climbs out of the content root (PRD-081 GE-R7, decision 081-OD-4).
    """
    from ..paths import _safe_segment

    root = content_root if content_root is not None else resolve_content_root()
    if os.environ.get("GTM_WORKSPACE_ID") or inside_workspace(root) is not None:
        return True
    if not profile:
        return False
    try:
        settings = root / _safe_segment(profile, "profile") / "settings.json"
    except ValueError:
        return True
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    value = data.get(ONE_CLICK_SETTING) if isinstance(data, dict) else None
    return value if isinstance(value, bool) else False


# --------------------------------------------------------------------------- checks


def check_addresses(signatures: dict[str, str]) -> Result:
    """Every sending mailbox must carry an address-shaped signature.

    Address *shape* is all code can judge — a street number or postcode's worth of digits, and
    enough text to be an identity block. Whether the address is real and current is the operator's
    confirm, which is why every signature is echoed in the detail lines.
    """
    detail: list[str] = []
    bad = False
    if not signatures:
        return Result("postal address", "FAIL", ["no sending mailboxes in the payload"])
    for email, sig in sorted(signatures.items()):
        text = _plain(sig)
        if not text:
            detail.append(f"FAIL {email}: signature is empty — sends would carry no postal address")
            bad = True
        elif not re.search(r"\d", text):
            detail.append(f"FAIL {email}: signature has no digits — no street number or postcode")
            bad = True
        elif len(text.split()) < 6:
            detail.append(f"FAIL {email}: signature too short to be an identity block — {text!r}")
            bad = True
        else:
            detail.append(f"pass {email}: {text}")
    return Result("postal address", "FAIL" if bad else "PASS", detail)


def check_optout(settings: dict[int, str], *, require_one_click: bool = False) -> Result:
    """A visible link or text must exist, and the one-click header must be a decided value.

    The header is ``"1"`` (on) or an explicit ``"0"`` set on purpose: the operator's standing rule
    (2026-10-07) is opt-out by a plain reply to the unsubscribe TEXT with the header off, so an
    explicit ``"0"`` passes when the text (code 2) is set. An unset header is still a FAIL — an
    absent value is unknown, never a decision.

    ``require_one_click`` is the per-company switch (``ONE_CLICK_SETTING``, read by
    :func:`one_click_required`, always on for a hosted tenant): with it on, only ``"1"``
    passes and an explicit ``"0"`` fails even with the text set. Off — the operator default — is
    the standing rule above, unchanged (PRD-081 GE-R7, decision 081-OD-4).
    """
    detail: list[str] = []
    bad = False

    link = _plain(settings.get(CODE_UNSUB_LINK, ""))
    text = _plain(settings.get(CODE_UNSUB_TEXT, ""))
    header = settings.get(CODE_UNSUB_HEADER, "")
    if header == "1":
        detail.append("pass one-click List-Unsubscribe header (code 13) is ON")
    elif header == "0" and text and not require_one_click:
        detail.append(
            "pass one-click List-Unsubscribe header (code 13) is OFF by operator rule — opt-out is "
            "the unsubscribe text (code 2)"
        )
    elif header == "0" and text:
        detail.append(
            "FAIL one-click List-Unsubscribe header (code 13) is OFF and this company requires it "
            f"({ONE_CLICK_SETTING}, always on for a hosted tenant) — set it to '1'"
        )
        bad = True
    elif header == "0":
        detail.append(
            "FAIL one-click List-Unsubscribe header (code 13) is OFF and no unsubscribe text "
            "(code 2) is set — the reply-'stop' text is the opt-out when the header is off"
        )
        bad = True
    else:
        detail.append(
            f"FAIL one-click List-Unsubscribe header (code 13) is {header or 'unset'!r} — set it to "
            "'1', or to '0' on purpose with the unsubscribe text (code 2) set"
        )
        bad = True

    if link:
        detail.append(f"pass unsubscribe link (code 1): {link}")
    if text:
        detail.append(f"pass unsubscribe text (code 2): {text}")
    if not link and not text:
        detail.append("FAIL no visible opt-out — set an unsubscribe link (code 1) or text (code 2)")
        bad = True

    return Result("opt-out", "FAIL" if bad else "PASS", detail)


def _classify_market_rows(
    rows: list[dict], allowed: set[str], wildcard: bool, suppressed: set[str]
) -> tuple[list[str], list[str], list[str], list[str], int]:
    out_of_market: list[str] = []
    unknown: list[str] = []
    conflicts: list[str] = []
    ambiguous: list[str] = []
    excluded = 0
    for row in rows:
        country = (row.get("country") or row.get("Country") or "").strip()
        who = (row.get("email") or row.get("Email") or "?").strip()
        city = (row.get("city") or row.get("City") or "").strip()
        if who.lower() in suppressed:
            excluded += 1
            continue
        if not country:
            unknown.append(f"{who} (city: {city or 'none'})")
        elif not wildcard and normalize_market(country) not in allowed:
            out_of_market.append(f"{who} — {country}")
        elif not wildcard:
            # The declared country is in-market. Before accepting it, ask the city.
            implied, is_ambiguous = city_country(city)
            if implied and implied != normalize_market(country):
                verdict = "OUT of market" if implied not in allowed else "in market"
                conflicts.append(
                    f"{who} — declared {country!r}, city {city!r} implies "
                    f"{implied.title()} ({verdict})"
                )
            elif is_ambiguous:
                ambiguous.append(f"{who} — declared {country!r}, city {city!r} is not unique")
    return out_of_market, unknown, conflicts, ambiguous, excluded


def check_markets(
    rows: list[dict],
    target_markets: list[str],
    *,
    strict: bool = False,
    suppressed: set[str] | None = None,
) -> Result:
    """Every lead's country must sit inside ``target_markets``.

    A blank country is *unknown*, not *allowed*: it is reported as its own bucket and, under
    ``--strict-market``, fails the gate.

    A literal ``"global"`` entry (case-insensitive) is a wildcard — see ``MarketGate`` in
    ``gtm_core.prospects_consolidate`` for why — and disables the jurisdiction check for every row
    that NAMES a country. It never forgives a blank one: under ``"global"`` a blank country fails
    with or without ``--strict-market``, because a wildcard that also waived the evidence would
    leave no gate at all. The postal-address and opt-out checks are separate results the wildcard
    never reaches (PRD-081 GE-R7, decision 081-OD-4).

    ``suppressed`` is the set of lower-cased emails carried by the **suppression ledger**
    (``gtm_core.suppression``); those rows are not being loaded, so they are excluded from the
    verdict and reported separately. Trust the ledger, never the file's own ``suppression``
    column: that column is written onto a build output that the next ``prospects_consolidate``
    run regenerates and silently discards, so honouring it here would let a rebuilt file pass a
    gate it no longer satisfies. Without this parameter a correctly-suppressed list can never go
    green — and a gate that always fails is a gate people stop running, which is how 32
    out-of-market leads reached a live sequence on 2026-08-12.
    """
    allowed = {normalize_market(m) for m in target_markets}
    wildcard = "global" in allowed
    suppressed = suppressed or set()
    out_of_market, unknown, conflicts, ambiguous, excluded = _classify_market_rows(
        rows, allowed, wildcard, suppressed
    )

    detail = [
        f"markets in scope: {', '.join(target_markets)}",
        f"{len(rows) - excluded} lead(s) checked",
    ]
    if excluded:
        detail.append(f"{excluded} row(s) excluded by the suppression ledger — not being loaded")
    if out_of_market:
        detail.append(
            f"FAIL {len(out_of_market)} lead(s) outside target_markets — drop before loading:"
        )
        detail += [f"  - {r}" for r in out_of_market[:20]]
        if len(out_of_market) > 20:
            detail.append(f"  … and {len(out_of_market) - 20} more")
    if conflicts:
        detail.append(
            f"FAIL {len(conflicts)} lead(s) whose city contradicts the declared country — "
            "the country column is enrichment-supplied and cannot be trusted alone; "
            "resolve each before loading:"
        )
        detail += [f"  - {r}" for r in conflicts[:20]]
        if len(conflicts) > 20:
            detail.append(f"  … and {len(conflicts) - 20} more")
    if ambiguous:
        label = "FAIL" if strict else "WARN"
        detail.append(
            f"{label} {len(ambiguous)} lead(s) whose city exists in more than one country — "
            "jurisdiction unproven, same risk as a blank country:"
        )
        detail += [f"  - {r}" for r in ambiguous[:10]]
        if len(ambiguous) > 10:
            detail.append(f"  … and {len(ambiguous) - 10} more")
    if unknown:
        label = "FAIL" if strict or wildcard else "WARN"
        detail.append(
            f"{label} {len(unknown)} lead(s) with no country — resolve or exclude; they are not 'allowed' by default"
        )
        if wildcard:
            detail.append(
                "  'global' widens the market list, never the evidence — a blank country fails"
            )
        detail += [f"  - {r}" for r in unknown[:10]]
        if len(unknown) > 10:
            detail.append(f"  … and {len(unknown) - 10} more")

    if out_of_market or conflicts or ((unknown or ambiguous) and strict) or (unknown and wildcard):
        status = "FAIL"
    elif unknown or ambiguous:
        status = "WARN"
    else:
        status = "PASS"
    return Result("markets", status, detail)


# --------------------------------------------------------------------------- capabilities
#
# SC2/SC4 live in `gtm_core.capability_preflight`: judging what the PROVIDER does and what
# this workspace switched on is a different question from judging what this SEQUENCE
# carries. That module imports `Result`/`extract_settings` from HERE, so this one imports
# it lazily inside the CLI paths that need it — one direction at import time, no cycle.
# The capability Result still joins `_preflight`'s single list and single exit status: a
# second gate is a gate somebody runs separately, which is to say occasionally.


# --------------------------------------------------------------------------- report


def render(results: list[Result], *, markdown: bool = False) -> str:
    if markdown:
        lines = ["| Check | Verdict | Detail |", "|---|---|---|"]
        for r in results:
            first = r.detail[0] if r.detail else ""
            lines.append(f"| {r.name} | **{r.status}** | {first} |")
            for extra in r.detail[1:]:
                lines.append(f"| | | {extra} |")
        return "\n".join(lines)
    lines = []
    for r in results:
        lines.append(f"[{r.status}] {r.name}")
        lines += [f"    {d}" for d in r.detail]
    return "\n".join(lines)
