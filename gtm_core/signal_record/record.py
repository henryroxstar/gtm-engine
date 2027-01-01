"""check_record — the whole-row signal-record gate.

Split from signal_record.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import datetime
from pathlib import Path

from ..merge_hygiene import Finding
from ..merge_hygiene.signal_clean import signal_clause
from ..signal_sources import validate_source_evidence
from .checks import (
    _AGENT_WORD_RE,
    _check_observed_date,
    _check_quality_columns,
    _check_verdict_and_relation,
)
from .schema import AgentKind
from .text import (
    _HTTPS_RE,
    _SEARCH_PAGE_RE,
    _company_core,
    _named_in,
    evidence_supports,
    normalise_company,
)

__all__ = [
    "check_record",
]


def _check_source_url(row: dict, out: list[Finding]) -> str:
    url = (row.get("signal_source_url") or "").strip()
    if not url:
        out.append(
            Finding("block", "signal_source_url", "signal-source-missing", "clause has no source")
        )
    elif not _HTTPS_RE.match(url):
        out.append(
            Finding(
                "block",
                "signal_source_url",
                "signal-source-malformed",
                f"{url!r} is not an https URL",
            )
        )
    elif _SEARCH_PAGE_RE.search(url):
        out.append(
            Finding(
                "block",
                "signal_source_url",
                "signal-source-is-search",
                f"{url!r} is a search results page, not the source that carries the fact",
            )
        )
    return url


def _check_evidence(
    row: dict,
    clause: str,
    why_now: str,
    url: str,
    eff_lane: str | None,
    eff_sources_dir: Path | str | None,
    eff_profile: str | None,
    out: list[Finding],
) -> str:
    evidence = (row.get("signal_evidence") or "").strip()
    if not evidence:
        out.append(
            Finding(
                "block",
                "signal_evidence",
                "signal-evidence-missing",
                "clause has no verbatim source span behind it",
            )
        )
    else:
        if len(evidence) < 20:
            out.append(
                Finding(
                    "block",
                    "signal_evidence",
                    "evidence-too-short",
                    f"evidence is {len(evidence)} characters — under the 20-character minimum",
                )
            )
        else:
            out.extend(
                validate_source_evidence(
                    evidence,
                    url,
                    lane=eff_lane,
                    sources_dir=eff_sources_dir,
                    profile=eff_profile,
                )
            )
        ok, unsupported, unsourced = evidence_supports(clause or why_now, evidence)
        if unsourced:
            out.append(
                Finding(
                    "block",
                    "signal_evidence",
                    "signal-number-unsourced",
                    f"clause asserts {sorted(unsourced)} — absent from the quoted source",
                )
            )
        if not ok and not unsourced:
            out.append(
                Finding(
                    "block",
                    "signal_evidence",
                    "signal-evidence-unsupported",
                    f"clause asserts words the source span does not: {unsupported[:8]}",
                )
            )
    return evidence


def _check_subject(row: dict, company: str, evidence: str, out: list[Finding]) -> None:
    subject = (row.get("signal_subject") or "").strip()
    if not subject:
        out.append(
            Finding(
                "block",
                "signal_subject",
                "signal-subject-missing",
                "nothing records who the fact is about",
            )
        )
    else:
        s_key, c_key = normalise_company(subject), normalise_company(company)
        if company and s_key != c_key and s_key == _company_core(company):
            # "Tidewater" for "Tidewater Financial" is usually the same company and sometimes
            # a namesake; the record cannot tell which, so a person confirms it. Never silent.
            out.append(
                Finding(
                    "warn",
                    "signal_subject",
                    "signal-subject-short-form",
                    f"the recorded subject {subject!r} is a shorter form of {company!r} — "
                    f"confirm it is the same company",
                )
            )
        elif company and s_key != c_key:
            out.append(
                Finding(
                    "block",
                    "signal_subject",
                    "signal-subject-mismatch",
                    f"fact is about {subject!r}, the email goes to {company!r}",
                )
            )
        if evidence and not _named_in(subject, evidence):
            out.append(
                Finding(
                    "warn",
                    "signal_subject",
                    "signal-subject-absent-from-evidence",
                    f"{subject!r} does not appear in the quoted source span",
                )
            )


def _check_agent_kind(
    row: dict, company: str, clause: str, why_now: str, out: list[Finding]
) -> None:
    kind = (row.get("signal_agent_kind") or "").strip().lower()
    uses_agent_word = bool(_AGENT_WORD_RE.search(clause or why_now))
    if not kind or kind == AgentKind.UNCLEAR:
        out.append(
            Finding(
                "block",
                "signal_agent_kind",
                "agent-kind-unresolved",
                "clause not classified ai/human/none — the homonym is the whole risk",
            )
        )
    elif kind not in {AgentKind.AI, AgentKind.HUMAN, AgentKind.NONE}:
        out.append(
            Finding(
                "block", "signal_agent_kind", "agent-kind-unknown", f"{kind!r} is not an agent kind"
            )
        )
    elif kind == AgentKind.HUMAN:
        out.append(
            Finding(
                "block",
                "signal_agent_kind",
                "agent-kind-human",
                f"{company!r}'s 'agents' are people — an AI-agent pitch off this clause misreads it",
            )
        )
    elif kind == AgentKind.NONE and uses_agent_word:
        out.append(
            Finding(
                "block",
                "signal_agent_kind",
                "agent-kind-contradiction",
                "clause uses the word 'agent' but the record says the fact involves none",
            )
        )
    elif kind == AgentKind.AI and not uses_agent_word:
        out.append(
            Finding(
                "warn",
                "signal_agent_kind",
                "agent-kind-unused",
                "record classifies an AI-agent fact but the clause never says so",
            )
        )


def check_record(
    row: dict,
    as_of: datetime.date | None = None,
    lane: str | None = None,
    sources_dir: Path | str | None = None,
    profile: str | None = None,
    signal_age_days: int | None = None,
) -> list[Finding]:
    """Validate one row's research record. Empty list means the record checks out.

    Reuses :class:`gtm_core.merge_hygiene.Finding` so a caller can merge these with
    ``check_row``'s output and treat both as one stream — there is no second finding
    type to teach every downstream gate about.

    A row with no clause and no why_now is a generic-arc row: it makes no dated claim, so
    provenance fields have nothing to be provenance for, and only the verdict is required.
    `signal_clause` is derived from `why_now` when the row carries no stored clause.
    """
    out: list[Finding] = []
    today = as_of or datetime.date.today()
    why_now = (row.get("why_now") or "").strip()
    clause = (row.get("signal_clause") or signal_clause(why_now)).strip()
    company = (row.get("company") or "").strip()
    eff_lane = (lane if lane is not None else row.get("lane") or "").strip() or None
    eff_sources_dir = sources_dir
    eff_profile = profile if profile is not None else row.get("profile")

    _check_verdict_and_relation(row, company, out)
    _check_quality_columns(row, out)

    if not clause and not why_now:
        return out  # generic arc: no claim, nothing to source

    if why_now and not clause:
        out.append(
            Finding(
                "block",
                "why_now",
                "signal-clause-underivable",
                f"why_now is populated ({why_now[:60]!r}) but cannot be reduced to a clean signal clause",
            )
        )

    url = _check_source_url(row, out)

    _check_observed_date(row, today, clause, why_now, out, signal_age_days)

    evidence = _check_evidence(
        row, clause, why_now, url, eff_lane, eff_sources_dir, eff_profile, out
    )

    _check_subject(row, company, evidence, out)

    _check_agent_kind(row, company, clause, why_now, out)

    return out
