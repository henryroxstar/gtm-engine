"""Spend protection and credit ceiling enforcement (10x Video PRD §1).

Guards against runaway credit burn before provider API dispatch:
- Evaluates declared `max_spend_credits` ceiling against cumulative run spend
- Logs per-call provider spend into `costs.jsonl`
- Preflight spend refusal happens BEFORE provider dispatch (pure arithmetic, zero model judgement)
"""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from typing import Any

from .ledger_reads import sum_run_costs
from .ledgers import Ledgers
from .paths import _safe_segment, resolve_content_root, resolve_profiles_root

__all__ = [
    "SpendCeilingExceeded",
    "check_spend_ceiling",
    "get_cumulative_run_spend",
    "log_provider_call_cost",
    "evaluate_preflight_spend",
    "DEFAULT_MAX_RUN_COST_USD",
    "CLAMP_MAX_RUN_COST_USD",
    "resolve_max_run_cost_usd",
    "check_run_spend_ceiling",
    "NODE_BUDGET_FLOOR_USD",
    "resolve_node_budget_usd",
]

DEFAULT_MAX_RUN_COST_USD = 5.00
CLAMP_MAX_RUN_COST_USD = 25.00
#: The least a node is ever handed (PRD-080 BL-R6). A node given $0 fails on its first token and is
#: told nothing useful — no partial draft, no "stopped because" in its own words — so a run at its
#: ceiling is stopped by the guard BEFORE the node starts, never by starving the node mid-turn.
#: PRD-101 KR1 is the one exception: a KNOWN payable headroom below the floor clamps to that
#: headroom — the floor never lifts a node's budget above what the workspace can pay.
NODE_BUDGET_FLOOR_USD = 0.25


def resolve_max_run_cost_usd(requested_ceiling: float | None = None) -> float:
    """Resolve and clamp per-run max spend in USD ($5.00 default, clamped to $25.00)."""
    if requested_ceiling is None or requested_ceiling <= 0:
        return DEFAULT_MAX_RUN_COST_USD
    return min(float(requested_ceiling), CLAMP_MAX_RUN_COST_USD)


def _finite_or(value: float | None, fallback: float) -> float:
    """``value`` as a float when it is a finite, non-negative number; else ``fallback``."""
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    return out if math.isfinite(out) and out >= 0.0 else fallback


def resolve_node_budget_usd(
    *,
    session_cap_usd: float,
    run_ceiling_usd: float,
    run_spent_usd: float,
    payable_usd: float | None = None,
    frontier_size: int = 1,
) -> float:
    """What ONE node may spend: the smallest of the session cap, its share of what is left under
    the run ceiling, and its share of what the workspace can pay — never below
    :data:`NODE_BUDGET_FLOOR_USD` (PRD-080 BL-R6; F-31 was every node getting the full session
    cap), with one exception: a KNOWN payable share below the floor clamps to that share, because
    PRD-101 KR1 requires ``max_budget_usd <= remaining_payable_usd`` across all stages — the floor
    never lifts the budget above what the workspace can pay.

    ``frontier_size`` is how many nodes run at once. They split the ceiling remainder and the
    payable amount between them; the session cap is per node and is not split.

    Pure arithmetic over figures the caller already holds; ``payable_usd=None`` means "not known
    here" and leaves the other two bounds alone. A non-finite or negative cap or ceiling cannot
    make the budget unlimited (it drops out of the ``min``, the other finite bound holds, and
    with none left the floor does); a non-finite spend reads as the whole ceiling spent, so a
    broken ledger figure narrows rather than widens.

    ``payable_usd`` arrives already net of this run's own spend
    (:func:`gtm_core.metering.compute_payable_headroom_usd`), so ``run_spent_usd`` is taken off
    the ceiling only: stage 1's $1.80 of a $2.50 wallet leaves stage 2 $0.70, neither the full
    $2.50 again nor $0.00 (PRD-115 BH-R1).
    """
    nodes = max(1, frontier_size)
    bounds = [
        _finite_or(session_cap_usd, math.inf),
        (_finite_or(run_ceiling_usd, math.inf) - _finite_or(run_spent_usd, math.inf)) / nodes,
    ]
    payable_bound: float | None = None
    if payable_usd is not None:
        payable_bound = max(0.0, _finite_or(payable_usd, 0.0)) / nodes
        bounds.append(payable_bound)
    budget = min(bounds)
    result = (
        NODE_BUDGET_FLOOR_USD if not math.isfinite(budget) else max(NODE_BUDGET_FLOOR_USD, budget)
    )
    if payable_bound is not None:
        # KR1 (PRD-101 PI-R1.2): the payable clamp wins over the floor — a known headroom below
        # $0.25 hands the node that headroom, never the floor lifted above what the workspace can
        # pay. The bound is finite even when the other figures are broken, so it also caps the
        # no-finite-bound floor fallback.
        result = min(result, payable_bound)
    return result


async def check_run_spend_ceiling(
    conn: Any,
    workspace_id: str,
    run_id: str,
    *,
    ceiling_usd: float | None = None,
    content_root: Path | None = None,
    profile: str | None = None,
) -> tuple[bool, float, float]:
    """Check if cumulative run spend in cost_records exceeds the per-run ceiling.

    Returns (is_exceeded, current_spend_usd, effective_ceiling_usd).

    With ``content_root`` AND ``profile`` given, the run's rows in the workers' file ledger
    (``content/<profile>/costs.jsonl``, ``cost_usd`` stamped with this ``run_id`` by the
    tools' own cost logging) are added to the ``cost_records`` sum: a worker's RocketReach or
    Firecrawl spend never reaches Postgres, and BL-R6 counts it against the same ceiling.
    Lenient read (a corrupt line is skipped), matching this module's other ledger reads.
    """
    from .runtime_state import hosted_single_store

    effective_ceiling = resolve_max_run_cost_usd(ceiling_usd)
    single_store = hosted_single_store()
    source_filter = "" if single_store else " AND COALESCE(source, 'brain') = 'brain'"
    spend = await conn.fetchval(
        f"""SELECT COALESCE(SUM(cost_usd_v2), 0.0) FROM cost_records
           WHERE workspace_id = $1::uuid AND run_id = $2::text{source_filter}""",  # noqa: S608 # nosec B608 — static filter constant
        workspace_id,
        str(run_id),
    )
    current_spend = float(spend or 0.0)
    if not single_store and content_root is not None and profile is not None:
        _safe_segment(profile, "profile")
        costs_path = Path(content_root) / profile / "costs.jsonl"
        current_spend += await asyncio.to_thread(sum_run_costs, costs_path, str(run_id))
    return current_spend > effective_ceiling, current_spend, effective_ceiling


class SpendCeilingExceeded(Exception):
    """Raised when an operation would cause cumulative spend to exceed the credit ceiling."""


def check_spend_ceiling(
    current_spend: int | float,
    next_call_credits: int | float,
    ceiling: int | float,
) -> None:
    """Deterministic ceiling check — arithmetic only, zero model judgement.

    Raises SpendCeilingExceeded if current_spend + next_call_credits > ceiling.
    """
    total = current_spend + next_call_credits
    if total > ceiling:
        raise SpendCeilingExceeded(
            f"Spend ceiling exceeded: cumulative spend of {current_spend} credits + "
            f"next call ({next_call_credits} credits) = {total} credits, "
            f"exceeding ceiling of {ceiling} credits."
        )


def get_cumulative_run_spend(content_root: Path, profile: str, run_id: str) -> int:
    """Sum credits spent for a given run_id from content/<profile>/costs.jsonl."""
    _safe_segment(profile, "profile")
    costs_file = content_root / profile / "costs.jsonl"
    if not costs_file.is_file():
        return 0

    total_credits = 0
    try:
        with costs_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    # Match by run_id or slug
                    if data.get("run_id") == run_id or data.get("slug") == run_id:
                        # credits or units
                        credits_val = data.get("credits")
                        if credits_val is None:
                            credits_val = data.get("units", 0)
                        total_credits += int(credits_val or 0)
                except (json.JSONDecodeError, ValueError, TypeError):
                    continue
    except OSError:
        return 0

    return total_credits


def log_provider_call_cost(
    content_root: Path,
    profile: str,
    *,
    run_id: str,
    shot_index: int,
    provider: str,
    credits: int,
    timestamp: str | None = None,
    usd_estimate: float = 0.0,
) -> dict[str, Any]:
    """Append exactly one entry to content/<profile>/costs.jsonl for a provider call."""
    _safe_segment(profile, "profile")

    class _ConfigAdapter:
        def __init__(self, root: Path) -> None:
            self.content_root = root

    ledgers = Ledgers(_ConfigAdapter(content_root), profile)
    record: dict[str, Any] = {
        "run_id": run_id,
        "shot_index": shot_index,
        "provider": provider,
        "credits": credits,
        "units": credits,
        "unit_kind": "credits",
        "usd_estimate": usd_estimate,
        "tool": f"{provider}_video",
        "op": "render_shot",
    }
    if timestamp:
        record["ts"] = timestamp

    return ledgers.append_cost(record)


def evaluate_preflight_spend(
    profile: str,
    preset_key: str,
    run_id: str,
    next_call_credits: int,
    *,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
    ceiling_override: int | None = None,
) -> None:
    """Preflight check: refuse before provider call if cumulative spend exceeds ceiling."""
    c_root = resolve_content_root() if content_root is None else Path(content_root)
    p_root = resolve_profiles_root() if profiles_root is None else Path(profiles_root)

    ceiling = ceiling_override
    if ceiling is None:
        # Imported here, not at module scope: `gtm_core/video_*` is a withheld mechanic
        # (`[carve].exclude_mechanics` in gtm_core/gating.toml), so a module-scope import makes
        # this whole module — the run-spend ceiling and the node-budget floor with it —
        # unimportable in the public cut. Only this branch needs a preset, and only a caller
        # that omits `ceiling_override` reaches it.
        try:
            from .video_presets import load_presets
        except ModuleNotFoundError as exc:
            if exc.name and not exc.name.startswith("gtm_core.video_presets"):
                raise
            raise SpendCeilingExceeded(
                "Cannot verify spend ceiling: gtm_core.video_presets is absent in this build "
                "and no explicit ceiling_override was supplied (fail-closed)."
            ) from exc
        else:
            presets = load_presets(profile, profiles_root=p_root)
            preset = presets.get(preset_key)
            ceiling = preset.max_spend_credits if preset else 50

    current_spend = get_cumulative_run_spend(c_root, profile, run_id)
    check_spend_ceiling(current_spend, next_call_credits, ceiling)
