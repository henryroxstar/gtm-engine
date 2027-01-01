"""Spec copy and lint record reading for email campaign dashboard."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..hook_coverage.config import parse_spec
from ..prospects_consolidate import _pool_dir


def lint_records(profile: str, content_root: Path | None) -> dict[str, dict]:
    """Copy-QA records, each tagged with whether it still describes what is staged.

    A PASS is a statement about **one body and one list**. Edit either after the sequence
    was staged and the record still says PASS while the sequencer holds something else —
    which is the most dangerous possible reading of this page, because "checked and
    loaded" is exactly what a reader acts on when they press send.

    Found 2026-08-19: the four Run-500 sequences were re-linted clean after a copy
    rewrite and a 42-row suppression, and nothing on the page distinguished that from the
    live sequences, which still held the pre-rewrite bodies and the pre-suppression list.
    The record now carries a fingerprint of the spec and CSV it read; this recomputes them.
    """
    out: dict[str, dict] = {}
    for path in sorted(_pool_dir(profile, content_root).glob("lint-*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not rec.get("sequence_id"):
            continue
        drift = []
        for label, key, digest_key in (
            ("copy", "spec", "spec_sha256"),
            ("recipient list", "csv", "csv_sha256"),
        ):
            recorded = rec.get(digest_key)
            src = Path(rec.get(key, ""))
            if not recorded:
                # Pre-fingerprint record: cannot prove freshness either way.
                drift.append(f"{label} (unverifiable — record predates fingerprinting)")
                continue
            if not src.is_file():
                drift.append(f"{label} (source file is gone)")
            elif hashlib.sha256(src.read_bytes()).hexdigest()[:16] != recorded:
                drift.append(f"{label} changed since the check ran")
        rec["drift"] = drift
        out[rec["sequence_id"]] = rec
    return out


def spec_copy(spec_path: Path) -> list[dict]:
    """Subject, day and the argument line for each email in one spec.

    Reads the spec with ``merge_render_linter.parse_spec`` — the same parser
    :mod:`~gtm_core.email_campaign_dashboard.sources` and the merge-render gate use — rather
    than a second regex of its own. The second regex is not hypothetical: this function used
    to carry one that required a blank line between the ``**Step N — Day D**`` header and its
    blockquote, and every spec on disk writes them adjacent. It therefore returned NOTHING for
    every campaign, silently, and the one caller that divides by it —
    :func:`~gtm_core.email_campaign_dashboard.views_status._forecast_block` — reported a
    two-touch day-0/day-5 sequence as "2 emails over 0 days … 1 working day", finishing the
    day it starts. A parser that returns an empty list looks exactly like a campaign with no
    copy, which is why nothing caught it.
    """
    if not spec_path.is_file():
        return []

    out = []
    for tch in parse_spec(spec_path.read_text(encoding="utf-8")):
        body = [ln.strip() for ln in tch.body.splitlines() if ln.strip()]
        out.append(
            {
                "step": tch.number,
                "day": tch.day,
                "subject": tch.subject or "",
                "opener": next((ln for ln in body[1:] if ln != "{{Why Now}}."), ""),
                "body": "\n".join(body),
                "words": sum(len(ln.split()) for ln in body),
            }
        )
    return out
