"""Tests for gtm_core.run_summary (machine-readable structured run summary)."""

from __future__ import annotations

from pathlib import Path

from gtm_core.run_state import RunState, save_run_state
from gtm_core.run_summary import (
    RunSummary,
    build_run_summary,
    load_run_summary,
    save_run_summary,
)


def test_build_run_summary_from_state_and_ledgers(tmp_path: Path) -> None:
    profile = "test-tenant"
    run_id = "run-20260918-test"

    prospects_dir = tmp_path / profile / "prospects"
    prospects_dir.mkdir(parents=True, exist_ok=True)

    # 1. Create run_state.json
    state = RunState.new(profile=profile, mode="full", run_id=run_id)
    state.start_stage("init")
    state.complete_stage("init", metrics={"connectors": {"vibe": "ok", "rocketreach": "ok"}})
    state.start_stage("discovery")
    state.complete_stage("discovery", metrics={"accounts_discovered": 20, "cost_usd": 1.5})
    state.start_stage("gate_score")
    state.complete_stage("gate_score", metrics={"accounts_gated": 15, "accounts_dropped": 5})
    state.start_stage("enrichment")
    state.complete_stage("enrichment", metrics={"accounts_enriched": 12, "cost_usd": 3.0})
    state.start_stage("output")
    state.complete_stage("output", metrics={"accounts_ready": 10, "accounts_generic": 2})

    state_path = prospects_dir / "run_state.json"
    save_run_state(state, state_path)

    # 2. Create costs.jsonl
    costs_jsonl = tmp_path / profile / "costs.jsonl"
    costs_jsonl.write_text(
        '{"ts": "2026-09-18T00:00:00Z", "source": "vibe", "cost_usd": 1.50}\n'
        '{"ts": "2026-09-18T00:05:00Z", "source": "rocketreach", "cost_usd": 3.00}\n',
        encoding="utf-8",
    )

    # 3. Build summary
    summary = build_run_summary(profile, content_root=tmp_path)

    assert summary.profile == profile
    assert summary.run_id == run_id
    assert summary.mode == "full"
    assert summary.accounts_discovered == 20
    assert summary.accounts_gated == 15
    assert summary.accounts_dropped == 5
    assert summary.accounts_enriched == 12
    assert summary.accounts_ready == 10
    assert summary.accounts_generic == 2
    assert summary.connectors == {"vibe": "ok", "rocketreach": "ok"}
    assert summary.total_cost_usd == 4.50
    assert summary.cost_breakdown["vibe"] == 1.50
    assert summary.cost_breakdown["rocketreach"] == 3.00


def test_save_and_load_run_summary(tmp_path: Path) -> None:
    profile = "test-tenant"
    summary = RunSummary(
        run_id="run-xyz",
        profile=profile,
        mode="bulk",
        started_at="2026-09-18T00:00:00Z",
        completed_at="2026-09-18T00:10:00Z",
        accounts_discovered=50,
        accounts_gated=40,
        accounts_dropped=10,
        accounts_enriched=35,
        accounts_ready=30,
        accounts_generic=5,
        cost_breakdown={"vibe": 5.0, "apollo": 2.0},
        total_cost_usd=7.0,
        connectors={"vibe": "ok", "apollo": "ok"},
        errors=[],
        warnings=["generic lane share at 14%"],
        stage_durations={"discovery": 120.0, "enrichment": 240.0},
    )

    dest_file = tmp_path / "run_summary.json"
    save_run_summary(summary, dest_file)
    assert dest_file.exists()

    loaded = load_run_summary(dest_file)
    assert loaded is not None
    assert loaded.run_id == "run-xyz"
    assert loaded.accounts_discovered == 50
    assert loaded.total_cost_usd == 7.0
    assert loaded.warnings == ["generic lane share at 14%"]


def test_summary_graceful_on_missing_state(tmp_path: Path) -> None:
    # When no run_state.json exists, build_run_summary still returns a valid default summary
    summary = build_run_summary("empty-profile", content_root=tmp_path)
    assert summary.profile == "empty-profile"
    assert summary.accounts_discovered == 0
    assert summary.total_cost_usd == 0.0


def test_summary_handles_null_cost_usd(tmp_path: Path) -> None:
    profile = "test-tenant"
    costs_jsonl = tmp_path / profile / "costs.jsonl"
    costs_jsonl.parent.mkdir(parents=True, exist_ok=True)
    costs_jsonl.write_text(
        '{"ts": "2026-09-18T00:00:00Z", "tool": "firecrawl", "cost_usd": null}\n'
        '{"ts": "2026-09-18T00:01:00Z", "tool": "vibe", "cost_usd": 2.5}\n',
        encoding="utf-8",
    )
    summary = build_run_summary(profile, content_root=tmp_path)
    assert summary.total_cost_usd == 2.5
    assert summary.cost_breakdown["firecrawl"] == 0.0
    assert summary.cost_breakdown["vibe"] == 2.5


def test_a_run_with_no_stage_metrics_reports_the_ledger_not_zero(tmp_path: Path) -> None:
    """Nothing in the prospect skill writes run_state metrics, so without this a run that found
    accounts summarised as "0 found" (client issue #415)."""
    import json

    profile = "acme"
    prospects = tmp_path / profile / "prospects"
    prospects.mkdir(parents=True)
    statuses = ["contact-resolved"] * 4 + ["contact-defective"] * 2 + ["disqualified"] + ["new"] * 3
    items = [{"company": f"Acme {i}", "status": s} for i, s in enumerate(statuses)]
    (prospects / "latest.json").write_text(json.dumps({"items": items}), encoding="utf-8")

    summary = build_run_summary(profile, run_id="r1", content_root=tmp_path)

    assert summary.counts_source == "ledger"
    assert summary.accounts_discovered == 10
    assert summary.accounts_ready == 4
    assert summary.accounts_enriched == 6
    assert summary.accounts_dropped == 1


def test_stage_metrics_still_win_over_the_ledger(tmp_path: Path) -> None:
    import json

    profile = "acme"
    prospects = tmp_path / profile / "prospects"
    prospects.mkdir(parents=True)
    (prospects / "latest.json").write_text(
        json.dumps({"items": [{"status": "new"}] * 50}), encoding="utf-8"
    )
    state = RunState.new(profile=profile, mode="full", run_id="r2")
    state.start_stage("discovery")
    state.complete_stage("discovery", metrics={"accounts_discovered": 7})
    save_run_state(state, prospects / "run_state.json")

    summary = build_run_summary(profile, content_root=tmp_path)

    assert summary.counts_source == "run_state"
    assert summary.accounts_discovered == 7


def test_an_empty_or_missing_ledger_leaves_the_counts_at_zero(tmp_path: Path) -> None:
    summary = build_run_summary("acme", run_id="r3", content_root=tmp_path)
    assert (summary.accounts_discovered, summary.counts_source) == (0, "run_state")


def _costs(tmp_path: Path, profile: str, rows: list[dict]) -> None:
    import json

    (tmp_path / profile).mkdir(parents=True, exist_ok=True)
    (tmp_path / profile / "costs.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )


def test_the_cost_is_this_runs_not_the_profiles_whole_history(tmp_path: Path) -> None:
    """Each metered row names its run (GTM_RUN_ID, gtm_core/ledgers.py). The summary summed the whole file, so
    a second run reported the first run's spend too (client issue #415)."""
    _costs(
        tmp_path,
        "acme",
        [
            {"run_id": "run-1", "source": "rocketreach", "cost_usd": 4.0},
            {"run_id": "run-2", "source": "rocketreach", "cost_usd": 1.5},
            {"run_id": "run-2", "source": "vibe", "cost_usd": 0.5},
        ],
    )
    summary = build_run_summary("acme", run_id="run-2", content_root=tmp_path)
    assert summary.cost_scope == "run"
    assert summary.total_cost_usd == 2.0
    assert summary.cost_breakdown == {"rocketreach": 1.5, "vibe": 0.5}
    assert (
        summary.cost_includes_model is False
    )  # a tenant run meters model usage into the workspace ledger


def test_with_no_run_stamped_rows_the_figure_is_labelled_as_the_profiles_total(
    tmp_path: Path,
) -> None:
    _costs(
        tmp_path,
        "acme",
        [{"source": "brain", "cost_usd": 3.0}, {"source": "vibe", "cost_usd": 1.0}],
    )
    summary = build_run_summary("acme", run_id="run-9", content_root=tmp_path)
    assert (summary.cost_scope, summary.total_cost_usd) == ("profile_total", 4.0)
    assert summary.cost_includes_model is True  # single-tenant: the brain rows are in this file


def test_a_run_with_no_rows_of_its_own_reports_zero_not_another_runs_spend(tmp_path: Path) -> None:
    _costs(tmp_path, "acme", [{"run_id": "run-1", "source": "vibe", "cost_usd": 9.0}])
    summary = build_run_summary("acme", run_id="run-2", content_root=tmp_path)
    assert (summary.cost_scope, summary.total_cost_usd) == ("run", 0.0)


def test_a_summary_written_before_the_scope_field_reads_as_cumulative() -> None:
    old = RunSummary.from_dict({"run_id": "r", "profile": "acme", "total_cost_usd": 7.0})
    assert (old.cost_scope, old.cost_includes_model) == ("profile_total", False)
    assert old.accounts_held == 0
    assert old.hold_reasons == {}


def test_gtm_run_id_env_var_is_used_when_run_id_argument_is_none(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("GTM_RUN_ID", "run-env-123")
    _costs(
        tmp_path,
        "acme",
        [
            {"run_id": "run-env-123", "source": "vibe", "cost_usd": 1.25},
            {"run_id": "other-run", "source": "vibe", "cost_usd": 5.0},
        ],
    )
    summary = build_run_summary("acme", content_root=tmp_path)
    assert summary.run_id == "run-env-123"
    assert summary.cost_scope == "run"
    assert summary.total_cost_usd == 1.25
    assert summary.cost_breakdown == {"vibe": 1.25}


def test_structured_hold_reasons_and_conservation(tmp_path: Path) -> None:
    import json

    profile = "acme"
    prospects = tmp_path / profile / "prospects"
    prospects.mkdir(parents=True)

    items = [
        {"company": "Ready Corp 1", "status": "contact-resolved"},
        {"company": "Ready Corp 2", "status": "contact-resolved"},
        {"company": "Defective Corp", "status": "contact-defective"},
        {"company": "Disqualified Corp", "status": "disqualified"},
        {"company": "DNC Corp", "status": "do-not-contact"},
        {"company": "Closed Lost Corp", "status": "closed-lost"},
        {"company": "Engaged Corp", "status": "engaged"},
        {"company": "Dropped Corp", "status": "contact-resolved", "verdict": "drop"},
        {
            "company": "Outside Market Corp",
            "tier": "unscored",
            "score_missing_inputs": ["in_target_market"],
        },
        {
            "company": "Needs Research Corp",
            "tier": "unscored",
            "score_missing_input": "agent_evidence",
        },
        {"company": "New Corp", "status": "new"},
    ]
    (prospects / "latest.json").write_text(json.dumps({"items": items}), encoding="utf-8")

    summary = build_run_summary(profile, run_id="r-hold", content_root=tmp_path)

    assert summary.counts_source == "ledger"
    assert summary.accounts_discovered == len(items)
    # Only Ready Corp 1 and 2 are contact-resolved and not dropped
    assert summary.accounts_ready == 2
    assert summary.accounts_held == len(items) - 2  # 9 held
    assert summary.accounts_discovered == summary.accounts_ready + summary.accounts_held

    # Structured reasons breakdown
    expected_reasons = {
        "no_valid_email": 1,
        "out_of_icp": 2,  # Disqualified Corp + Dropped Corp
        "dnc_match": 1,
        "closed_lost": 1,
        "already_engaged": 1,
        "outside_market": 1,
        "needs_research": 1,
        "pending_enrichment": 1,
    }
    assert summary.hold_reasons == expected_reasons
    assert sum(summary.hold_reasons.values()) == summary.accounts_held

    # Roundtrip serialization
    as_dict = summary.to_dict()
    assert as_dict["accounts_held"] == 9
    assert as_dict["hold_reasons"] == expected_reasons

    restored = RunSummary.from_dict(as_dict)
    assert restored.accounts_held == 9
    assert restored.hold_reasons == expected_reasons
