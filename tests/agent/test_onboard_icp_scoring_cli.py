"""The command that prints a draft rubric for a profile promoted before onboarding wrote one (#415)."""

from __future__ import annotations

import json
import tomllib

import pytest

from agent.onboard import icp_scoring
from gtm_core.prospects_backlog import score_account


def _run(capsys, *argv: str) -> str:
    assert icp_scoring.main(list(argv)) == 0
    return capsys.readouterr().out


def test_it_prints_a_draft_rubric_the_backlog_scorer_loads_and_uses(capsys):
    out = _run(
        capsys, "--vertical", "Regional banks", "--vertical", "Insurance", "--market", "SG",
        "--size", "50-500",
    )  # fmt: skip
    assert out.splitlines()[0].startswith("# DRAFT")
    rubric = tomllib.loads(out)
    assert rubric["segment"]["midmarket_floor"] == 50 and "SG" in rubric["geo_bonus"]
    assert score_account({"industry": "Banking"}, rubric)[0] >= 30
    assert score_account({"industry": "Insurance Carriers"}, rubric)[0] >= 30
    assert score_account({"industry": "Computer Software"}, rubric)[0] == 0


def test_the_stage_body_is_json_the_stage_route_accepts(capsys):
    body = json.loads(_run(capsys, "--vertical", "Insurance", "--as-stage-body"))
    assert set(body) == {"content"} and body["content"].startswith("# DRAFT")
    tomllib.loads(body["content"])


def test_a_vertical_is_required_because_the_rubric_is_derived_from_it(capsys):
    with pytest.raises(SystemExit) as err:
        icp_scoring.main(["--market", "SG"])
    assert err.value.code == 2


def test_generated_rubric_loads(capsys, tmp_path):
    """The generated file loads through `load_rubric` and `icp check` adds no finding it did not have.

    Compared against the same ICP rendered with the size text blank, so a pre-existing finding (an
    empty backlog discriminates nothing) is not blamed on this change.
    """
    from gtm_core import prospects_backlog as pb
    from gtm_core.icp_check.checks import run_checks

    def findings_for(size: str) -> tuple[dict, list]:
        out = _run(capsys, "--vertical", "Software", "--market", "SG", "--size", size)
        root = tmp_path / f"profiles-{size or 'blank'}"
        (root / "acme" / "knowledge").mkdir(parents=True)
        (root / "acme" / "knowledge" / "icp-scoring.toml").write_text(out, encoding="utf-8")
        rubric = pb.load_rubric("acme", root)
        content = tmp_path / "content"
        (content / "acme").mkdir(parents=True, exist_ok=True)
        result = run_checks("acme", profiles_root=root, content_root=content)
        return rubric, sorted(result.findings)

    small_rubric, small = findings_for("1-50")
    _, blank = findings_for("")
    assert small_rubric["cohort"] and small_rubric["segment"]["midmarket_bonus"] == 0
    assert set(small) <= set(blank)
