"""The row/account audit: dossier, domain, copy, competitor and research-record findings.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (the audit half of
the audit section).
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

from ..account_relation_gate import check_row_relation, parse_relation_ack
from ..account_relation_load import load_index as load_relation_index
from ..competitor_index import CompetitorHit, competitor_match
from ..finding_budget import WARN_BUDGET
from ..prospects_consolidate import dossier_folder
from ..signal_record import audit_records
from ..signal_sources import sources_dir_for
from ..verdict_refusals import inadmissible_findings
from .copy_checks import stale_artifact_string, why_now_not_a_signal
from .domains import DomainIssue, domain_issue, load_domain_aliases
from .dossier import DossierDepth, classify_dossier_folder
from .model import LANE_VERDICTS, AccountAudit
from .verdicts import _demote_generic_lane_findings

__all__ = ["_audit_row_issues", "_competitor_finding", "audit_rows"]


def _competitor_finding(
    a: AccountAudit,
    r: dict,
    tok: str,
    competitors: dict[str, CompetitorHit],
    flagged: set[tuple[str, str]],
) -> None:
    """Record this row's competitor hit, once per (account, entry).

    Read for every ROW, ahead of the account dedupe: a row's own email is one of its
    identities, so the second contact on an account can be the one whose address is the
    competitor's.
    """
    company = r.get("company", "")
    hit = competitor_match(
        company, r.get("company_domain", ""), competitors, email=r.get("email", "")
    )
    if not hit or (tok, hit.summary) in flagged:
        return
    flagged.add((tok, hit.summary))
    a.competitor += 1
    if hit.direct:
        a.competitor_direct += 1
        a.errors.append(
            f"competitor-direct: {company!r} — {hit.summary} — a direct competitor is "
            f"not a framing problem; there is no cold pitch that survives it"
        )
    else:
        a.warnings.append(f"competitor-flag: {company!r} — {hit.summary}")


def _audit_row_issues(
    a: AccountAudit,
    r: dict,
    lane: str,
    domain_aliases: set[frozenset[str]] | None,
) -> None:
    """Check domain, why_now, and artifact issues for a single row."""
    company = r.get("company", "")
    issue, detail = domain_issue(r, domain_aliases)
    if issue == DomainIssue.ACADEMIC:
        a.domain_academic += 1
        a.errors.append(
            f"domain-academic: {r.get('email', '')!r} at {company!r} — {detail} — an "
            f"academic address is not a legitimate corporate contact here"
        )
    elif issue == DomainIssue.ACADEMIC_MEDICAL:
        a.domain_academic_medical += 1
        a.warnings.append(
            f"domain-academic-medical: {r.get('email', '')!r} at {company!r} — "
            f"{detail} — declared in domain-aliases.toml as this account's own "
            f"academic domain (an academic medical centre genuinely runs corporate mail "
            f"on .edu); confirm the seat is a buyer and not a clinician"
        )
    elif issue == DomainIssue.MISMATCH:
        a.domain_mismatch += 1
        a.warnings.append(
            f"domain-mismatch: {r.get('email', '')!r} at {company!r} — {detail} — "
            f"often benign (parent/subsidiary, brand vs. legal-name domain); confirm "
            f"before send"
        )
    elif issue == DomainIssue.PERSONAL:
        a.domain_personal += 1
        a.warnings.append(
            f"domain-personal: {r.get('email', '')!r} at {company!r} — free webmail, "
            f"confirm this is really the buyer's working address"
        )
    elif issue == DomainIssue.UNVERIFIABLE:
        a.domain_unverifiable += 1

    why_not = why_now_not_a_signal(r.get("why_now", ""))
    if why_not:
        a.why_now_not_signal += 1
        consequence = (
            "why_now is not merged into a generic body, so no recipient reads this "
            "sentence — but the row has no dated why-now for a personalised send"
            if lane.strip().lower() == "generic"
            else "why_now is the merge field; this row would open its email with that sentence"
        )
        a.errors.append(f"why-now-not-a-signal: {company!r} — {why_not}. {consequence}")

    artifact = stale_artifact_string(company)
    if artifact:
        a.stale_artifact += 1
        a.errors.append(
            f"stale-artifact-string: {company!r} carries a research-note suffix "
            f"({artifact!r}) that leaked into the live merge field"
        )


def audit_rows(
    rows: list[dict],
    profile: str,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
    *,
    fieldnames: list[str] | None = None,
    acked: tuple[str, ...] = (),
    budget: int = WARN_BUDGET,
    as_of: datetime.date | None = None,
    lane: str = "",
    signal_age_days: int | None = None,
    acked_domains: set[str] | None = None,
    recorded_overrides: list[dict[str, Any]] | None = None,
) -> AccountAudit:
    """Audit a load-ready prospect list for account-level integrity, immediately
    before it becomes sequence copy — the whole reason this runs after ``list_fit``
    (which judges the list before research spend) and after ``merge_render_linter``
    is designed to run (which judges the rendered copy): this is the last check that
    can still stop a bad row before a human ever sees it as a "ready" email.
    """
    a = AccountAudit(rows=len(rows), acked=acked, budget=budget, signal_age_days=signal_age_days)
    relation_index = load_relation_index(profile, profiles_root)
    domain_aliases = load_domain_aliases(profile, profiles_root)
    if acked_domains is None:
        acked_domains = set()
        for item in acked:
            res = parse_relation_ack(item)
            if res:
                acked_domains.add(res[1])

    # The research record. Owned by gtm_core.signal_record; this gate owns the moment
    # it runs — the same arrangement as check_row above, and for the same reason: the
    # finding existed and nothing re-read it before a batch loaded.
    rec = audit_records(
        rows,
        fieldnames if fieldnames is not None else (list(rows[0]) if rows else []),
        as_of=as_of,
        lane=lane,
        signal_age_days=signal_age_days,
        # `content_root / "sources"` (no profile segment) once sent this to the SAME
        # tenant-less folder regardless of which profile's rows were being audited — the
        # hook writes under `<content_root>/<profile>/sources`, so a caller that passed an
        # explicit `content_root` (every in-process caller: preflight_report,
        # prospect_readiness) never saw a single real capture.
        sources_dir=sources_dir_for(profile, content_root) if content_root else None,
        profile=profile,
    )
    if rec.missing_columns:
        a.record_missing_columns = rec.missing_columns
    else:
        a.errors.extend(rec.errors)
        a.warnings.extend(rec.warnings)
    # A named lane is a claim about which verdicts may be in this list. Checked here, not
    # only under --require-verdict: until 2026-09-21 `--lane generic` alone looked at no
    # verdict, so a `drop` row audited PASS. (After the filter none remain — a no-op.)
    if lane.strip():
        lane_key = lane.strip().lower()
        a.errors.extend(
            inadmissible_findings(rows, lane_key, LANE_VERDICTS.get(lane_key, frozenset()))
        )

    # Row-level checks: every contact carries its own email, so these run per row.
    from ..lanes.router import account_key

    for r in rows:
        _audit_row_issues(a, r, lane, domain_aliases)

    # Account-level checks: dedupe by org identity so one company with several
    # contacts doesn't produce a repeated dossier/competitor finding per contact.
    seen: set[str] = set()
    flagged: set[tuple[str, str]] = set()
    for r in rows:
        company = r.get("company", "")
        domain = r.get("company_domain", "")
        tok = account_key(r)
        if tok and tok not in seen:
            seen.add(tok)
            a.accounts += 1
            has, folder_name, why_not = dossier_folder(profile, company, domain, content_root)
            if not has:
                a.no_dossier += 1
                a.errors.append(
                    f"no-dossier: {company!r} — {why_not}; decide which is this account's folder"
                    if why_not
                    else f"no-dossier: {company!r} has no research behind its Why Now clause"
                )
            elif classify_dossier_folder(profile, folder_name, content_root) == DossierDepth.BRIEF:
                a.leadership_unverified += 1

        check_row_relation(
            a,
            r,
            tok,
            relation_index,
            flagged,
            as_of=as_of,
            acked_domains=acked_domains,
            recorded_overrides=recorded_overrides,
        )

    # Two checks whose finding is the SAME sentence with a different name in it, and
    # which by construction fire on most of a bulk run: the dossier variant is chosen
    # once for the whole list, and a provider export either carries company_domain or
    # does not. Emitted per account they saturate the WARN tier at 80-95% and bury the
    # 1-3% classes that actually discriminate (2026-08-19: leadership-freshness alone
    # was 82 of the 93 warnings on one list). One aggregate finding says the same thing,
    # costs 1 against the readability budget instead of 82, and states the coverage as
    # a rate — which is the form that shows it is a decision about the run, not news
    # about an account.
    if a.leadership_unverified:
        a.warnings.append(
            f"leadership-freshness: {a.leadership_unverified}/{a.accounts} account(s) have "
            f"only the prospecting-brief dossier, which by design skips the fresh "
            f"leadership re-check — a departure, a death, or a reorg on any of them would "
            f"not have been caught. Read the ones where that matters before enrolling."
        )
    if a.domain_unverifiable:
        a.warnings.append(
            f"domain-unverifiable: {a.domain_unverifiable}/{a.rows} row(s) carry no "
            f"company_domain, so the domain check could not run on them at all — a "
            f"skipped check, not a passed one"
        )

    _demote_generic_lane_findings(a, lane)
    return a
