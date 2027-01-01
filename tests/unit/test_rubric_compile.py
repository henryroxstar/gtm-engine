"""Unit tests for offline declarative rubric compiler and contamination firewall (PRD-074).

Tests:
1. Strict 60/20/20 Train/Dev/Sealed Holdout split with zero contamination.
2. Refusal with InsufficientCalibrationDataError if N < 40 or minority class < 20%.
3. Upfront USD cost preflight calculation and --dry-run zero-spend flag.
4. Pareto constraint enforcement: reject any candidate with Delta TPR < -0.05.
5. Candidate rubric output formatted as TOML written strictly to content/<profile>/knowledge-staging/.
6. Zero writes to profiles/ (tenant boundary).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from gtm_core.rubric_compile import (
    CandidateMetrics,
    DataSplit,
    HoldoutContaminationError,
    InsufficientCalibrationDataError,
    check_pareto_constraint,
    estimate_compilation_cost,
    format_rubric_toml,
    generate_rubric_diff,
    partition_eval_data,
    stage_rubric,
)


def _generate_synthetic_samples(n: int, pos_ratio: float = 0.5) -> list[dict]:
    """Generate n synthetic labeled email evaluation samples."""
    samples = []
    num_pos = int(n * pos_ratio)
    for i in range(n):
        send_it = i < num_pos
        samples.append(
            {
                "row_id": f"row_{i:03d}",
                "sha256": f"hash_{i:03d}" * 4,
                "send_it": send_it,
                "body": f"Subject: Synthetic email {i}\nBody content {i}",
                "lane": "personalised",
            }
        )
    return samples


def test_partition_eval_data_success():
    """Verify 60/20/20 partitioning with 40 samples."""
    samples = _generate_synthetic_samples(40, pos_ratio=0.5)
    split = partition_eval_data(samples)
    assert isinstance(split, DataSplit)
    assert len(split.train) == 24
    assert len(split.dev) == 8
    assert len(split.holdout) == 8

    # Check zero overlap across partitions
    train_ids = {s["row_id"] for s in split.train}
    dev_ids = {s["row_id"] for s in split.dev}
    holdout_ids = {s["row_id"] for s in split.holdout}

    assert train_ids.isdisjoint(dev_ids)
    assert train_ids.isdisjoint(holdout_ids)
    assert dev_ids.isdisjoint(holdout_ids)


def test_partition_eval_data_insufficient_samples_raises():
    """Verify refusal if total labeled samples < 40."""
    samples = _generate_synthetic_samples(39, pos_ratio=0.5)
    with pytest.raises(InsufficientCalibrationDataError, match="< 40"):
        partition_eval_data(samples)


def test_partition_eval_data_class_imbalance_raises():
    """Verify refusal if minority class ratio < 0.20."""
    # 50 samples with only 5 positives -> 10% minority ratio (< 20%)
    samples = _generate_synthetic_samples(50, pos_ratio=0.10)
    with pytest.raises(InsufficientCalibrationDataError, match="minority class ratio"):
        partition_eval_data(samples)


def test_partition_eval_data_holdout_contamination_raises():
    """Verify HoldoutContaminationError if sealed holdout hash is found in candidate pool."""
    samples = _generate_synthetic_samples(40, pos_ratio=0.5)
    sealed_hashes = {samples[0]["sha256"]}
    with pytest.raises(HoldoutContaminationError, match="Holdout sample detected"):
        partition_eval_data(samples, holdout_hashes=sealed_hashes)


def test_estimate_compilation_cost():
    """Verify upfront cost preflight calculation."""
    cost_info = estimate_compilation_cost(iterations=15, dev_size=8)
    assert cost_info["total_calls"] == 120
    assert cost_info["input_tokens"] > 0
    assert cost_info["output_tokens"] > 0
    assert cost_info["estimated_cost_usd"] > 0.0
    assert cost_info["model"] == "claude-haiku-5-5"


def test_pareto_constraint():
    """Verify Pareto constraint: candidate rejected if Delta TPR < -0.05."""
    baseline_tpr = 0.90
    # Candidate TPR drops by 0.06 -> Delta TPR = -0.06 < -0.05 -> Reject
    assert not check_pareto_constraint(candidate_tpr=0.84, baseline_tpr=baseline_tpr)

    # Candidate TPR drops by 0.04 -> Delta TPR = -0.04 >= -0.05 -> Accept
    assert check_pareto_constraint(candidate_tpr=0.86, baseline_tpr=baseline_tpr)

    # Candidate TPR improves -> Accept
    assert check_pareto_constraint(candidate_tpr=0.95, baseline_tpr=baseline_tpr)


def test_format_rubric_toml_and_staging(tmp_path: Path):
    """Verify TOML generation and staging strictly under content/<profile>/knowledge-staging/."""
    baseline_metrics = CandidateMetrics(
        kappa=0.55, tpr=0.90, tnr=0.80, accuracy=0.85, avg_token_length=120
    )
    best_metrics = CandidateMetrics(
        kappa=0.72, tpr=0.92, tnr=0.85, accuracy=0.90, avg_token_length=110
    )

    criteria = [
        {"name": "fact_earns_its_place", "description": "Opening fact directly supports premise."},
        {"name": "frame_fits_seat", "description": "Tone and role match recipient seniority."},
    ]
    exemplars = [
        {
            "id": "ex_01",
            "body": "Hi Jane, noticed your team launched X...",
            "send_it": "true",
            "reasoning": "Clear relevance and tight hook.",
        }
    ]

    toml_str = format_rubric_toml(
        role="judge",
        profile="acme",
        baseline=baseline_metrics,
        candidate=best_metrics,
        system_prompt="You are reviewing cold outreach emails...",
        criteria=criteria,
        exemplars=exemplars,
    )

    # Validate parsing
    parsed = tomllib.loads(toml_str)
    assert parsed["meta"]["role"] == "judge"
    assert parsed["meta"]["profile"] == "acme"
    assert parsed["meta"]["candidate_kappa"] == 0.72
    assert len(parsed["criteria"]) == 2
    assert len(parsed["exemplars"]) == 1

    # Stage rubric
    staged_path = stage_rubric("acme", "judge", toml_str, content_root=tmp_path)
    assert staged_path == tmp_path / "acme" / "knowledge-staging" / "judge_rubric.toml"
    assert staged_path.is_file()
    assert staged_path.read_text(encoding="utf-8") == toml_str

    # Invariant: zero writes to profiles/
    assert not (tmp_path / "profiles").exists()


def test_generate_rubric_diff():
    """Verify unified diff generation between baseline and candidate rubrics."""
    baseline = "[meta]\nkappa = 0.50\n"
    candidate = "[meta]\nkappa = 0.70\n"
    diff = generate_rubric_diff(baseline, candidate)
    assert "-kappa = 0.50" in diff
    assert "+kappa = 0.70" in diff
