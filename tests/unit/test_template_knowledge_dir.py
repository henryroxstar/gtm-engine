"""Onboarding must read the template the IMAGE ships, never the copy in the ``profiles`` volume (#1079).

Docker fills a named volume from the image only while the volume is empty, so the template under
``/app/profiles`` stays at the version of the first deploy. A company onboarded from it silently misses
every knowledge file added since. The image therefore carries a second copy outside the mount.
"""

from __future__ import annotations

import ast
from pathlib import Path

from gtm_core.paths import template_knowledge_dir

REPO = Path(__file__).resolve().parents[2]


def _knowledge(root: Path, *names: str) -> Path:
    root.mkdir(parents=True)
    for name in names:
        (root / name).write_text("x = 1\n", encoding="utf-8")
    return root


def test_the_image_copy_wins_over_a_stale_volume_copy(tmp_path):
    _knowledge(tmp_path / "profiles" / "_template" / "knowledge", "company.md")
    fresh = _knowledge(
        tmp_path / "scaffold" / "_template" / "knowledge", "company.md", "web-sweep.toml"
    )
    assert template_knowledge_dir(tmp_path) == fresh
    assert (template_knowledge_dir(tmp_path) / "web-sweep.toml").is_file()


def test_a_checkout_has_no_image_copy_and_reads_the_tree(tmp_path):
    tree = _knowledge(tmp_path / "profiles" / "_template" / "knowledge", "company.md")
    assert template_knowledge_dir(tmp_path) == tree
    assert template_knowledge_dir() == REPO / "profiles" / "_template" / "knowledge"


def test_a_hosted_render_carries_a_file_only_the_image_copy_has(tmp_path):
    from agent.onboard.knowledge import _supplement_from_template

    _knowledge(tmp_path / "profiles" / "_template" / "knowledge", "company.md")
    _knowledge(tmp_path / "scaffold" / "_template" / "knowledge", "company.md", "web-sweep.toml")
    files: dict[str, str] = {}
    _supplement_from_template(files, template_knowledge_dir(tmp_path))
    assert any(p.endswith("web-sweep.toml") for p in files)


def test_no_hosted_onboarding_path_builds_the_template_path_by_hand():
    """Three call sites each spelled the mounted path; a fourth would bring the stale copy back."""
    offenders = []
    for root in ("agent/onboard", "backend"):
        for path in (REPO / root).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.BinOp)
                    and isinstance(node.op, ast.Div)
                    and isinstance(node.right, ast.Constant)
                    and node.right.value == "_template"
                ):
                    offenders.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert not offenders, f"use gtm_core.paths.template_knowledge_dir: {offenders}"
