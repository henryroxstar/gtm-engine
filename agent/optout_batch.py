"""A bounded, resumable batch for the opt-out sweep (PRD 2026-10-29 §3.C, test B13).

The sweep keeps ONE global watermark: the newest thread timestamp it has finished with. Bounding a run to N
threads is only safe if the watermark never moves past a thread that was not read, because the next run starts
strictly above it and a skipped thread is then lost for good (the one failure this module family exists to
prevent). So a bounded batch is cut oldest-first, never splits a group of threads that share a timestamp (the
selection test is a strict ``>``, so a half-read tie would strand its other half), and the watermark advances
to the newest thread actually read. Threads with no timestamp are scanned last: they are always "new" and can
never advance the watermark, so they must not starve the dated ones.
"""

from __future__ import annotations

import logging
from typing import Any

from gtm_core.optout_watch import thread_ts

logger = logging.getLogger("agent.optout_sweep")


def split_batch(candidates: list[dict], max_threads: int | None) -> tuple[list[dict], int]:
    """``(threads to read now, how many are deferred to the next run)``.

    ``None`` means unbounded: every candidate, in the order given, exactly as before this existed.
    """
    if max_threads is None:
        return candidates, 0
    if max_threads < 1:
        raise ValueError("max_threads must be at least 1")
    if len(candidates) <= max_threads:
        return candidates, 0
    ordered = sorted(candidates, key=lambda t: (not thread_ts(t), thread_ts(t)))
    cut = max_threads
    edge = thread_ts(ordered[cut - 1])
    if edge:
        while cut < len(ordered) and thread_ts(ordered[cut]) == edge:
            cut += 1
    return ordered[:cut], len(ordered) - cut


def note_deferred(ledgers: Any, provider: str, checked: int, deferred: int) -> None:
    """Report that the bound was hit. A ledger row and a log line, never a failure: the next run resumes."""
    logger.info(
        "optout_sweep: %d threads deferred to the next run (provider=%s checked=%d)",
        deferred,
        provider,
        checked,
    )
    try:
        ledgers.append_history(
            {
                "event": "optout_sweep_deferred",
                "skill": "optout-watch",
                "provider": provider,
                "checked": checked,
                "deferred": deferred,
                "detail": f"{deferred} threads deferred; the next sweep resumes from the watermark",
            }
        )
    except Exception:  # noqa: BLE001 — a report must never fail the sweep it describes
        logger.warning("optout_sweep: could not record the deferred count", exc_info=True)


def close_batch(
    ledgers: Any,
    stats: dict | None,
    provider: str,
    batch: list[dict],
    deferred: int,
    full_payload: dict,
) -> dict:
    """Report the run, and return the thread payload the watermark may advance over.

    Everything fetched when nothing was deferred (the behaviour before the bound existed); only the threads
    actually read when some were.
    """
    if stats is not None:
        stats.update(provider=provider, checked=len(batch), deferred=deferred)
    if not deferred:
        return full_payload
    note_deferred(ledgers, provider, len(batch), deferred)
    return {"threads": batch}
