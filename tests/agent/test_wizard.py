"""Tests for agent.wizard -- what is left of it after PRD-075 A1-R19 (D9).

The wizard's writers are gone (`/wizard` refuses: ``tests/cockpit/test_wizard_refusal.py``); what
stays is the read-only ``knowledge_status``. Covers:
  - ``complete`` is based on the four profile-level files only
  - ``per_product`` reports a product's own ICP and market-scan override files
  - the module offers no way to write a profile any more
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("agent.wizard", reason="agent package not available")

import agent.wizard as wizard  # noqa: E402
from agent.wizard import knowledge_status  # noqa: E402

_TWO_PRODUCTS = (
    "  - { slug: alpha, name: Alpha, capabilities: [search] }\n"
    "  - { slug: beta,  name: Beta,  capabilities: [write] }\n"
)


def _write_profile_md(profiles_root: Path, slug: str, products_yaml: str = "") -> None:
    """Write a minimal PROFILE.md so load_products() can parse it."""
    p = profiles_root / slug
    p.mkdir(parents=True, exist_ok=True)
    fence_block = (
        f"```\nproducts:\n{products_yaml}```\n" if products_yaml else "```\nproducts: []\n```\n"
    )
    (p / "PROFILE.md").write_text(f"# {slug}\n\n> Profile.\n\n{fence_block}\n", encoding="utf-8")


def _write_knowledge(root: Path, slug: str) -> None:
    know = root / slug / "knowledge"
    know.mkdir(parents=True, exist_ok=True)
    for f in ("voice.md", "icp-personas.md", "competitors.md", "pillars.md"):
        (know / f).write_text("stub\n")


def test_the_module_offers_no_profile_writer():
    assert not [n for n in dir(wizard) if n.startswith(("write_", "patch_", "_scaffold"))]
    assert not hasattr(wizard, "WizardState")


def test_knowledge_status_complete_with_the_four_files(tmp_path):
    root = tmp_path / "profiles"
    _write_profile_md(root, "acme")
    _write_knowledge(root, "acme")
    assert knowledge_status(root, "acme")["complete"] is True


def test_knowledge_status_incomplete_without_them(tmp_path):
    root = tmp_path / "profiles"
    _write_profile_md(root, "acme")
    assert knowledge_status(root, "acme")["complete"] is False


def test_knowledge_status_per_product_populated(tmp_path):
    root = tmp_path / "profiles"
    _write_profile_md(root, "multi", _TWO_PRODUCTS)
    alpha = root / "multi" / "products" / "alpha"
    alpha.mkdir(parents=True)
    (alpha / "icp-personas.md").write_text("stub\n")
    (alpha / "market-scan-config.md").write_text("stub\n")
    status = knowledge_status(root, "multi")

    assert set(status["per_product"]) == {"alpha", "beta"}
    assert status["per_product"]["alpha"] == {"icp": True, "market_scan": True}
    assert status["per_product"]["beta"] == {"icp": False, "market_scan": False}


def test_knowledge_status_complete_ignores_per_product(tmp_path):
    """complete flag must not require per-product files -- they're optional overrides."""
    root = tmp_path / "profiles"
    _write_profile_md(root, "multi", _TWO_PRODUCTS)
    _write_knowledge(root, "multi")
    status = knowledge_status(root, "multi")
    assert status["complete"] is True
    assert status["per_product"]["alpha"]["icp"] is False


def test_knowledge_status_no_products(tmp_path):
    root = tmp_path / "profiles"
    _write_profile_md(root, "acme")
    assert knowledge_status(root, "acme")["per_product"] == {}
