"""``knowledge_staging.delete`` (PRD-075 A1-R17; test plan T36).

A live topic file can be removed, except the files the company's runs need (a product's required
files, the files the cards generate) and the ones written once for the founder to fill in. A removal
snapshots the file first, takes the company lock, and removes exactly one file. Fictional names only.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from agent.onboard import render
from agent.onboard.render import CARD_SECTIONS, SEED_ONCE_FILES
from gtm_core import knowledge_staging as ks
from gtm_core import paths, run_scope
from gtm_core.locks import LockBusy, profile_lock
from gtm_core.product_manifest import PRODUCT_REQUIRED

_REPO = Path(__file__).resolve().parents[2]

PROFILE = """\
# Acme

```
company:         Acme Corp
default_product: core
products:
  - { slug: core, name: Acme Core, capabilities: [], flagship: true }
  - { slug: beta, name: Acme Beta, capabilities: [], flagship: false }
```
"""


@pytest.fixture
def tree(tmp_path):
    profiles_root, content_root = tmp_path / "profiles", tmp_path / "content"
    base = profiles_root / "acme"
    (base / "knowledge").mkdir(parents=True)
    (base / "products" / "beta").mkdir(parents=True)
    content_root.mkdir()
    (base / "PROFILE.md").write_text(PROFILE, encoding="utf-8")
    for name in ("company.md", "icp-personas.md", "hooks.toml", "case-studies.md"):
        (base / "knowledge" / name).write_text(f"# {name}\n", encoding="utf-8")
    for name in (*PRODUCT_REQUIRED, "icp-personas.md", "PRODUCT.md"):
        (base / "products" / "beta" / name).write_text(f"# beta {name}\n", encoding="utf-8")
    return profiles_root, content_root


def _delete(tree, topic, **kw):
    profiles_root, content_root = tree
    return ks.delete(profiles_root, content_root, "acme", topic, **kw)


def test_a_product_override_is_deleted_and_runs_fall_back_to_the_company_file(tree):
    profiles_root, content_root = tree
    shared = profiles_root / "acme" / "knowledge" / "icp-personas.md"
    assert paths.resolve_knowledge_file(profiles_root, "acme", "icp-personas.md", "beta") != shared
    _delete(tree, "products/beta/icp-personas.md")
    assert not (profiles_root / "acme" / "products" / "beta" / "icp-personas.md").exists()
    assert paths.resolve_knowledge_file(profiles_root, "acme", "icp-personas.md", "beta") == shared
    assert shared.read_text("utf-8") == "# icp-personas.md\n", "the company file is untouched"


def test_deleting_a_toml_topic_snapshots_it_then_removes_it(tree):
    profiles_root, content_root = tree
    target = profiles_root / "acme" / "knowledge" / "hooks.toml"
    _delete(tree, "hooks.toml")
    assert not target.exists()
    snaps = list(ks.snapshot_dir(content_root, "acme").glob("hooks.toml.*"))
    assert len(snaps) == 1 and snaps[0].read_text("utf-8") == "# hooks.toml\n"


def test_a_topic_that_is_not_there_is_not_found(tree):
    with pytest.raises(FileNotFoundError):
        _delete(tree, "nothing-here.md")


@pytest.mark.parametrize("name", sorted(PRODUCT_REQUIRED) + ["PRODUCT.md"])
def test_a_declared_second_products_required_files_are_refused(tree, name):
    profiles_root, _ = tree
    target = profiles_root / "acme" / "products" / "beta" / name
    with pytest.raises(ks.TopicNotDeletable) as err:
        _delete(tree, f"products/beta/{name}")
    assert err.value.code == "topic-required"
    assert err.value.subject == "Acme Beta"
    assert target.is_file()


@pytest.mark.parametrize("name", sorted(PRODUCT_REQUIRED))
def test_the_default_products_required_files_at_company_level_are_refused(tree, name):
    """The default product reads PRODUCT_REQUIRED from ``knowledge/`` (run_scope._load_facts skips
    the default's folder), so deleting one there breaks every default-product run (audit Important 6)."""
    profiles_root, _ = tree
    target = profiles_root / "acme" / "knowledge" / name
    target.write_text("x\n", encoding="utf-8")
    with pytest.raises(ks.TopicNotDeletable) as err:
        _delete(tree, name)
    assert err.value.code == "topic-required"
    assert err.value.subject == "Acme Core"
    assert target.read_text("utf-8") == "x\n"


def test_a_company_topic_no_run_requires_still_deletes(tree):
    profiles_root, _ = tree
    target = profiles_root / "acme" / "knowledge" / "hooks.toml"
    _delete(tree, "hooks.toml")
    assert not target.exists()


def test_a_company_with_no_default_product_can_delete_a_product_required_name(tmp_path):
    """No products declared means no default product reads the file, so it is an ordinary topic."""
    profiles_root, content_root = tmp_path / "profiles", tmp_path / "content"
    base = profiles_root / "acme"
    (base / "knowledge").mkdir(parents=True)
    content_root.mkdir()
    (base / "PROFILE.md").write_text("# Acme\n\n```\ncompany: Acme Corp\n```\n", encoding="utf-8")
    name = sorted(PRODUCT_REQUIRED)[0]
    target = base / "knowledge" / name
    target.write_text("x\n", encoding="utf-8")
    ks.delete(profiles_root, content_root, "acme", name)
    assert not target.exists()


def test_an_unlisted_product_folders_files_can_be_cleared(tree):
    """A folder for a product nobody listed refuses every run; its files must be removable."""
    profiles_root, _ = tree
    stray = profiles_root / "acme" / "products" / "gone"
    stray.mkdir()
    (stray / "claims.toml").write_text('name = "x"\n', encoding="utf-8")
    _delete(tree, "products/gone/claims.toml")
    assert not (stray / "claims.toml").exists()


@pytest.mark.parametrize("rel", sorted(SEED_ONCE_FILES))
def test_seed_once_files_are_refused(tree, rel):
    profiles_root, _ = tree
    target = profiles_root / "acme" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# mine\n", encoding="utf-8")
    with pytest.raises(ks.TopicNotDeletable) as err:
        _delete(tree, rel.removeprefix("knowledge/"))
    assert err.value.code == "topic-seed-once"
    assert target.is_file()


def test_the_files_the_cards_generate_are_refused(tree):
    profiles_root, _ = tree
    base = profiles_root / "acme" / "knowledge"
    for rel in sorted(ks.KNOWLEDGE_DRAFT_GENERATED):
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x\n", encoding="utf-8")
        with pytest.raises(ks.TopicNotDeletable) as err:
            _delete(tree, rel)
        assert err.value.code == "topic-required", rel
        assert target.is_file(), rel


def test_the_refusal_sets_match_what_the_renderer_and_the_cards_write():
    """A file the cards generate must be on the list, or a delete would break the next card save."""
    from tests.agent.test_onboard_card_save import DRAFT

    rendered = {
        rel.removeprefix("knowledge/")
        for rel in render(DRAFT, today=date(2026, 1, 5), workspace_mode=True)
        if rel.startswith("knowledge/")
    }
    cards = {
        rel.removeprefix("knowledge/")
        for _, _, files in CARD_SECTIONS
        for rel in files
        if rel.startswith("knowledge/")
    }
    seed_once = {rel.removeprefix("knowledge/") for rel in SEED_ONCE_FILES}
    assert ks.KNOWLEDGE_SEED_ONCE == seed_once
    assert ks.KNOWLEDGE_DRAFT_GENERATED | ks.KNOWLEDGE_SEED_ONCE == rendered | cards
    assert not ks.KNOWLEDGE_DRAFT_GENERATED & ks.KNOWLEDGE_SEED_ONCE


def test_an_unsafe_topic_is_refused_and_removes_nothing(tree):
    profiles_root, _ = tree
    outside = profiles_root.parent / "keep.md"
    outside.write_text("keep", encoding="utf-8")
    for topic in ("../../keep.md", "/etc/passwd", "a/../../keep.md", "x.exe"):
        with pytest.raises(ValueError):
            _delete(tree, topic)
    assert outside.read_text("utf-8") == "keep"


def test_a_linked_topic_is_refused(tree):
    profiles_root, _ = tree
    outside = profiles_root.parent / "outside.md"
    outside.write_text("keep", encoding="utf-8")
    (profiles_root / "acme" / "knowledge" / "linked.md").symlink_to(outside)
    with pytest.raises(ValueError):
        _delete(tree, "linked.md")
    assert outside.read_text("utf-8") == "keep"


def test_delete_does_not_wait_when_a_run_holds_the_company(tree):
    profiles_root, content_root = tree
    target = profiles_root / "acme" / "knowledge" / "hooks.toml"
    with profile_lock(content_root, "acme"), pytest.raises(LockBusy):
        _delete(tree, "hooks.toml", wait=False)
    assert target.is_file()


def test_a_stale_staged_candidate_for_a_removed_product_cannot_be_promoted(tmp_path):
    """T26b: after the product is gone, promoting what was staged for it is refused."""
    from gtm_core import product_declare

    profiles_root, content_root = tmp_path / "profiles", tmp_path / "content"
    (profiles_root / "acme").mkdir(parents=True)
    (profiles_root / "acme" / "PROFILE.md").write_text(PROFILE, encoding="utf-8")
    ks.stage(
        content_root, "acme", "products/beta/claims.toml", 'a = "b"\n', profiles_root=profiles_root
    )
    product_declare.remove("acme", "beta", profiles_root=profiles_root, content_root=content_root)
    with pytest.raises((FileNotFoundError, run_scope.ScopeError)):
        ks.promote(
            profiles_root,
            content_root,
            "acme",
            "products/beta/claims.toml",
            today=date(2026, 11, 4),
        )
    assert not (profiles_root / "acme" / "products" / "beta" / "claims.toml").exists()


def test_cli_delete_is_an_adapter_over_the_same_writer(tree):
    profiles_root, content_root = tree
    roots = ["--profiles-root", str(profiles_root), "--content-root", str(content_root)]

    def run(*args):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "gtm_core.knowledge_staging",
                "delete",
                "--profile",
                "acme",
                *args,
                *roots,
            ],
            capture_output=True,
            text=True,
            cwd=_REPO,
            check=False,
        )

    done = run("--topic", "hooks.toml")
    assert done.returncode == 0, done.stderr
    assert not (profiles_root / "acme" / "knowledge" / "hooks.toml").exists()
    refused = run("--topic", "company.md")
    assert refused.returncode == 2 and "topic-required" in refused.stderr
    missing = run("--topic", "hooks.toml")
    assert missing.returncode == 1


# --- re-audit item 11: the refusal sets compare case-blind ----------------------------------------
# On a case-insensitive filesystem (an operator laptop) ``ANGLES.TOML`` reaches ``angles.toml``, so an
# exact-case membership test is a spelling away from deleting a file the runs need.


def _upper(name: str) -> str:
    stem, _, ext = name.rpartition(".")
    return f"{stem.upper()}.{ext.upper()}"


@pytest.mark.parametrize("name", sorted(PRODUCT_REQUIRED))
def test_upper_case_spellings_of_a_second_products_required_files_are_refused(tree, name):
    profiles_root, _ = tree
    with pytest.raises(ks.TopicNotDeletable) as err:
        ks._refuse_undeletable("acme", Path("products") / "beta" / _upper(name), profiles_root)
    assert err.value.code == "topic-required" and err.value.subject == "Acme Beta"


def test_upper_case_product_md_and_folder_spellings_are_refused(tree):
    profiles_root, _ = tree
    for rel in ("products/beta/product.md", "PRODUCTS/BETA/ANGLES.TOML"):
        with pytest.raises(ks.TopicNotDeletable):
            ks._refuse_undeletable("acme", Path(rel), profiles_root)


@pytest.mark.parametrize("name", sorted(ks.KNOWLEDGE_SEED_ONCE))
def test_upper_case_seed_once_names_are_refused(tree, name):
    profiles_root, _ = tree
    with pytest.raises(ks.TopicNotDeletable) as err:
        ks._refuse_undeletable("acme", Path(name.upper()), profiles_root)
    assert err.value.code == "topic-seed-once"


@pytest.mark.parametrize("name", sorted(ks.KNOWLEDGE_DRAFT_GENERATED))
def test_upper_case_draft_generated_names_are_refused(tree, name):
    profiles_root, _ = tree
    with pytest.raises(ks.TopicNotDeletable) as err:
        ks._refuse_undeletable("acme", Path(name.upper()), profiles_root)
    assert err.value.code == "topic-required"


@pytest.mark.parametrize("name", sorted(PRODUCT_REQUIRED))
def test_upper_case_default_product_required_names_are_refused(tree, name):
    profiles_root, _ = tree
    with pytest.raises(ks.TopicNotDeletable) as err:
        ks._refuse_undeletable("acme", Path(_upper(name)), profiles_root)
    assert err.value.subject == "Acme Core"
