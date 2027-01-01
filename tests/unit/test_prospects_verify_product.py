"""``prospects verify`` scans every product's run state, and stays product-free otherwise (S2).

A second product keeps its resume point in ``run_state.<slug>.json``. The staleness check read only
``run_state.json``, so a stage left ``running`` by a second product's dead run was never flagged.
The suppression and ledger checks need no product and must keep running on a multi-product
company, so ``verify`` gains no product argument.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
from pathlib import Path

import pytest

from gtm_core import prospects_verify as pv
from gtm_core.prospect_paths import latest_json, prospects_dir, run_state_json
from gtm_core.run_state import RunState, save_run_state

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "product_readers" / "one_product"


@pytest.fixture
def world(one_product_profiles, tmp_path):
    return one_product_profiles, tmp_path / "content"


def _dead_run(profile: str, stage: str = "signal_hunt") -> RunState:
    state = RunState.new(profile=profile)
    state.start_stage(stage)  # started, never completed: the run "died" here
    return state


def _write_latest(root: Path, profile: str, items: list[dict]) -> None:
    path = latest_json(profile, content_root=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kind": "prospects", "profile": profile, "items": items}))


def test_verify_flags_a_stale_stage_in_a_second_products_run_state(world):
    profiles, root = world
    save_run_state(_dead_run("realshape", "discovery"), run_state_json("realshape", root, "beta"))

    report = pv.verify("realshape", content_root=root, profiles_root=profiles)

    findings = report.findings["run-state staleness"]
    assert len(findings) == 1
    assert "discovery" in findings[0]
    assert "beta" in findings[0]  # the finding says whose run died
    assert not report.failed  # staleness alone is still not send-blocking


def test_verify_reports_each_products_stale_stage_and_unreadable_state(world):
    profiles, root = world
    save_run_state(_dead_run("realshape", "init"), run_state_json("realshape", root))
    save_run_state(_dead_run("realshape", "discovery"), run_state_json("realshape", root, "beta"))
    broken = run_state_json("realshape", root, "gamma")
    broken.write_text("{not valid json")

    report = pv.verify("realshape", content_root=root, profiles_root=profiles)

    findings = report.findings["run-state staleness"]
    assert len(findings) == 2
    # The default product's wording is exactly what it always was; only a second product is named.
    assert any(f.startswith("stale-stage: 'init' has been running since ") for f in findings)
    assert any(
        f.startswith("stale-stage: 'discovery' (product beta) has been running") for f in findings
    )
    assert report.unreadable == [f"unreadable: {broken}"]


def test_verify_ignores_files_that_are_not_a_products_run_state(world):
    profiles, root = world
    folder = prospects_dir("realshape", root)
    folder.mkdir(parents=True)
    payload = json.dumps(
        {
            "profile": "realshape",
            "run_id": "r",
            "stages": {"init": {"status": "running", "started_at": "2026-09-01T00:00:00+00:00"}},
        }
    )
    for name in ("run_state..json", "run_state.json.bak", "run_state_old.json", "run_summary.json"):
        (folder / name).write_text(payload)
    (folder / "run_state.beta.json").mkdir()  # a directory, not a state file

    report = pv.verify("realshape", content_root=root, profiles_root=profiles)

    assert report.findings.get("run-state staleness", []) == []
    assert report.unreadable == []


def test_verify_still_runs_suppression_checks_on_a_multi_product_profile(world):
    profiles, root = world
    _write_latest(
        root,
        "realshape",
        [
            {
                "account_id": "a-3",
                "company": "Fabrikam Example",
                "verdict": "drop",
                "email": "cy@fabrikam.example",
            }
        ],
    )
    save_run_state(_dead_run("realshape"), run_state_json("realshape", root, "beta"))

    report = pv.verify("realshape", content_root=root, profiles_root=profiles)

    assert any("unsuppressed-drop" in f for f in report.findings["ledger suppression"])
    assert report.failed  # a suppression gap is still send-blocking, product named or not
    assert report.findings["run-state staleness"]  # and the staleness scan ran alongside it


def test_one_product_output_is_byte_identical(tmp_path, one_product_profiles):
    """The golden was captured from the code BEFORE the all-run-states scan existed; a profile
    with one product has only ``run_state.json`` and must keep printing exactly those bytes."""
    root = tmp_path / "content"
    shutil.copytree(FIXTURE / "content_root", root)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = pv.main(
            [
                "--profile",
                "oneprod",
                "--content-root",
                str(root),
                "--profiles-root",
                str(one_product_profiles),
            ]
        )

    assert code == 1  # the golden's unsuppressed drop is send-blocking
    assert out.getvalue() == (FIXTURE / "golden_verify.txt").read_text(encoding="utf-8")

    # The rendered line only counts finding classes; the messages are where a wording change shows.
    report = pv.verify("oneprod", content_root=root, profiles_root=one_product_profiles)
    golden = json.loads((FIXTURE / "golden_verify_findings.json").read_text(encoding="utf-8"))
    assert {"findings": report.findings, "unreadable": report.unreadable} == golden
