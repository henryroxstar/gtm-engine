"""PRD-100 HC-T12 (HC-R4.1): static-analysis CI gates must be blocking (no continue-on-error)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "static-analysis.yml"
BLOCKING_JOBS = ("ruff", "tach", "squawk", "pyright", "bandit")


@pytest.mark.parametrize("job_id", BLOCKING_JOBS)
def test_static_analysis_gate_is_blocking(job_id: str) -> None:
    if not WORKFLOW.exists():
        pytest.skip("static-analysis.yml not present in OSS carve")
    if job_id == "squawk" and not (REPO / "backend" / "schema").is_dir():
        pytest.skip("squawk checks backend/schema migrations (private tree only)")
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = wf.get("jobs") or {}
    assert job_id in jobs, f"Missing expected static-analysis job {job_id!r}"
    job = jobs[job_id]
    assert job.get("continue-on-error") in (None, False), (
        f"Job {job_id!r} in static-analysis.yml has continue-on-error={job.get('continue-on-error')!r}"
    )
    for step in job.get("steps") or []:
        assert step.get("continue-on-error") in (None, False), (
            f"Step {step.get('name')!r} in job {job_id!r} has continue-on-error={step.get('continue-on-error')!r}"
        )
