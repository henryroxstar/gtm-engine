"""A per-run dollar allowance for each media worker, checked BEFORE the paid call (PRD-080 ``BL-R18``).

Finding ``N-21``: the image, video and voice workers metered after the call and best-effort, so inside
one node nothing bounded what a run could spend on the house keys. C22's run ceiling
(``gtm_core.spend_protection``) is read when a node STARTS; a node that loops on a worker can spend
past it before the next node is checked. This is the bound inside the node.

**What is totalled, per worker** (the ``tool`` name its own cost rows carry), and why both halves:

* this run's rows in ``content/<profile>/costs.jsonl`` (``GTM_RUN_ID`` stamps them, see
  ``gtm_core.ledgers._stamp_run_id``), so a later node of the same run, in a new worker process, starts
  from what the earlier nodes spent and not from zero. Read strictly: a ledger whose spend cannot be
  totalled refuses the call rather than reading as zero;
* plus every call THIS process sent whose cost row is not in that ledger. A call is counted the moment
  it is claimed, before the request leaves, and stops being counted here only when its row has landed
  in the run's ledger. So a call in flight counts, a call that failed after it was sent counts (the
  worker cannot always tell whether it was billed: a read timeout may have rendered), and with no run
  id every call counts, because then the process is the only run there is.

The claim is synchronous on purpose: with no ``await`` between the read and the reservation, two
concurrent tool calls in one worker cannot both pass on the same figure.

**The real bound across processes** (stated 2026-11-15 after review; an earlier draft understated it).
Each node starts its own worker process, and a process sees only the ledger's landed rows plus its OWN
in-flight calls. So P processes of the same worker running at once (nodes of one concurrent frontier) can
each spend close to the whole allowance: that worker's run total can reach about P x allowance, an
overshoot of about (P - 1) x allowance. What bounds the run as a whole is C22's per-run ceiling
(``gtm_core.spend_protection.check_run_spend_ceiling``): it totals EVERY row of the run in
``costs.jsonl``, these workers' rows included (``tests/agent/test_media_allowance.py``, the run-ceiling
test), and is checked before each node starts, so once the run's total passes the ceiling no further node
starts. The overshoot is therefore confined to the nodes already in flight; it does not compound across
the run. A file-locked reservation through the ledger would close it, and was judged not worth its cost
while frontiers are a handful of nodes wide.

**The number.** ``GTM_MEDIA_RUN_ALLOWANCE_USD``, read on every call, default $2.00 PER WORKER per run:
about a 12-card carousel at 2K with a few redos. It is not a run budget: the three media workers
together may reach $6 in one run, above C22's $5 default run ceiling, which stays the run-wide bound
(checked at each node start). ``0`` turns paid media off. A value that is not a finite, non-negative number refuses
every paid call (fail closed, and the error names the variable); a value above C22's per-run clamp is
held to the clamp, so no setting makes media spend unlimited. The value is operator environment, never
the run-writable ``settings.json``: a run must not be able to raise its own allowance.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

from gtm_core.ledger_reads import sum_run_costs
from gtm_core.paths import _safe_segment, resolve_content_root

__all__ = [
    "ALLOWANCE_ENV",
    "DEFAULT_ALLOWANCE_USD",
    "allowance_usd",
    "child_env",
    "claim",
    "landed",
]

ALLOWANCE_ENV = "GTM_MEDIA_RUN_ALLOWANCE_USD"
DEFAULT_ALLOWANCE_USD = 2.00
#: C22's per-run clamp (``gtm_core.spend_protection.CLAMP_MAX_RUN_COST_USD``; a test holds them equal).
#: Not imported: that module imports ``gtm_core.video_presets``, which the OSS carve withholds, and this
#: module ships, because ``agent/mcp_config.py`` and the voice worker import it.
CLAMP_USD = 25.00

#: Dollars this process has sent per worker that the run's ledger does not (yet) hold. Module state
#: because each worker is its own stdio process: one process, one run.
_outside_ledger: dict[str, float] = {}


def allowance_usd() -> float | None:
    """This run's allowance per worker, in dollars, or ``None`` when the configured value is unusable."""
    raw = (os.getenv(ALLOWANCE_ENV) or "").strip()
    if not raw:
        return DEFAULT_ALLOWANCE_USD
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0.0:
        return None
    return min(value, CLAMP_USD)


def child_env(env: dict[str, str]) -> dict[str, str]:
    """A media worker's stdio env, carrying the operator's allowance when one is set.

    A stdio child inherits nothing (``agent/mcp_config.py``), so without this an operator's value would
    never reach the worker and the default would apply without a word. Unset stays unset: the worker's
    own default is the one source of the number.
    """
    value = os.environ.get(ALLOWANCE_ENV)
    if value is not None:
        env[ALLOWANCE_ENV] = value
    return env


def _run_ledger() -> tuple[Path, str] | None:
    """``(costs.jsonl path, run id)`` when this process's spend rows are stamped with a run, else None."""
    run_id = (os.getenv("GTM_RUN_ID") or "").strip()
    profile = (os.getenv("GTM_PROFILE") or "").strip()
    if not run_id or not profile:
        return None
    _safe_segment(profile, "profile")
    return resolve_content_root() / profile / "costs.jsonl", run_id


def claim(tool: str, cost_usd: float) -> str | None:
    """Reserve ``cost_usd`` of ``tool``'s allowance for one paid call about to be sent.

    ``None`` means go ahead (the call is now counted); otherwise the sentence to return to the brain,
    and nothing was reserved. Call it after every check that can refuse for free and immediately
    before the request, so a refusal here is the last thing standing between the brain and the bill.
    """
    limit = allowance_usd()
    if limit is None:
        return f"{ALLOWANCE_ENV} is not a finite, non-negative number of dollars, so no paid call is made."
    try:
        keyed = _run_ledger()
        recorded = 0.0 if keyed is None else sum_run_costs(*keyed, strict=True, tool=tool)
    except Exception:  # noqa: BLE001 — a spend that cannot be totalled is refused, never read as zero
        return "this run's cost ledger cannot be read, so its media spend cannot be totalled; no paid call is made."
    spent = recorded + _outside_ledger.get(tool, 0.0)
    if spent + cost_usd > limit + 1e-9:
        return (
            f"this run's {tool} allowance of ${limit:.2f} is used (${spent:.2f} spent; this call would "
            f"cost ${cost_usd:.2f}), so no paid call is made. An operator can raise {ALLOWANCE_ENV}."
        )
    _outside_ledger[tool] = _outside_ledger.get(tool, 0.0) + cost_usd
    return None


def landed(tool: str, cost_usd: float, metered: bool) -> None:
    """A claimed call succeeded. When its cost row reached this run's ledger, the ledger counts it from
    now on, so this process stops counting it too (counting both would refuse calls early)."""
    if metered and _run_ledger() is not None:
        _outside_ledger[tool] = max(0.0, _outside_ledger.get(tool, 0.0) - cost_usd)
