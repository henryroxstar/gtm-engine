"""gtm_core.shots_coverage — a declared `production.vfx` needs a consumer at each stage (PRD-077 R2, T6).

plan / render: the declaration is well-formed. finish: `<dir>/shots-vfx/<id>-vfx.json` says the
composite RAN and names the recipes in declared order, or the finish manifest's `vfx` list does.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gtm_core import shots_coverage as sc
from gtm_core.render_manifest import FinishManifest

RECIPES = ["split_mask_clone", "fake_camera_zoom_110"]


def _doc(vfx: object | None = None) -> dict:
    vfx = (
        vfx
        if vfx is not None
        else [
            {"recipe": "split_mask_clone", "clone_plate_file": "takes/r.mp4"},
            {"recipe": "fake_camera_zoom_110", "end_scale": 1.10},
        ]
    )
    return {"shots": [{"id": "s01", "n": 1, "duration_s": 4, "production": {"vfx": vfx}}]}


def _sidecar(run_dir: Path, *, shot_id: str = "s01", mp4: bytes | None = b"mp4", **fields) -> None:
    """The evidence ``vfx-composite`` leaves: the sidecar AND the output it describes."""
    out = run_dir / "shots-vfx"
    out.mkdir(parents=True, exist_ok=True)
    body = {"shot_id": shot_id, "executed": True, "recipes": RECIPES, **fields}
    (out / f"{shot_id}-vfx.json").write_text(json.dumps(body), encoding="utf-8")
    if mp4 is not None:
        (out / f"{shot_id}-vfx.mp4").write_bytes(mp4)


def _vfx(report: sc.CoverageReport, bucket: str) -> list[sc.Finding]:
    return [f for f in getattr(report, bucket) if f.field == "production.vfx"]


def test_plan_and_render_check_only_that_the_declaration_is_well_formed(tmp_path):
    for stage in ("plan", "render"):
        report = sc.check_coverage(_doc(), run_dir=tmp_path, stage=stage)
        assert report.missing == ()
        assert _vfx(report, "ok")


def test_plan_refuses_a_malformed_declaration(tmp_path):
    bad = _doc({"recipe": "split_mask_clone", "clone_plate_file": "../escape.mp4"})
    report = sc.check_coverage(bad, run_dir=tmp_path, stage="plan")
    assert [f.shot_id for f in _vfx(report, "missing")] == ["s01"]


def test_finish_with_no_sidecar_and_no_manifest_is_missing(tmp_path):
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    missing = _vfx(report, "missing")
    assert [f.shot_id for f in missing] == ["s01"]
    assert "shots-vfx/s01-vfx.json" in missing[0].detail


def test_finish_with_recipes_in_the_wrong_order_is_missing(tmp_path):
    _sidecar(tmp_path, recipes=list(reversed(RECIPES)))
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert [f.shot_id for f in _vfx(report, "missing")] == ["s01"]


def test_finish_with_a_sidecar_that_did_not_execute_is_missing(tmp_path):
    _sidecar(tmp_path, executed=False)
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert _vfx(report, "missing")


def test_finish_with_a_matching_sidecar_is_ok(tmp_path):
    _sidecar(tmp_path)
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert _vfx(report, "missing") == []
    assert [f.shot_id for f in _vfx(report, "ok")] == ["s01"]


def test_finish_accepts_the_finish_manifest_instead_of_a_sidecar(tmp_path):
    manifest = {"vfx": [{"shot_id": "s01", "recipes": RECIPES}]}
    (tmp_path / "finish-9x16.json").write_text(json.dumps(manifest), encoding="utf-8")
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert _vfx(report, "missing") == []
    assert [f.shot_id for f in _vfx(report, "ok")] == ["s01"]


def test_a_manifest_row_with_other_recipes_does_not_count(tmp_path):
    manifest = {"vfx": [{"shot_id": "s01", "recipes": ["fake_camera_zoom_110"]}]}
    (tmp_path / "finish-9x16.json").write_text(json.dumps(manifest), encoding="utf-8")
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert _vfx(report, "missing")


def test_a_hand_written_sidecar_without_the_output_it_describes_is_not_evidence(tmp_path):
    _sidecar(tmp_path, mp4=None)
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert [f.shot_id for f in _vfx(report, "missing")] == ["s01"]


def test_an_empty_output_is_not_evidence(tmp_path):
    _sidecar(tmp_path, mp4=b"")
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert _vfx(report, "missing")


@pytest.mark.parametrize("sid", ["../evil/x", "a/b", "..", "a..b", "", ".hidden", "s 1", "x\\y"])
def test_an_unsafe_shot_id_is_never_executed_and_never_reads_outside_shots_vfx(tmp_path, sid):
    run = tmp_path / "run"
    (tmp_path / "evil").mkdir()
    (tmp_path / "evil" / "x-vfx.json").write_text(
        json.dumps({"executed": True, "recipes": RECIPES}), encoding="utf-8"
    )
    (tmp_path / "evil" / "x-vfx.mp4").write_bytes(b"mp4")
    (run / "shots-vfx").mkdir(parents=True)
    assert sc.vfx_executed(run, sid, RECIPES, None) is False
    row = {"vfx": [{"shot_id": sid, "recipes": RECIPES}]}
    assert sc.vfx_executed(run, sid, RECIPES, row) is False


def test_a_manifest_row_for_another_shot_does_not_satisfy_this_one(tmp_path):
    manifest = {"vfx": [{"shot_id": "s99", "recipes": RECIPES}, {"recipes": RECIPES}]}
    (tmp_path / "finish-9x16.json").write_text(json.dumps(manifest), encoding="utf-8")
    report = sc.check_coverage(_doc(), run_dir=tmp_path, stage="finish")
    assert [f.shot_id for f in _vfx(report, "missing")] == ["s01"]


def test_a_huge_or_non_finite_duration_does_not_crash_the_plan_stage(tmp_path):
    for duration in (10**400, float("inf"), float("nan")):
        doc = {
            "shots": [
                {
                    "id": "s01",
                    "n": 1,
                    "duration_s": duration,
                    "production": {"vfx": {"recipe": "fake_camera_zoom_110"}},
                }
            ]
        }
        report = sc.check_coverage(doc, run_dir=tmp_path, stage="plan")
        assert _vfx(report, "missing") == []


def test_a_recipe_of_the_wrong_type_is_a_missing_finding_not_a_crash(tmp_path):
    report = sc.check_coverage(_doc({"recipe": ["x"]}), run_dir=tmp_path, stage="plan")
    assert [f.shot_id for f in _vfx(report, "missing")] == ["s01"]


def test_a_shot_without_vfx_adds_no_finding(tmp_path):
    doc = {"shots": [{"id": "s01", "n": 1, "duration_s": 4}]}
    for stage in sc.STAGES:
        report = sc.check_coverage(doc, run_dir=tmp_path, stage=stage)
        assert _vfx(report, "missing") == []
        assert _vfx(report, "ok") == []


def test_the_finish_manifest_dataclass_carries_a_vfx_list():
    assert FinishManifest.__dataclass_fields__["vfx"].default is None
