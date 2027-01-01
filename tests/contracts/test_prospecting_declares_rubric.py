"""The prospecting pack must declare the scoring file it cannot rank without (PRD 2026-10-30 R1).

Readiness is the only thing that stops a paid prospecting run on a profile with no rubric
(client issue #415). It can only check what the pack declares, so removing the declaration would
silently reopen the hole: this test makes that a CI failure, not a quiet regression.
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.packs.loader import load_pack_inputs

REPO = Path(__file__).resolve().parents[2]


def test_prospecting_requires_a_scoring_file():
    inputs = load_pack_inputs(REPO / "packs" / "prospecting" / "inputs.toml")
    rubric = [k for k in inputs.knowledge if k.topic == "icp-scoring.toml"]
    assert len(rubric) == 1, "packs/prospecting/inputs.toml must declare icp-scoring.toml once"
    assert rubric[0].required is True
    assert rubric[0].freshness == "evergreen"  # presence and usability only; it never goes stale
