"""Writing the sheet: the declared question subset, duplicates, blanks, and the two files.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/build_eval_sheet.py (SHEET_FIELDS +
write outputs).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from ..eval_calibration import GoldenRow, evals_dir, render_labeling_sheet
from ..messaging import card

__all__ = [
    "SHEET_FIELDS",
    "_duplicated_ids",
    "add_duplicates",
    "choose_blank",
    "write_golden_set",
]


#: The questions the operator's sheet asks — this module's DECLARED subset of the one
#: quality card (:mod:`gtm_core.messaging.card`), in the spelling a label file stores them
#: under. Declared here because this module owns the sheet surface; a question added to the
#: card reaches the operator only by being added to
#: :data:`gtm_core.messaging.card.SHEET_QUESTIONS`, and a question added HERE that the card
#: does not hold turns ``tests/unit/test_messaging_card.py`` red rather than quietly
#: collecting an answer no label field can store.
SHEET_FIELDS: tuple[str, ...] = card.label_fields(card.SHEET_QUESTIONS)


# --------------------------------------------------------------------------- write outputs


def add_duplicates(rows: list[GoldenRow], n: int) -> list[GoldenRow]:
    """Repeat ``n`` rows, unmarked and spread through the sheet, so the labeler meets the
    same email twice without knowing it.

    A duplicate shares its ``row_id``, so :func:`gtm_core.eval_calibration.intra_rater_agreement`
    can recover self-agreement afterward — the ceiling on the whole program, and the only
    way to tell "the judge is weak" from "the target is noisy" when validation disappoints.
    Chosen by stable hash and interleaved at fixed offsets rather than randomly, so the
    sheet reproduces exactly on a re-run."""
    if n <= 0 or not rows:
        return list(rows)
    n = min(n, len(rows))
    picked = sorted(rows, key=lambda r: r.row_id)[:n]
    out = list(rows)
    # Spread the repeats across the back half, far from their originals so the labeler is
    # unlikely to recognise them from short-term memory alone.
    step = max(1, len(out) // (n + 1))
    for i, dup in enumerate(picked):
        out.insert(min(len(out), len(out) // 2 + (i + 1) * step), dup)
    return out


def choose_blank(rows: list[GoldenRow], n_blank: int) -> set[str]:
    """Which ``row_id``s stay unfilled when the sheet is pre-filled.

    Stratified across injected/real by stable hash, because the blank set becomes the
    sealed holdout and a holdout with no planted defects in it would have almost no
    negative class to measure TNR against.

    **Every duplicated row is forced blank**, over and above ``n_blank``. A duplicate
    exists to measure the labeler against themselves; pre-filling it would show the same
    suggestion in both places, the labeler would keep it both times, and
    :func:`gtm_core.eval_calibration.intra_rater_agreement` would report a flawless 1.0
    that measures nothing but the suggestion's stability. Relying on sort order to make
    this happen (as it did by luck on the first real run) is not a guarantee, so it is
    enforced here."""
    if n_blank <= 0 and not _duplicated_ids(rows):
        return set()
    injected = sorted({r.row_id for r in rows if r.injected})
    real = sorted({r.row_id for r in rows if not r.injected})
    share_inj = round(n_blank * len(injected) / max(1, len(injected) + len(real)))
    take_inj = injected[: min(share_inj, len(injected))]
    take_real = real[: max(0, n_blank - len(take_inj))]
    return set(take_inj) | set(take_real) | _duplicated_ids(rows)


def _duplicated_ids(rows: Sequence[GoldenRow]) -> set[str]:
    seen: set[str] = set()
    dups: set[str] = set()
    for r in rows:
        if r.row_id in seen:
            dups.add(r.row_id)
        seen.add(r.row_id)
    return dups


def write_golden_set(
    profile: str,
    rows: list[GoldenRow],
    *,
    content_root: Path | None = None,
    prefill: dict | None = None,
) -> dict:
    out_dir = evals_dir(profile, content_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    date = datetime.now(UTC).strftime("%Y-%m-%d")

    sheet_path = out_dir / f"sheet-{date}.md"
    sheet_path.write_text(
        render_labeling_sheet(rows, prefill=prefill, fields=SHEET_FIELDS), encoding="utf-8"
    )

    internal_path = out_dir / f"internal-{date}.jsonl"
    internal_path.write_text(
        "\n".join(
            json.dumps(
                {
                    "row_id": r.row_id,
                    "spec": r.spec,
                    "csv": r.csv,
                    "touch": r.touch,
                    "email": r.email,
                    "injected": r.injected,
                    "injected_rule": r.injected_rule,
                }
            )
            for r in rows
        )
        + "\n",
        encoding="utf-8",
    )
    return {"sheet": str(sheet_path), "internal": str(internal_path), "rows": len(rows)}
