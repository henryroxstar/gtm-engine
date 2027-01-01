"""Structured machine-readable run summary for prospecting.

Produces a run_summary.json artifact alongside markdown reports, allowing
the backend, control plane, or client app to inspect run metrics without scraping markdown.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gtm_core import run_scope
from gtm_core.paths import resolve_content_root
from gtm_core.prospect_paths import (
    run_state_json,
    run_summary_json,
)
from gtm_core.run_state import load_run_state


@dataclass
class RunSummary:
    """Structured summary of a prospect run."""

    run_id: str
    profile: str
    mode: str = "full"
    started_at: str = ""
    completed_at: str | None = None

    # Pipeline counts
    accounts_discovered: int = 0
    accounts_gated: int = 0
    accounts_dropped: int = 0
    accounts_enriched: int = 0
    accounts_ready: int = 0
    accounts_generic: int = 0
    accounts_held: int = 0
    hold_reasons: dict[str, int] = field(default_factory=dict)
    #: Where the counts came from: "run_state" (this run's own stage metrics) or "ledger" (read from
    #: prospects/latest.json, which is CUMULATIVE across runs: for a first run it is that run's count).
    counts_source: str = "run_state"

    # Costs
    cost_breakdown: dict[str, float] = field(default_factory=dict)
    total_cost_usd: float = 0.0
    #: "run": only rows stamped with THIS run's id. "profile_total": no row names a run (single-tenant
    #: paths), so the figure is the profile's whole logged spend. A summary written before this field
    #: existed was always the cumulative one, hence the loader's default below.
    cost_scope: str = "profile_total"
    #: Whether the counted rows include model usage. On a tenant run they do not: model usage is metered
    #: into the workspace ledger (GET /v1/ledger/usage) by the run's usage sink, not into costs.jsonl.
    cost_includes_model: bool = False

    # Connector status
    connectors: dict[str, str] = field(default_factory=dict)

    # Errors & warnings
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # Durations in seconds
    stage_durations: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunSummary:
        return cls(
            run_id=str(data.get("run_id", "")),
            profile=str(data.get("profile", "")),
            mode=str(data.get("mode", "full")),
            started_at=str(data.get("started_at", "")),
            completed_at=data.get("completed_at"),
            accounts_discovered=int(data.get("accounts_discovered", 0)),
            accounts_gated=int(data.get("accounts_gated", 0)),
            accounts_dropped=int(data.get("accounts_dropped", 0)),
            accounts_enriched=int(data.get("accounts_enriched", 0)),
            accounts_ready=int(data.get("accounts_ready", 0)),
            accounts_generic=int(data.get("accounts_generic", 0)),
            accounts_held=int(data.get("accounts_held", 0)),
            hold_reasons=dict(data.get("hold_reasons", {})),
            counts_source=str(data.get("counts_source", "run_state")),
            cost_breakdown=data.get("cost_breakdown", {}),
            total_cost_usd=float(data.get("total_cost_usd", 0.0)),
            cost_scope=str(data.get("cost_scope", "profile_total")),
            cost_includes_model=bool(data.get("cost_includes_model", False)),
            connectors=data.get("connectors", {}),
            errors=data.get("errors", []),
            warnings=data.get("warnings", []),
            stage_durations=data.get("stage_durations", {}),
        )


def _parse_iso(iso_str: str | None) -> datetime | None:
    if not iso_str:
        return None
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except ValueError:
        return None


def _ledger_counts(profile: str, root: Path, errors: list[str]) -> dict[str, Any] | None:
    """Pipeline counts read from the cumulative account ledger, or None when it has no accounts.

    discovered = every account in the ledger; ready = contact resolved and not held;
    dropped = disqualified or verdict drop; enriched = a contact lookup was made (resolved or defective);
    held = non-ready accounts; hold_reasons = categorised hold/suppression reasons.
    """
    from gtm_core.account_exclusion_keys import account_hold_reason
    from gtm_core.prospects_state import load_latest

    try:
        items = load_latest(profile, root).get("items", [])
    except (OSError, ValueError) as exc:
        errors.append(f"ledger: {exc}")
        return None
    valid_items = [i for i in items if isinstance(i, dict)]
    if not valid_items:
        return None

    ready_count = 0
    dropped_count = 0
    enriched_count = 0
    hold_reasons: dict[str, int] = {}

    for item in valid_items:
        status = str(item.get("status") or "").strip().lower()
        hold = account_hold_reason(item)

        if status in ("contact-resolved", "contact-defective"):
            enriched_count += 1

        if status == "disqualified" or hold == "drop":
            dropped_count += 1

        if status == "contact-resolved" and hold is None:
            ready_count += 1
        else:
            if status == "contact-defective":
                reason = "no_valid_email"
            elif status == "disqualified" or hold == "drop":
                reason = "out_of_icp"
            elif status == "do-not-contact":
                reason = "dnc_match"
            elif status == "closed-lost":
                reason = "closed_lost"
            elif status in (
                "replied",
                "meeting",
                "engaged",
                "in-conversation",
                "customer",
                "partner",
            ):
                reason = "already_engaged"
            elif hold == "outside-market":
                reason = "outside_market"
            elif hold == "needs-research":
                reason = "needs_research"
            elif status == "new":
                reason = "pending_enrichment"
            else:
                reason = status.replace("-", "_") if status else "unknown"

            hold_reasons[reason] = hold_reasons.get(reason, 0) + 1

    held_count = len(valid_items) - ready_count

    return {
        "accounts_discovered": len(valid_items),
        "accounts_gated": 0,
        "accounts_dropped": dropped_count,
        "accounts_enriched": enriched_count,
        "accounts_ready": ready_count,
        "accounts_generic": 0,
        "accounts_held": held_count,
        "hold_reasons": hold_reasons,
    }


def _counts_or_ledger(
    counts: dict[str, Any], profile: str, root: Path, errors: list[str]
) -> tuple[dict[str, Any], str]:
    """The stage-metric counts when any stage reported some, else the ledger's (and which it was).

    Nothing in the prospect skill writes run_state metrics, so without the fallback a run that found
    accounts summarised as "0 found" (client issue #415).
    """
    if any(
        v
        for k, v in counts.items()
        if k != "hold_reasons" and isinstance(v, (int, float)) and v > 0
    ):
        if "accounts_held" not in counts or counts["accounts_held"] == 0:
            counts["accounts_held"] = max(
                0, counts.get("accounts_discovered", 0) - counts.get("accounts_ready", 0)
            )
        if "hold_reasons" not in counts or not counts["hold_reasons"]:
            hr: dict[str, int] = {}
            if counts.get("accounts_dropped", 0) > 0:
                hr["out_of_icp"] = counts["accounts_dropped"]
            rem = counts["accounts_held"] - hr.get("out_of_icp", 0)
            if rem > 0:
                hr["pending_enrichment"] = rem
            counts["hold_reasons"] = hr
        return counts, "run_state"
    ledger = _ledger_counts(profile, root, errors)
    return (ledger, "ledger") if ledger is not None else (counts, "run_state")


def _run_costs(
    profile: str, root: Path, run_id: str | None
) -> tuple[dict[str, float], float, str, bool]:
    """(breakdown by source, total, scope, includes_model) from the profile's costs.jsonl.

    Each metered row is stamped with the run it belongs to (``GTM_RUN_ID``, gtm_core/ledgers.py), so a
    run's spend is the rows that name it. When NO row names a run (the single-tenant paths do not stamp
    one) there is nothing to filter on, and the figure is the profile's whole logged spend, labelled so.
    """
    costs_file = root / profile / "costs.jsonl"
    if not costs_file.exists():
        costs_file = root / profile / "prospects" / "costs.jsonl"
    rows: list[dict] = []
    try:
        with costs_file.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict):
                    rows.append(rec)
    except OSError:
        return {}, 0.0, "profile_total", False
    stamped = any(r.get("run_id") for r in rows)
    scope = "run" if (run_id and stamped) else "profile_total"
    if scope == "run":
        rows = [r for r in rows if r.get("run_id") == run_id]
    breakdown: dict[str, float] = {}
    total = 0.0
    includes_model = False
    for rec in rows:
        try:
            cost_usd = float(rec["cost_usd"]) if rec.get("cost_usd") is not None else 0.0
        except (TypeError, ValueError):
            continue
        source = str(rec.get("source") or rec.get("tool") or "other")
        breakdown[source] = round(breakdown.get(source, 0.0) + cost_usd, 4)
        total += cost_usd
        includes_model = includes_model or source == "brain"
    return breakdown, total, scope, includes_model


def build_run_summary(
    profile: str,
    run_id: str | None = None,
    content_root: Path | None = None,
    product: str | None = None,
) -> RunSummary:
    """Construct a RunSummary by aggregating state and cost files.

    ``product`` picks the run state: a second product reads its own ``run_state.<slug>.json``, the
    default product the legacy ``run_state.json``. On a company with a second product, ``None``
    raises ``ProductRequired`` rather than summarising the default product's run by accident.
    Costs are the profile's, not the product's: ``costs.jsonl`` carries no product.
    """
    root = content_root if content_root is not None else resolve_content_root()
    state_path = run_state_json(profile, root, run_scope.require(profile, product).state_slug)
    state = load_run_state(state_path)

    effective_run_id = run_id or os.environ.get("GTM_RUN_ID")
    active_id = effective_run_id or (state.run_id if state else "unknown-run")
    mode = state.mode if state else "full"
    started_at = state.started_at if state else datetime.now(UTC).isoformat()
    completed_at = state.completed_at if state else None

    # Pipeline counts
    counts: dict[str, Any] = {
        "accounts_discovered": 0,
        "accounts_gated": 0,
        "accounts_dropped": 0,
        "accounts_enriched": 0,
        "accounts_ready": 0,
        "accounts_generic": 0,
        "accounts_held": 0,
        "hold_reasons": {},
    }
    connectors: dict[str, str] = {}
    errors: list[str] = []
    stage_durations: dict[str, float] = {}

    if state:
        for stage_name, stage in state.stages.items():
            if stage.error:
                errors.append(f"{stage_name}: {stage.error}")

            # Compute duration if timestamps present
            t_start = _parse_iso(stage.started_at)
            t_end = _parse_iso(stage.completed_at)
            if t_start and t_end:
                stage_durations[stage_name] = max(0.0, (t_end - t_start).total_seconds())

            # Aggregate metrics
            m = stage.metrics
            if "connectors" in m and isinstance(m["connectors"], dict):
                connectors.update(m["connectors"])
            for key in (
                "accounts_discovered",
                "accounts_gated",
                "accounts_dropped",
                "accounts_enriched",
                "accounts_ready",
                "accounts_generic",
                "accounts_held",
            ):
                if key in m and isinstance(m[key], (int, float)):
                    counts[key] = int(m[key])
            if "hold_reasons" in m and isinstance(m["hold_reasons"], dict):
                counts["hold_reasons"].update(m["hold_reasons"])

    counts, counts_source = _counts_or_ledger(counts, profile, root, errors)

    cost_breakdown, total_cost, cost_scope, includes_model = _run_costs(
        profile, root, effective_run_id
    )

    return RunSummary(
        run_id=active_id,
        profile=profile,
        mode=mode,
        started_at=started_at,
        completed_at=completed_at,
        accounts_discovered=counts["accounts_discovered"],
        accounts_gated=counts["accounts_gated"],
        accounts_dropped=counts["accounts_dropped"],
        accounts_enriched=counts["accounts_enriched"],
        accounts_ready=counts["accounts_ready"],
        accounts_generic=counts["accounts_generic"],
        accounts_held=counts.get("accounts_held", 0),
        hold_reasons=counts.get("hold_reasons", {}),
        counts_source=counts_source,
        cost_breakdown=cost_breakdown,
        total_cost_usd=round(total_cost, 4),
        cost_scope=cost_scope,
        cost_includes_model=includes_model,
        connectors=connectors,
        errors=errors,
        warnings=[],
        stage_durations=stage_durations,
    )


def save_run_summary(summary: RunSummary, path: Path) -> None:
    """Atomically write the RunSummary to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(summary.to_dict(), indent=2, ensure_ascii=False)

    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix="run_summary_",
        suffix=".tmp",
        delete=False,
        encoding="utf-8",
    ) as tf:
        tf.write(payload)
        tf.flush()
        os.fsync(tf.fileno())
        tmp_name = tf.name

    os.replace(tmp_name, path)


def load_run_summary(path: Path) -> RunSummary | None:
    """Load RunSummary from path, returning None if missing or corrupt."""
    if not path.exists():
        return None
    try:
        content = path.read_text(encoding="utf-8")
        data = json.loads(content)
        return RunSummary.from_dict(data)
    except (json.JSONDecodeError, OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    """CLI to generate and inspect run_summary.json."""
    parser = argparse.ArgumentParser(
        prog="gtm_core.run_summary",
        description="Generate machine-readable prospect run summary.",
    )
    parser.add_argument("--profile", required=True, help="Tenant profile name")
    parser.add_argument("--run-id", default=None, help="Optional run ID")
    parser.add_argument(
        "--product",
        default=None,
        help="Product whose run state to summarise (required when the company has a second product)",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Save run_summary.json in the profile prospects directory",
    )
    args = parser.parse_args(argv)

    cli_run_id = args.run_id or os.environ.get("GTM_RUN_ID")
    try:
        summary = build_run_summary(args.profile, run_id=cli_run_id, product=args.product)
    except run_scope.ScopeError as exc:
        # A refusal a person can act on, not a traceback: the message names the products to pick.
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    out_json = json.dumps(summary.to_dict(), indent=2)

    if args.save:
        dest = run_summary_json(args.profile)
        save_run_summary(summary, dest)
        print(f"Saved run summary to {dest}")
    else:
        print(out_json)

    return 0


if __name__ == "__main__":
    sys.exit(main())
