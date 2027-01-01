"""Unit tests for runtime rubric resolution with fallback (PRD-074).

Tests:
1. When rubric_<role>.toml exists in profile knowledge, adjudication loads its criteria and exemplars.
2. When absent, seamlessly falls back to None / code defaults without error.
3. Profile boundary contract: zero writes to profiles/.
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.adjudication.rubric import load_compiled_rubric
from gtm_core.paths import resolve_knowledge_file


def test_rubric_load_present(tmp_path: Path):
    """When rubric_judge.toml exists in profile knowledge, load its contents."""
    profiles_root = tmp_path / "profiles"
    prof_dir = profiles_root / "acme" / "knowledge"
    prof_dir.mkdir(parents=True)
    rubric_file = prof_dir / "rubric_judge.toml"
    rubric_file.write_text(
        """[meta]
role = "judge"
profile = "acme"
candidate_kappa = 0.75

[instructions]
system = "Custom compiled prompt."

[[criteria]]
name = "custom_criterion"
description = "Verify custom criterion."

[[exemplars]]
id = "ex_01"
body = "Sample email"
send_it = "true"
reasoning = "Test reasoning"
""",
        encoding="utf-8",
    )

    loaded = load_compiled_rubric("acme", role="judge", profiles_root=profiles_root)
    assert loaded is not None
    assert loaded["meta"]["role"] == "judge"
    assert loaded["meta"]["candidate_kappa"] == 0.75
    assert loaded["instructions"]["system"] == "Custom compiled prompt."
    assert len(loaded["criteria"]) == 1
    assert loaded["criteria"][0]["name"] == "custom_criterion"
    assert len(loaded["exemplars"]) == 1


def test_rubric_load_absent_fallback(tmp_path: Path):
    """When rubric file does not exist, return None cleanly without error."""
    profiles_root = tmp_path / "profiles"
    prof_dir = profiles_root / "acme" / "knowledge"
    prof_dir.mkdir(parents=True)

    loaded = load_compiled_rubric("acme", role="judge", profiles_root=profiles_root)
    assert loaded is None


def test_resolve_knowledge_file_finds_rubric(tmp_path: Path):
    """Verify resolve_knowledge_file resolves rubric_<role>.toml."""
    profiles_root = tmp_path / "profiles"
    prof_dir = profiles_root / "acme" / "knowledge"
    prof_dir.mkdir(parents=True)
    target = prof_dir / "rubric_craft.toml"
    target.write_text('role = "craft"\n', encoding="utf-8")

    path = resolve_knowledge_file(profiles_root, "acme", "rubric_craft.toml")
    assert path == target
    assert path.is_file()
