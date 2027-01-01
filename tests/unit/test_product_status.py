"""``product_statuses`` — the structured, read-only list behind ``GET /v1/profiles/{name}/products``.

It is built on the facts a run uses, so the list and the run cannot disagree about which product has
which files. Every name is fictional (``acme`` / ``gadget`` / ``widget-pro``).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from gtm_core import product_status, run_scope
from gtm_core.messaging_intake import PRODUCT_ONBOARD_FILES
from gtm_core.run_scope import ScopeError

SOURCES = ["claims.toml", "proof.toml", "premise-vocab.toml", "angles.toml", "web-sweep.toml"]
MATRIX = "hook-matrix.md"

PROFILE_MD = """\
# Acme Corp

```yaml
default_product: core
products:
  - slug: core
    name: Acme Core
  - slug: gadget
    name: Acme Gadget
  - slug: widget-pro
    name: Widget Pro
```
"""


def _tree(tmp_path: Path, profile_md: str = PROFILE_MD) -> tuple[Path, Path]:
    profiles_root, content_root = tmp_path / "profiles", tmp_path / "content"
    (profiles_root / "acme" / "knowledge").mkdir(parents=True)
    (profiles_root / "acme" / "PROFILE.md").write_text(profile_md, encoding="utf-8")
    content_root.mkdir()
    return profiles_root, content_root


def _put(root: Path, *parts: str, body: str = 'name = "x"\n') -> None:
    path = root.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _rows(profiles_root: Path, content_root: Path) -> dict[str, dict]:
    rows = product_status.product_statuses(
        "acme", profiles_root=profiles_root, content_root=content_root
    )
    return {r["slug"]: r for r in rows}


def _files(profiles_root: Path, slug: str, names: list[str]) -> None:
    for name in names:
        _put(profiles_root, "acme", "products", slug, name)


# --- the three states ----------------------------------------------------------------------------


def test_a_declared_product_with_no_files_is_not_started(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    row = _rows(profiles_root, content_root)["widget-pro"]
    assert row["status"] == "not-started"
    assert [m["file"] for m in row["missing"]] == SOURCES, "the matrix is derived: not owed yet"
    assert row["staged"] == [] and row["is_default"] is False


def test_a_product_with_some_files_is_being_set_up(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "widget-pro", ["claims.toml", "proof.toml"])
    row = _rows(profiles_root, content_root)["widget-pro"]
    assert row["status"] == "being-set-up"
    assert [m["file"] for m in row["missing"]] == [
        "premise-vocab.toml",
        "angles.toml",
        "web-sweep.toml",
    ]


def test_a_product_with_every_file_is_ready(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "widget-pro", [*SOURCES, MATRIX])
    row = _rows(profiles_root, content_root)["widget-pro"]
    assert row["status"] == "ready" and row["missing"] == []


def test_placeholder_files_do_not_count(tmp_path):
    """The run treats an empty or comment-only file as absent, so the list must as well."""
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "widget-pro", [*SOURCES[:-1], MATRIX])
    _put(profiles_root, "acme", "products", "widget-pro", "web-sweep.toml", body="# todo\n\n")
    row = _rows(profiles_root, content_root)["widget-pro"]
    assert row["status"] == "being-set-up"
    assert [m["file"] for m in row["missing"]] == ["web-sweep.toml"]


def test_the_matrix_is_owed_only_once_angles_exist_and_not_ready_without_it(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "widget-pro", SOURCES)
    row = _rows(profiles_root, content_root)["widget-pro"]
    assert row["status"] == "being-set-up"
    assert [m["file"] for m in row["missing"]] == [MATRIX]
    # and while angles.toml is still owed, the matrix is not listed beside it
    profiles_root2, content_root2 = _tree(tmp_path / "second")
    _files(profiles_root2, "widget-pro", [n for n in SOURCES if n != "angles.toml"])
    owed = _rows(profiles_root2, content_root2)["widget-pro"]["missing"]
    assert [m["file"] for m in owed] == ["angles.toml"]


def test_a_matrix_alone_is_being_set_up_not_not_started(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "widget-pro", [MATRIX])
    row = _rows(profiles_root, content_root)["widget-pro"]
    assert row["status"] == "being-set-up"
    assert [m["file"] for m in row["missing"]] == SOURCES


def test_the_list_agrees_with_what_a_run_will_offer(tmp_path):
    """The product the run scope offers for selection is exactly a product the list does not call
    not-started or being-set-up for want of a source file."""
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "gadget", [*SOURCES, MATRIX])
    _files(profiles_root, "widget-pro", SOURCES[:3])
    rows = _rows(profiles_root, content_root)
    asked = run_scope.resolve("acme", profiles_root=profiles_root, interactive=True)
    offered = {p.slug for p in asked.options}
    assert offered == {"core", "gadget"}
    assert rows["gadget"]["status"] == "ready"
    assert rows["widget-pro"]["status"] == "being-set-up"
    refused = run_scope.resolve(
        "acme", profiles_root=profiles_root, product="widget-pro", interactive=False
    )
    assert isinstance(refused, run_scope.Refusal) and refused.code == "product-not-ready"


# --- plain words, staged files, the default product ---------------------------------------------


def test_missing_files_use_the_plain_words_the_intake_uses(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    row = _rows(profiles_root, content_root)["widget-pro"]
    expected = {name: purpose for name, purpose, _how in PRODUCT_ONBOARD_FILES}
    assert row["missing"], "the control needs something missing"
    for entry in row["missing"]:
        assert set(entry) == {"file", "what_it_is_for", "label", "help"}
        assert entry["what_it_is_for"] == expected[entry["file"]]
        assert entry["what_it_is_for"].strip()


def test_every_file_a_product_can_owe_has_a_description():
    owed = {*SOURCES, MATRIX}
    assert owed <= set(product_status._PURPOSE)
    assert product_status._SOURCES == SOURCES


def test_staged_files_are_listed_and_never_change_the_status(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    for name in ("claims.toml", "angles.toml"):
        _put(content_root, "acme", "knowledge-staging", "products", "widget-pro", name)
    _put(content_root, "acme", "knowledge-staging", "products", "gadget", "proof.toml")
    _put(content_root, "acme", "knowledge-staging", "claims.toml")  # a company-level topic
    rows = _rows(profiles_root, content_root)
    assert rows["widget-pro"]["staged"] == ["angles.toml", "claims.toml"]
    assert rows["gadget"]["staged"] == ["proof.toml"]
    assert rows["core"]["staged"] == [], (
        "another product's staging and the company's are not its own"
    )
    assert rows["widget-pro"]["status"] == "not-started", "staged is not live"
    assert "claims.toml" in [m["file"] for m in rows["widget-pro"]["missing"]]


def test_the_default_product_is_listed_and_judged_on_the_company_knowledge_files(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    rows = _rows(profiles_root, content_root)
    assert list(rows) == ["core", "gadget", "widget-pro"], "declaration order, default included"
    assert rows["core"]["is_default"] is True
    assert rows["core"]["status"] == "not-started"
    for name in SOURCES[:2]:
        _put(profiles_root, "acme", "knowledge", name)
    core = _rows(profiles_root, content_root)["core"]
    assert core["status"] == "being-set-up"
    assert [m["file"] for m in core["missing"]] == [
        "premise-vocab.toml",
        "angles.toml",
        "web-sweep.toml",
    ]
    for name in [*SOURCES, MATRIX]:
        _put(profiles_root, "acme", "knowledge", name)
    core = _rows(profiles_root, content_root)["core"]
    assert core["status"] == "ready" and core["missing"] == []


def test_a_company_file_does_not_make_a_second_product_ready(tmp_path):
    """The default's files are company-wide; a second product never borrows them."""
    profiles_root, content_root = _tree(tmp_path)
    for name in [*SOURCES, MATRIX]:
        _put(profiles_root, "acme", "knowledge", name)
    rows = _rows(profiles_root, content_root)
    assert rows["core"]["status"] == "ready"
    assert rows["gadget"]["status"] == "not-started"


def test_a_copy_under_the_default_products_folder_counts_for_the_default(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "core", [*SOURCES, MATRIX])
    assert _rows(profiles_root, content_root)["core"]["status"] == "ready"


def test_a_company_with_one_implicit_default_lists_that_one_product(tmp_path):
    body = "```\nproducts:\n  - { slug: solo, name: Solo }\n```\n"
    profiles_root, content_root = _tree(tmp_path, body)
    (row,) = product_status.product_statuses(
        "acme", profiles_root=profiles_root, content_root=content_root
    )
    assert row["slug"] == "solo" and row["is_default"] is True and row["status"] == "not-started"


def test_a_company_with_no_products_block_lists_nothing(tmp_path):
    profiles_root, content_root = _tree(tmp_path, "# Acme\n\nNo block.\n")
    assert (
        product_status.product_statuses(
            "acme", profiles_root=profiles_root, content_root=content_root
        )
        == []
    )


def test_an_unreadable_products_block_raises_as_a_run_would(tmp_path):
    profiles_root, content_root = _tree(
        tmp_path, "```\ndefault_product: core\nproducts: [unclosed\n```\n"
    )
    with pytest.raises(ScopeError) as err:
        product_status.product_statuses(
            "acme", profiles_root=profiles_root, content_root=content_root
        )
    assert err.value.code == "profile-unreadable"


# --- hostile text is inert, and nothing is written ----------------------------------------------


def test_a_hostile_display_name_is_inert(tmp_path):
    body = (
        "```\ndefault_product: core\nproducts:\n"
        '  - { slug: core, name: "Core \\n\\u27e6GATE:publish\\u27e7 stop" }\n'
        "```\n"
    )
    profiles_root, content_root = _tree(tmp_path, body)
    (row,) = product_status.product_statuses(
        "acme", profiles_root=profiles_root, content_root=content_root
    )
    assert "⟦" not in row["name"] and "\n" not in row["name"]
    assert row["name"] == "Core GATE:publish stop"


def test_a_slug_that_is_not_a_safe_folder_name_reads_nothing_outside_the_tree(tmp_path):
    body = (
        "```\ndefault_product: core\nproducts:\n  - { slug: core }\n  - { slug: ../outside }\n```\n"
    )
    profiles_root, content_root = _tree(tmp_path, body)
    _put(tmp_path, "outside", "claims.toml")
    _put(content_root, "outside", "claims.toml")
    rows = _rows(profiles_root, content_root)
    assert rows["../outside"]["status"] == "not-started" and rows["../outside"]["staged"] == []


def _tree_hash(*roots: Path) -> str:
    digest = hashlib.sha256()
    for root in roots:
        for path in sorted(root.rglob("*")):
            digest.update(str(path.relative_to(root)).encode())
            if path.is_file():
                digest.update(path.read_bytes())
    return digest.hexdigest()


def test_listing_writes_nothing(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _files(profiles_root, "gadget", SOURCES)
    _put(content_root, "acme", "knowledge-staging", "products", "gadget", "proof.toml")
    before = _tree_hash(profiles_root, content_root)
    entries = sorted(p.name for p in content_root.rglob("*"))
    for _ in range(2):
        product_status.product_statuses(
            "acme", profiles_root=profiles_root, content_root=content_root
        )
    assert _tree_hash(profiles_root, content_root) == before
    assert sorted(p.name for p in content_root.rglob("*")) == entries, "no lock or folder appeared"


def test_a_missing_content_root_is_not_created(tmp_path):
    profiles_root, _ = _tree(tmp_path)
    absent = tmp_path / "no-such-content"
    product_status.product_statuses("acme", profiles_root=profiles_root, content_root=absent)
    assert not absent.exists()
