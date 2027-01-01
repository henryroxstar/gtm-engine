"""The audit's shared vocabulary: rule populations, lane verdicts, and the two result records.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (the audit section's
constants and dataclasses). Kept apart from the audit and verdict-filter logic so both can
share one definition without importing each other.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..finding_budget import WARN_BUDGET, budget_verdict
from ..lane_verdicts import LANE_VERDICTS as _LANE_VERDICTS

__all__ = [
    "AccountAudit",
    "GENERIC_LANE_ADVISORY",
    "GENERIC_LANE_STAYS_ERROR",
    "LANE_VERDICTS",
    "VerdictFilterStats",
    "_JUDGE_MAY_REMOVE_LANES",
    "_ROW_LEVEL_RULES",
]


# --- the audit -----------------------------------------------------------


#: Findings counted per contact row rather than per account. Everything else is
#: deduped to one finding per company.
_ROW_LEVEL_RULES = frozenset(
    {
        "domain-mismatch",
        "domain-personal",
        "domain-unverifiable",
        "verdict-missing",
        "verdict-unknown",
        "verdict-reason-missing",
        "verdict-inadmissible",
        "relation-unresolved",
        "relation-competitor",
        "relation-regulator",
        "relation-partner",
        "relation-adjacent",
        "relation-public-body",
        "signal-clause-underivable",
        "signal-source-missing",
        "signal-source-malformed",
        "signal-source-is-search",
        "signal-observed-missing",
        "signal-observed-future",
        "signal-stale",
        "signal-evidence-missing",
        "signal-evidence-unsupported",
        "signal-number-unsourced",
        "signal-subject-missing",
        "signal-subject-mismatch",
        "signal-subject-absent-from-evidence",
        "signal-subject-short-form",
        "agent-kind-unresolved",
        "agent-kind-unknown",
        "agent-kind-human",
        "agent-kind-contradiction",
        "agent-kind-unused",
    }
)


@dataclass
class AccountAudit:
    rows: int = 0
    #: the test-scoped `--signal-age-days` override in force, or None (the per-segment limit)
    signal_age_days: int | None = None
    accounts: int = 0
    no_dossier: int = 0
    domain_academic: int = 0
    domain_academic_medical: int = 0
    domain_mismatch: int = 0
    domain_personal: int = 0
    domain_unverifiable: int = 0
    stale_artifact: int = 0
    why_now_not_signal: int = 0
    competitor: int = 0
    competitor_direct: int = 0
    leadership_unverified: int = 0
    record_missing_columns: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Warning classes the operator accepted for this run, by name. Never a blanket
    #: pass — see :mod:`gtm_core.finding_budget`.
    acked: tuple[str, ...] = ()
    budget: int = WARN_BUDGET
    #: WARN classes the LANE itself made advisory — the generic lane's research-absence
    #: aggregates from :func:`_demote_generic_lane_findings`. Printed, never budgeted: the
    #: body they describe references no research, so the operator was acknowledging them on
    #: every generic run by rote (ten classes, every time), and an acknowledgment nobody
    #: reads buys headroom for the classes they should have read. Since 2026-09-24 they
    #: count the way an acked class counts; ``acked`` itself stays the operator's own list.
    advisory: tuple[str, ...] = ()

    @property
    def warn_verdict(self):
        """The WARN tier graded against the readability budget.

        Domain and record findings are per row; dossier, competitor and leadership
        findings are per account. Reporting both against one denominator produces a
        rate that reads precise and is wrong, so each class is told which population
        it was counted over.
        """
        return budget_verdict(
            self.warnings,
            self.accounts,
            denominators=dict.fromkeys(_ROW_LEVEL_RULES, self.rows),
            acked=(*self.acked, *self.advisory),
            budget=self.budget,
        )

    @property
    def failed(self) -> bool:
        """ERRORs block. So does an unreadable WARN tier, and so does a list that
        predates the research record — neither can be reviewed into a safe send."""
        return bool(self.errors) or bool(self.record_missing_columns) or self.warn_verdict.blocked


@dataclass
class VerdictFilterStats:
    """What :func:`filter_by_verdict` did, so a caller can print the same three lines
    ``main()`` always has — instead of reimplementing the filter and silently omitting
    the calibrated-judge drop, which is how the status dashboard once audited a
    different, larger population than the enrollment gate does."""

    total: int = 0
    kept: int = 0
    judge_dropped: int = 0  # calibrated judge additionally removed
    judge_advisory: int = 0  # uncalibrated judge flagged `drop`, kept anyway
    cxo_dropped: int = 0
    cxo_unverified: int = 0
    tier4_dropped: int = 0
    refused_rows: list[dict] = field(default_factory=list)


#: Which researcher ``verdict`` values may enrol in each lane (see ``gtm_core.lane_router``).
#: Re-exported, not defined here: the consolidation sweep needs the same rule to filter the
#: hand-send list, and it cannot import this module (this one imports IT). The definition
#: and its full rationale live in :mod:`gtm_core.lane_verdicts`; one rule, one home.
#:
#: Historical note kept with the importer because it is about THIS gate: until 2026-09-03
#: a `re-angle` row reached no sequence at all, because every enrollment path required
#: `send` and had no fallback (461 of 598 pooled rows were stranded).
LANE_VERDICTS = _LANE_VERDICTS
#: Lanes in which a CALIBRATED judge's ``drop`` removes a row. Never generic or repair: the
#: judge read the PERSONALISED body, and its rejection of that argument is the reason the
#: row is in those lanes at all.
_JUDGE_MAY_REMOVE_LANES = frozenset({"", "signal", "personalised"})
#: Findings a GENERIC-lane row carries as ONE aggregate warning per class instead of a
#: per-row ERROR. A generic body references no research, so a research record that is
#: ABSENT or unresolved — no dossier, no verdict, no relation, no source / date / evidence /
#: subject, an unclassified agent kind — says what the row lacks for a PERSONALISED send,
#: not that this send is unsafe. Every other class — competitor, academic domain, stale
#: artifact, an inadmissible verdict — stays ERROR in every lane.
#:
#: An EXPLICIT set, never a `signal-` / `agent-kind-` prefix. Until 2026-09-21 it was the
#: prefix, which also demoted `signal-stale`, `signal-observed-future` and
#: `signal-source-is-search`: a row carrying a dated signal past the freshness window was
#: waved through the generic lane as "advisory". Absent and wrong are different defects.
GENERIC_LANE_ADVISORY = frozenset(
    {
        "no-dossier",
        "verdict-missing",
        "relation-unresolved",
        "signal-clause-underivable",
        "signal-source-missing",
        "signal-observed-missing",
        "signal-evidence-missing",
        "signal-subject-missing",
        "agent-kind-unresolved",
        "agent-kind-unused",
        # Added 2026-09-23. It escaped the 2026-09-21 classification because it is not a
        # member of `_ROW_LEVEL_RULES`, and the membership test iterated that set — so the
        # test written to prevent unclassified rules could not see this one, and it stayed
        # an ERROR in every lane until an operator hit it. A `why_now` reading "no dated
        # public why-now found this pass" is an honest ABSENCE, which is what this set is
        # for; it is not the prefix-based demotion the 2026-09-21 split ended, because that
        # reversal waved through records that were present and FALSE.
        "why-now-not-a-signal",
    }
)
#: The other half: everything the generic lane does NOT demote.
#:
#: Its core is the record rules that mean the record is present and WRONG — stale, dated in
#: the future, sourced from a search page or a non-URL, contradicted by its own evidence,
#: about a different company, or classifying the "agents" as people. Freshness and truth
#: are an ERROR in every lane: the row carries a false record whether or not this body
#: quotes it, and the next lane it is re-routed into will.
#:
#: Widened 2026-09-23 to every OTHER rule this gate can emit — the competitor, domain,
#: freshness, artifact and verdict classes — so the two sets together are **exhaustive**
#: rather than "the record rules, plus an unexamined default for everything else". This
#: changes no behaviour: demotion keys on :data:`GENERIC_LANE_ADVISORY` membership alone,
#: so these rules already stayed errors. What changes is that a rule can no longer sit
#: outside the classification unnoticed. `why-now-not-a-signal` did exactly that for two
#: days because the membership test iterated `_ROW_LEVEL_RULES`, which it is not a member
#: of — the test written to prevent unclassified rules could not see the unclassified rule.
#: The test now derives every emittable rule from the source and pins the union to it.
GENERIC_LANE_STAYS_ERROR = frozenset(
    {
        # the record is present and wrong
        "evidence-too-short",
        "signal-source-malformed",
        "signal-source-is-search",
        "signal-observed-future",
        "signal-stale",
        "signal-evidence-unsupported",
        "signal-number-unsourced",
        "signal-subject-mismatch",
        "signal-subject-absent-from-evidence",
        "signal-subject-short-form",
        "agent-kind-unknown",
        "agent-kind-human",
        "agent-kind-contradiction",
        # the account is one we must not write to at all
        "competitor-direct",
        "competitor-flag",
        "relation-competitor",
        "relation-regulator",
        "relation-partner",
        "relation-adjacent",
        "relation-public-body",
        # the contact's own address is wrong or unusable — a property of the row, not of
        # its research record, so no lane's body style makes it safe
        "domain-academic",
        "domain-academic-medical",
        "domain-mismatch",
        "domain-personal",
        "domain-unverifiable",
        # present and stale, or present and malformed
        "leadership-freshness",
        "stale-artifact-string",
        "verdict-unknown",
        "verdict-reason-missing",
        "verdict-inadmissible",
    }
)
