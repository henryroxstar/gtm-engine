"""Holdout sealing and P1 judge validation: confusion, kappa, flip rate, the four bars.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (holdout sealing,
P1 judge validation, and the holdout/prediction loaders the score CLI reads).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .labels import Label, label_from_dict

__all__ = [
    "ConfusionStats",
    "JudgeVerdict",
    "_load_holdout",
    "_predictions_from_records",
    "cohens_kappa",
    "confusion",
    "flip_rate",
    "judge_meets_bar",
    "seal_holdout",
]


# --------------------------------------------------------------------------- holdout sealing


def seal_holdout(
    labels: Sequence[Label], *, n_per_class: int = 15, cold_only: bool = True
) -> tuple[list[Label], list[Label]]:
    """Split ``labels`` into (train, holdout), class-balanced on ``send_it`` by a stable
    hash — ``n_per_class`` True and ``n_per_class`` False, chosen deterministically so a
    rerun reproduces the same split.

    Class-balancing matters: an unbalanced 30-row draw at, say, a 14% positive base rate
    yields ~4 positives, and TPR measured on 4 has a confidence interval too wide to
    distinguish a 0.90 judge from a 0.70 one (PRD §3.1). Raises if either class has fewer
    than ``n_per_class`` labels — better to fail loudly than seal an undersized holdout
    silently.
    """

    # `cold_only` keeps pre-filled rows OUT of the holdout. On a pre-filled row, keeping
    # the suggested answer is indistinguishable from agreeing with it, so validating the
    # suggesting judge against it is the same self-agreement the PRD rejects (§2.4) — just
    # quieter. Train may use every label; the holdout must be labels authored cold.
    # `repaired` joins `prefilled` in the exclusion for the same reason: copy the judge
    # shaped, labeled by a human, then used to validate that judge, is circular — the
    # judge is being scored against its own output wearing a human's signature.
    def _excluded(label_: Label) -> bool:
        return label_.prefilled or label_.repaired

    pool = [label_ for label_ in labels if not _excluded(label_)] if cold_only else list(labels)
    prefilled_pool = [label_ for label_ in labels if _excluded(label_)] if cold_only else []
    positives = sorted(
        (label_ for label_ in pool if label_.send_it), key=lambda label_: label_.row_id
    )
    negatives = sorted(
        (label_ for label_ in pool if not label_.send_it), key=lambda label_: label_.row_id
    )
    if len(positives) < n_per_class or len(negatives) < n_per_class:
        raise ValueError(
            f"cannot seal a class-balanced holdout of {n_per_class}/class from "
            f"{'cold-labeled' if cold_only else 'all'} rows: {len(positives)} positive, "
            f"{len(negatives)} negative available"
            + (
                f" ({len(prefilled_pool)} more exist but were pre-filled or repaired and are excluded — "
                "label more rows cold, or pass cold_only=False and accept that the holdout "
                "can no longer cleanly validate the judge that pre-filled it)"
                if prefilled_pool
                else ""
            )
        )

    def _split(pool: list[Label]) -> tuple[list[Label], list[Label]]:
        # Stable hash of row_id decides holdout membership — not just "first N sorted",
        # so the split is insensitive to how the label file happens to be ordered on disk.
        ranked = sorted(pool, key=lambda label_: hashlib.sha256(label_.row_id.encode()).hexdigest())
        return ranked[n_per_class:], ranked[:n_per_class]

    pos_train, pos_holdout = _split(positives)
    neg_train, neg_holdout = _split(negatives)
    # Pre-filled labels are never in the holdout, but they ARE legitimate training data.
    return pos_train + neg_train + prefilled_pool, pos_holdout + neg_holdout


# --------------------------------------------------------------------------- P1: judge validation


@dataclass(frozen=True)
class ConfusionStats:
    """Positive class = ``send_it is False`` (the operator would NOT send it) — the judge's
    job is catching defects, so "predicts a defect and there is one" is the true positive,
    matching PRD §3.2."""

    tp: int
    fp: int
    tn: int
    fn: int

    @property
    def tpr(self) -> float | None:
        denom = self.tp + self.fn
        return (self.tp / denom) if denom else None

    @property
    def tnr(self) -> float | None:
        denom = self.tn + self.fp
        return (self.tn / denom) if denom else None

    @property
    def n(self) -> int:
        return self.tp + self.fp + self.tn + self.fn


def confusion(labels: Sequence[Label], predictions: dict[str, bool]) -> ConfusionStats:
    """``predictions``: row_id -> predicted ``send_it`` (True = predicted sendable).
    A row_id with no prediction is skipped, not counted as a miss — a caller that forgot a
    row should see it via a coverage check, not via a silently-corrupted confusion matrix."""
    tp = fp = tn = fn = 0
    for label_ in labels:
        if label_.row_id not in predictions:
            continue
        pred_send = predictions[label_.row_id]
        actual_send = label_.send_it
        if not actual_send and not pred_send:
            tp += 1  # correctly caught a defect
        elif actual_send and not pred_send:
            fp += 1  # false alarm on a clean row
        elif actual_send and pred_send:
            tn += 1  # correctly passed a clean row
        else:
            fn += 1  # missed a real defect
    return ConfusionStats(tp=tp, fp=fp, tn=tn, fn=fn)


def cohens_kappa(labels: Sequence[Label], predictions: dict[str, bool]) -> float | None:
    """Chance-corrected agreement. Raw exact-match overstates a judge's discriminative
    power at a skewed base rate — this is the metric PRD §9 requires instead."""
    pairs = [
        (label_.send_it, predictions[label_.row_id])
        for label_ in labels
        if label_.row_id in predictions
    ]
    if not pairs:
        return None
    observed_agree = sum(1 for a, b in pairs if a == b) / len(pairs)
    p_a_true = sum(1 for a, _ in pairs if a) / len(pairs)
    p_b_true = sum(1 for _, b in pairs if b) / len(pairs)
    expected_agree = p_a_true * p_b_true + (1 - p_a_true) * (1 - p_b_true)
    if expected_agree >= 1.0:
        return 1.0 if observed_agree >= 1.0 else 0.0
    return (observed_agree - expected_agree) / (1 - expected_agree)


def flip_rate(pairs: Sequence[tuple[bool, bool]]) -> float:
    """Share of (original-order verdict, reversed-order verdict) pairs that disagree.
    A judge whose verdict depends on rubric-item order is a coin, whatever its agreement
    score with the human labels — PRD §3.2's stability control against position bias."""
    if not pairs:
        return 0.0
    return sum(1 for a, b in pairs if a != b) / len(pairs)


@dataclass(frozen=True)
class JudgeVerdict:
    passed: bool
    tpr: float | None
    tnr: float | None
    kappa: float | None
    flip: float
    reasons: list[str] = field(default_factory=list)


def judge_meets_bar(
    stats: ConfusionStats,
    kappa: float | None,
    flip: float,
    *,
    min_tpr: float = 0.90,
    min_tnr: float = 0.80,
    min_kappa: float = 0.6,
    max_flip: float = 0.10,
) -> JudgeVerdict:
    """PRD §3.2's four bars, applied together. All four must pass — a judge that nails
    TPR/TNR but flips under rubric-order reversal is unstable, not validated."""
    reasons = []
    if stats.tpr is None or stats.tpr < min_tpr:
        reasons.append(
            f"TPR {stats.tpr} < {min_tpr}"
            if stats.tpr is not None
            else "TPR undefined (no positives)"
        )
    if stats.tnr is None or stats.tnr < min_tnr:
        reasons.append(
            f"TNR {stats.tnr} < {min_tnr}"
            if stats.tnr is not None
            else "TNR undefined (no negatives)"
        )
    if kappa is None or kappa < min_kappa:
        reasons.append(f"kappa {kappa} < {min_kappa}" if kappa is not None else "kappa undefined")
    if flip > max_flip:
        reasons.append(f"flip rate {flip} > {max_flip}")
    return JudgeVerdict(
        passed=not reasons, tpr=stats.tpr, tnr=stats.tnr, kappa=kappa, flip=flip, reasons=reasons
    )


def _load_holdout(path: Path) -> list[Label]:
    """Read a sealed holdout file, refusing the two ways it can be silently worthless."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if not rows:
        # An empty holdout satisfies every purity assertion vacuously and reports a clean
        # pass. It is the failure this check exists to catch, not an edge case.
        raise ValueError(
            f"{path} is an EMPTY holdout — every purity check below would pass vacuously "
            "and the resulting judge score would mean nothing. Seal a real holdout first."
        )
    labels = [label_from_dict(d) for d in rows]
    prefilled = [label_ for label_ in labels if label_.prefilled]
    if prefilled:
        raise ValueError(
            f"{len(prefilled)} PRE-FILLED row(s) in the holdout. Validating a judge against "
            "rows it suggested the answers for is self-agreement wearing a statistic's "
            "clothes — re-seal with cold_only=True."
        )
    repaired = [label_ for label_ in labels if label_.repaired]
    if repaired:
        raise ValueError(
            f"{len(repaired)} REPAIRED row(s) in the holdout. That copy was re-composed by "
            "the judge's own repair loop, so scoring the judge on labels of it is the same "
            "circularity as a pre-filled row, one step further downstream — re-seal."
        )
    return labels


def _predictions_from_records(path: Path) -> tuple[dict[str, bool], int]:
    """``row_id -> predicted send_it`` from an adjudication JSONL, plus a skipped count.

    A judge ``verdict`` of ``send`` maps to ``send_it=True``; ``re-angle``/``drop`` map to
    False. Unscored rows and rows carrying no ``row_id`` are skipped and COUNTED — a
    silently short prediction set produces a confusion matrix over fewer rows than the
    reader thinks, which is the quietest way to overstate a judge.
    """
    from ..adjudication import read_records

    preds: dict[str, bool] = {}
    skipped = 0
    for rec in read_records(Path(path)):
        if rec.unscored or not rec.row_id or rec.verdict not in {"send", "re-angle", "drop"}:
            skipped += 1
            continue
        # A repaired body is copy the judge shaped. Scoring the judge on it is the same
        # circularity `prefilled` already guards against, one step further downstream.
        if rec.repaired:
            skipped += 1
            continue
        preds[rec.row_id] = rec.verdict == "send"
    return preds, skipped
