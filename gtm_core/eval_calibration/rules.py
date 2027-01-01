"""P2 rule lifecycle: fire rates plus human evidence into a per-rule verdict.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (P2 section).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from .labels import Label

__all__ = ["RuleVerdict", "rule_fire_rates", "rule_lifecycle_report"]


# --------------------------------------------------------------------------- P2: rule lifecycle


@dataclass(frozen=True)
class RuleVerdict:
    rule: str
    fires: int
    total: int
    fire_rate: float | None
    injected_instances: int
    injected_penalised: int
    verdict: str  # "keep" | "recalibrate" | "delete-candidate" | "no-control" | "insufficient-data"
    reason: str


def rule_fire_rates(qa_records: Sequence[dict]) -> dict[str, tuple[int, int]]:
    """Aggregate ``fires`` / ``total renders`` per rule across one or more persisted
    ``merge_render_linter --json`` QA records (the ``by_rule`` + ``renders`` fields)."""
    fires: dict[str, int] = defaultdict(int)
    totals: dict[str, int] = defaultdict(int)
    for rec in qa_records:
        renders = rec.get("renders", 0)
        by_rule = rec.get("by_rule", {})
        checks_run = rec.get("checks_run", {})
        for rule in checks_run:
            totals[rule] += renders
        for rule, levels in by_rule.items():
            fires[rule] += sum(levels.values())
    return {rule: (fires.get(rule, 0), totals.get(rule, 0)) for rule in totals}


def rule_lifecycle_report(
    qa_records: Sequence[dict],
    labels: Sequence[Label],
    *,
    saturated_threshold: float = 0.40,
    dead_fire_threshold: int = 0,
    min_injected_for_verdict: int = 1,
    min_records_for_deletion: int = 2,
    not_human_visible: Sequence[str] = (),
) -> list[RuleVerdict]:
    """One :class:`RuleVerdict` per rule, per PRD §3.3's bands. A rule with no persisted
    QA record and no injected-label evidence is reported ``no-control`` rather than
    omitted — silence about a rule's status is exactly the failure this report exists to
    end.

    ``not_human_visible`` names rules whose defect **cannot appear on a labeling sheet** —
    the field never renders into the visible body, or the sheet withholds it as PII
    (:func:`gtm_core.build_eval_sheet.build_injected_golden_rows` returns exactly this
    list). They are reported ``not-human-visible`` and are **never** delete candidates:
    absence of a human penalty is meaningless for a defect no human could see, and reading
    it as "nobody cared" would retire working rules on an artifact of the sheet. Their
    real negative control is the mutation suite, which tests the linter directly.

    ``min_records_for_deletion`` guards the zero-fires band, and it exists because of what
    this report said on its first real run (2026-08-22): given ONE QA record from one clean
    list and no labels, it classified **62 of 69 rules** as delete candidates. Every one of
    those rules had simply never been exercised — that list contained no empty company, no
    trademark glyph, no role address. Zero fires across a single spec is *absence of
    evidence*, and reporting it as evidence of uselessness would retire the fleet on one
    healthy list. Below the threshold the band reports ``insufficient-data``, which is the
    same distinction this module already makes for ``no-control``: unknown is not fine.
    """
    invisible = set(not_human_visible)
    n_records = len(qa_records)
    rates = rule_fire_rates(qa_records)
    injected_by_rule: dict[str, list[Label]] = defaultdict(list)
    for label_ in labels:
        if label_.injected and label_.injected_rule:
            injected_by_rule[label_.injected_rule].append(label_)

    all_rules = set(rates) | set(injected_by_rule) | invisible
    out = []
    for rule in sorted(all_rules):
        fires, total = rates.get(rule, (0, 0))
        fire_rate = (fires / total) if total else None
        injected = injected_by_rule.get(rule, [])
        # "Penalised" = the operator's holistic label agrees the row should not send.
        penalised = sum(1 for label_ in injected if not label_.send_it)

        if rule in invisible:
            # Checked BEFORE every other band: this rule's defect cannot reach a labeling
            # sheet, so no human-evidence band applies to it in either direction.
            verdict, reason = (
                "not-human-visible",
                "defect never renders into a labeling sheet (field absent from the copy, "
                "or withheld as PII) — human labels carry no signal about it; judge it by "
                "the mutation suite, never by absence of a penalty",
            )
        elif fire_rate is None and not injected:
            verdict, reason = (
                "no-control",
                "no persisted QA record and no labeled injected instance",
            )
        elif injected and len(injected) >= min_injected_for_verdict and penalised == 0:
            verdict, reason = (
                "delete-candidate",
                f"fires but none of {len(injected)} injected instance(s) were penalised — "
                "the defect is real and nobody cares",
            )
        elif fire_rate is not None and fire_rate > saturated_threshold:
            verdict, reason = (
                "recalibrate",
                f"fires on {fire_rate:.0%} of renders — describes the list, doesn't screen it",
            )
        elif fire_rate is not None and fire_rate <= dead_fire_threshold and not injected:
            if n_records < min_records_for_deletion:
                verdict, reason = (
                    "insufficient-data",
                    f"zero fires, but across only {n_records} QA record(s) and no injected "
                    f"label — a rule this list never exercised is unproven, not useless "
                    f"(needs {min_records_for_deletion})",
                )
            else:
                verdict, reason = (
                    "delete-candidate",
                    f"zero fires across {n_records} QA records and no injected-label evidence",
                )
        elif injected and penalised > 0:
            verdict, reason = (
                "keep",
                f"{penalised}/{len(injected)} injected instances penalised by the operator",
            )
        elif fire_rate is not None:
            verdict, reason = "keep", f"fires at {fire_rate:.0%}, within the discriminating band"
        else:
            verdict, reason = (
                "insufficient-data",
                "fire rate known but no injected-label evidence yet",
            )

        out.append(
            RuleVerdict(
                rule=rule,
                fires=fires,
                total=total,
                fire_rate=fire_rate,
                injected_instances=len(injected),
                injected_penalised=penalised,
                verdict=verdict,
                reason=reason,
            )
        )
    return out
