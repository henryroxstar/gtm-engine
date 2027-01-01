"""A profile shaped the way onboarding leaves it must classify web hits (issue #1079).

Onboarding inherits the template's knowledge minus ``TEMPLATE_KNOWLEDGE_EXCLUDED``, so a company
onboarded after 2026-12-01 has no ``role-vocabulary.toml``; one onboarded before 2026-09-24 has
no ``web-sweep.toml`` either. ``get_ai_vocab_regex`` raised on both, mid-run, after the run had
spent its budget. This pins it against the real template and the real exclusion list, through
the real path resolution, so a new exclusion or a new strict read fails here instead of in a
customer's run.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent.onboard.knowledge import TEMPLATE_KNOWLEDGE_EXCLUDED
from gtm_core import web_sweep_hits

REPO = Path(__file__).resolve().parents[2]
TEMPLATE_KNOWLEDGE = REPO / "profiles" / "_template" / "knowledge"


def _profile(root: Path, name: str, knowledge_files: list[Path]) -> None:
    knowledge = root / name / "knowledge"
    knowledge.mkdir(parents=True)
    for src in knowledge_files:
        shutil.copy(src, knowledge / src.name)


@pytest.fixture
def profiles_root(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(tmp_path))
    web_sweep_hits._regex_cache.clear()
    return tmp_path


def test_onboarded_profile_classifies_hits(profiles_root):
    inherited = [
        p
        for p in TEMPLATE_KNOWLEDGE.iterdir()
        if p.is_file() and p.suffix == ".toml" and p.name not in TEMPLATE_KNOWLEDGE_EXCLUDED
    ]
    assert "role-vocabulary.toml" in TEMPLATE_KNOWLEDGE_EXCLUDED  # the shape this test exists for
    _profile(profiles_root, "onboarded", inherited)

    kind = web_sweep_hits._determine_agent_kind
    assert kind("They launched an agentic copilot.", profile="onboarded") == "ai"
    assert kind("Our insurance agents are local.", profile="onboarded") == "human"


def test_profile_with_no_knowledge_files_classifies_hits(profiles_root):
    # No vocabulary means nothing is called "ai" (that grants strength H), but the sweep runs.
    _profile(profiles_root, "bare", [])

    kind = web_sweep_hits._determine_agent_kind
    assert kind("Agentic AI agents everywhere.", profile="bare") == "unclear"
    assert kind("Our insurance agents are local.", profile="bare") == "human"
    assert kind("Quarterly results were flat.", profile="bare") == "none"
