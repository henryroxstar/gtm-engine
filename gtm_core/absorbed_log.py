"""The operator-side record of a charge the wallet could not cover (PRD 2026-10-29 Phase 3, N3).

A charge larger than the balance stops the balance at zero and the difference is absorbed. That is a cost the
operator carries, so it is said out loud: a WARNING, or an ERROR (which Sentry's logging integration reports)
at or above ``GTM_ABSORBED_ALERT_CREDITS``. Kept out of ``gtm_core.metering`` so the money path stays small.
"""

from __future__ import annotations

import logging
import os

_log = logging.getLogger(__name__)


def absorbed_alert_credits() -> float:
    """``GTM_ABSORBED_ALERT_CREDITS``: an absorbed shortfall at or above this many credits is logged as an
    ERROR (which Sentry's logging integration reports); below it, a WARNING. Default 5,000 (= $5). An unset,
    unreadable or non-positive value means the default, so the alert can never be silently switched off."""
    try:
        value = float(os.getenv("GTM_ABSORBED_ALERT_CREDITS", "").strip() or 5000.0)
    except ValueError:
        return 5000.0
    return value if value > 0 else 5000.0


def log_absorbed(
    workspace_id: str, run_id: str | None, credits: float, *, marked_review: bool = False
) -> None:
    """PRD 2026-10-29 Phase 3 N3: the part of a charge the wallet could not cover is ours; say so. Call it
    AFTER the transaction that took the money has committed, so a retry or a rollback never logs twice.

    ``marked_review``: the wallet has a refund or dispute reversal, so what was absorbed may be refunded credit
    a run had already spent, and the charge marked the wallet for review (PRD-080 BL-R20, OD-5; red team
    2026-11-16). That is always an ERROR, whatever the amount: it is the alert that puts a person on the case."""
    level = (
        logging.ERROR if marked_review or credits >= absorbed_alert_credits() else logging.WARNING
    )
    _log.log(
        level,
        "run_charge_absorbed run=%s workspace=%s credits=%.0f: the wallet held less than the charge; the "
        "balance stopped at zero and the shortfall is absorbed%s",
        run_id or "-",
        workspace_id,
        credits,
        "; the wallet has a refund or dispute reversal and is marked for review "
        "(workspace_wallets.reversal_review_at)"
        if marked_review
        else "",
    )
