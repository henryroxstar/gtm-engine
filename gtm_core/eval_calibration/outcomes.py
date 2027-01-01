"""P3 outcome reconciliation: do judge-pass rows out-reply judge-fail rows, per stratum.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (P3 section).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["ReconciliationResult", "reconcile_outcomes"]


# --------------------------------------------------------------------------- P3: outcome reconciliation


@dataclass(frozen=True)
class ReconciliationResult:
    stratum: str
    n_events: int
    send_rate_judge_pass: float | None
    send_rate_judge_fail: float | None
    authoritative: str  # "outcomes" | "labels" — which source wins for this stratum
    note: str


def reconcile_outcomes(
    judged_rows: Sequence[dict],
    outcome_rows: Sequence[dict],
    *,
    min_events: int = 5,
    stratum_key: str = "stratum",
) -> list[ReconciliationResult]:
    """Join judge verdicts (``judged_rows``: dicts carrying at least ``email``,
    ``judge_send_it``, and ``stratum_key``) to reply outcomes (``outcome_rows``: the shape
    :mod:`gtm_core.outcomes` writes — ``channel``, ``outcome``, ``ref`` as the recipient
    email) and reports, per stratum, whether judge-pass rows out-reply judge-fail rows.

    Enforces PRD §3.6's rules: silence (a non-reply) is never a LABEL — the min-events
    floor is computed only from rows that appear in ``outcome_rows`` at all, and a stratum
    below ``min_events`` stays ``authoritative: "labels"`` (taste keeps the last word)
    rather than letting one reply flip a verdict. Silence is, however, correctly a RATE
    denominator: ``send_rate_judge_pass``/``_fail`` divide by every judged row in the
    group, not just the ones that replied — a 2-reply group of 100 is a 2% rate, not a
    100% rate over the 2 rows that happened to reply.
    """
    positive_outcomes = {"reply_positive", "positive_reply", "meeting"}
    positive_tags = {"positive:interested", "positive:meeting", "positive:closed"}
    negative_outcomes = {"opt_out", "reply_negative", "unsubscribe"}
    negative_tags = {"objection:do-not-contact", "objection:not-interested", "objection:timing"}

    # The producer (`sequencer_outcomes.plan_rows`) writes EVERY reply as `outcome: reply` and
    # the sentiment as a TAG (`positive:*` / `objection:*`), with the recipient in
    # `meta.prospect_email` while `ref` is the THREAD id. Until 2026-09-03 this read only
    # `outcome` and only `ref` — so a negative reply counted as positive and no real row
    # joined at all; the fixtures passed because they used untagged `ref=email` rows, which
    # stay valid below (an untagged `reply` is the legacy positive).
    def _who(row: dict) -> str:
        meta_raw = row.get("meta")
        meta = meta_raw if isinstance(meta_raw, dict) else {}
        return str(meta.get("prospect_email") or row.get("ref") or "").strip().lower()

    def _class(row: dict) -> str | None:
        outcome = str(row.get("outcome") or "")
        tags = {t for t in (row.get("tags") or []) if isinstance(t, str)}
        if outcome in positive_outcomes or tags & positive_tags:
            return "pos"
        if outcome in negative_outcomes or tags & negative_tags:
            return "neg"
        if outcome == "reply":
            return "pos" if not tags else "neutral"
        return None

    classified = [(_who(row), _class(row)) for row in outcome_rows if row.get("channel") == "email"]
    replied_positive = {who for who, c in classified if c == "pos"}
    replied_negative = {who for who, c in classified if c == "neg"}
    replied_neutral = {who for who, c in classified if c == "neutral"}
    had_any_outcome = replied_positive | replied_negative | replied_neutral

    by_stratum: dict[str, list[dict]] = defaultdict(list)
    for row in judged_rows:
        by_stratum[row.get(stratum_key, "")].append(row)

    out = []
    for stratum, rows in sorted(by_stratum.items()):
        # n_events (drives the min-events floor) counts only rows with SOME informative
        # outcome — that is the statistical-confidence question. The RATE below is a
        # different question ("what fraction of everyone judge-pass replied positively")
        # and must keep silence in the denominator: a group of 100 judge-pass rows with 2
        # replies is a 2% rate, not a 100% rate over the 2 rows that happened to reply.
        events = [r for r in rows if (r.get("email") or "").strip().lower() in had_any_outcome]
        n_events = len(events)
        judge_pass = [r for r in rows if r.get("judge_send_it")]
        judge_fail = [r for r in rows if not r.get("judge_send_it")]

        def _rate(group: list[dict]) -> float | None:
            if not group:
                return None
            positive = sum(
                1 for r in group if (r.get("email") or "").strip().lower() in replied_positive
            )
            return positive / len(group)

        rate_pass = _rate(judge_pass)
        rate_fail = _rate(judge_fail)
        if n_events >= min_events:
            authoritative = "outcomes"
            note = f"{n_events} events — enough to let outcomes speak for this stratum"
        else:
            authoritative = "labels"
            note = (
                f"only {n_events} event(s), below the {min_events}-event floor — one reply "
                "could flip a verdict here, so operator labels stay authoritative"
            )
        out.append(
            ReconciliationResult(
                stratum=stratum,
                n_events=n_events,
                send_rate_judge_pass=rate_pass,
                send_rate_judge_fail=rate_fail,
                authoritative=authoritative,
                note=note,
            )
        )
    return out
