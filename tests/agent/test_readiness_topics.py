"""A knowledge topic that already carries an extension resolves as written (PRD 2026-10-30 R1).

`check_readiness` used to append `.md` to every topic, so a `.toml` requirement could never be found.
A bare topic must still resolve `.md`, or every existing pack would turn red.
"""

from __future__ import annotations

from agent.readiness import GREEN, RED, check_readiness
from gtm_core.packs.loader import PackInputKnowledge, PackInputs

PROFILE = "acme"


def _profile(tmp_path, **files: str):
    knowledge = tmp_path / PROFILE / "knowledge"
    knowledge.mkdir(parents=True)
    (tmp_path / PROFILE / "PROFILE.md").write_text("brand_name: Acme\n", encoding="utf-8")
    for name, body in files.items():
        (knowledge / name.replace("__", ".")).write_text(body, encoding="utf-8")
    return tmp_path


def _inputs(*topics: str) -> PackInputs:
    return PackInputs(
        knowledge=tuple(
            PackInputKnowledge(topic=t, required=True, freshness="evergreen") for t in topics
        )
    )


def _status(report, name: str) -> str:
    return next(i.status for i in report.items if i.name == name)


def test_a_topic_with_an_extension_resolves_as_written(tmp_path):
    root = _profile(tmp_path, icp_scoring__toml="x = 1\n")
    report = check_readiness(root, PROFILE, _inputs("icp_scoring.toml"))
    assert _status(report, "icp_scoring.toml") == GREEN


def test_a_topic_with_an_extension_is_red_when_that_file_is_absent(tmp_path):
    root = _profile(tmp_path, voice__md="v\n")
    report = check_readiness(root, PROFILE, _inputs("icp_scoring.toml"))
    assert _status(report, "icp_scoring.toml") == RED


def test_a_bare_topic_still_resolves_dot_md(tmp_path):
    root = _profile(tmp_path, voice__md="v\n")
    report = check_readiness(root, PROFILE, _inputs("voice"))
    assert _status(report, "voice") == GREEN


def test_an_extension_topic_is_not_satisfied_by_the_md_of_the_same_stem(tmp_path):
    root = _profile(tmp_path, icp_scoring__md="# not a rubric\n")
    report = check_readiness(root, PROFILE, _inputs("icp_scoring.toml"))
    assert _status(report, "icp_scoring.toml") == RED
