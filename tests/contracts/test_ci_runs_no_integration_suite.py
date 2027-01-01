"""CI runs no integration suite EXCEPT the PRD-101 live-http-e2e lane (PI-R5.2, 2026-11-23).

The live HTTP suite, the two-worker queue test and the Docker launcher test used to be jobs in
``ci.yml``. Two days of reds, 30-45-minute runs and a blocked ``dev`` came from them, so they were taken
out and run on the operator's machine (operator decision, 2026-11-07). PRD-101 PI-R5.2 reverses that
decision for ONE lane: the ``local_fake`` HTTP e2e suite, hermetic and zero-skip-gated, is back as the
``live-http-e2e`` job on PRs into main, workflow_dispatch and nightly. This pins the narrowed decision:
any OTHER job that brings up a compose stack, runs the live-suite runner or talks to a live base URL
fails here, so a second integration lane cannot come back in unnoticed. The live-DB tenant-isolation
tier (a Postgres service container, required on ``main``) is deliberately allowed; it is not a stack.
The exempt job's own shape (triggers, fake-run env, zero-skip guard) is pinned by
``tests/contracts/test_ci_e2e_and_trivy_blocking.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"

#: what an integration job needs and a unit/contract job never does
FORBIDDEN = (
    "docker compose",
    "docker-compose",
    "run_live_stack_tests",
    "GTM_LIVE_BASE_URL",
    "GTM_LIVE_COMPOSE_PROJECT",
    "e2e_harness",
)

#: The one lane PRD-101 PI-R5.2 readmitted. Named, not a prefix or a wildcard, so the exemption
#: cannot widen silently.
EXEMPT_JOB = "live-http-e2e"


def test_no_job_in_ci_starts_a_stack_or_runs_the_live_suite():
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    offenders = {
        name: sorted(token for token in FORBIDDEN if token in yaml.safe_dump(job))
        for name, job in jobs.items()
        if name != EXEMPT_JOB
    }
    offenders = {name: tokens for name, tokens in offenders.items() if tokens}
    assert not offenders, (
        f"ci.yml jobs that run integration tests outside the {EXEMPT_JOB} lane: {offenders}. "
        "They are started by hand, locally (scripts/run_live_stack_tests.sh)."
    )


def test_the_exempt_lane_exists():
    """The exemption is not vacuous: the readmitted job must actually be in ci.yml."""
    if not (Path(__file__).resolve().parents[2] / "backend").is_dir():
        pytest.skip("hosted backend live-http-e2e lane is carved out in OSS")
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    assert EXEMPT_JOB in jobs, f"PRD-101 PI-R5.2 requires the {EXEMPT_JOB} job in ci.yml"


def test_the_guard_would_catch_a_stack_job():
    """The check above is not vacuous: a job with a forbidden token is reported."""
    import yaml as _yaml

    sample = _yaml.safe_load(
        "jobs:\n  live:\n    steps:\n      - run: docker compose up -d --build\n  unit:\n    steps:\n      - run: pytest tests/unit\n"
    )["jobs"]
    hit = {n: [t for t in FORBIDDEN if t in _yaml.safe_dump(j)] for n, j in sample.items()}
    assert hit["live"] == ["docker compose"] and hit["unit"] == []
