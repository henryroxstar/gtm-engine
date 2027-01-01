# tests/agent/test_onboard_render_full.py
"""Guard: no rendered onboarding file may ship a raw `<...>` template placeholder.

The staged files are reviewed by a semi-technical founder (the artifact IS the
interface). Literal `<...>`
template syntax reads as broken software, not a draft to fill in. This test
renders a full draft and fails if ANY output file still contains one.

Covers Task 3: `_render_icp_md` used to ship `<Enterprise / Startup, ...>`,
`<N>`, `<M>`, `<ceiling>`, `<criterion (pts)>` etc. in its "Scoring & gates"
section. The fix derives real starting values from the draft's `icp` data and
`settings.segment_mix` instead.
"""

from __future__ import annotations

import re

from agent.onboard import render
from tests.agent.test_onboard_settings import _base_draft

# Matches <…>, <N>, <criterion (pts)>, etc. An HTML comment is not a placeholder: `knowledge/product.md`
# opens with its generator's banner and marks each product section (PRD-075 A1-R4).
PLACEHOLDER = re.compile(r"<(?!!--)[^>\n]{1,60}>")


def test_no_angle_bracket_placeholders_ship():
    files = render(_base_draft({"segment_mix": "70% startup / 30% enterprise"}))
    offenders = {
        path: PLACEHOLDER.findall(text) for path, text in files.items() if PLACEHOLDER.search(text)
    }
    assert not offenders, f"placeholders leaked into staged files: {offenders}"


def test_full_bundle_files_present():
    """Task 4: render() ships the peer-quality bundle — voice-bans (evidence, full),
    case-studies (experience — a fill-in prompt, never a fabricated customer story),
    and audience-psychology (evidence, derived from real ICP pain_points/goals)."""
    files = render(_base_draft())
    assert "knowledge/voice-bans.txt" in files
    assert "knowledge/case-studies.md" in files
    assert "knowledge/audience-psychology.md" in files
    assert "knowledge/icp-scoring.toml" in files  # #415: the backlog scorer's rubric
    assert "synergy" in files["knowledge/voice-bans.txt"]  # seeded from ban_list
    cs = files["knowledge/case-studies.md"]
    assert "Add one customer win" in cs or "your own" in cs.lower()  # a prompt, not a fabrication
    assert "Acme helped" not in cs  # no invented story


def _mix(company_size: str) -> str:
    draft = _base_draft()
    draft["icp"]["company_size"] = company_size
    line = next(
        ln for ln in render(draft)["PROFILE.md"].splitlines() if ln.startswith("segment_mix")
    )
    return line.split(":", 1)[1].strip()


def test_segment_mix_follows_size():
    """PRD 2026-10-30 R4: a band under 1,000 employees defaults to all startup; anything else is unchanged."""
    assert _mix("1-50") == "100% startup / 0% enterprise"
    assert _mix("11 to 200") == "100% startup / 0% enterprise"
    for text in ("", "Enterprise", "50+", "1000-5000", "10,001+"):
        assert _mix(text) == "70% startup / 30% enterprise", text


def test_an_explicit_segment_mix_is_never_overridden_by_size():
    draft = _base_draft({"segment_mix": "50% startup / 50% enterprise"})
    draft["icp"]["company_size"] = "1-50"
    assert "50% startup / 50% enterprise" in render(draft)["PROFILE.md"]
