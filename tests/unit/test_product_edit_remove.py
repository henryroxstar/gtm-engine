"""``product_declare.edit`` and ``product_declare.remove`` (PRD-075 A1-R11, A1-R12; test plan T26).

Same property as ``add``: not "the change happens" but **what else did not change**. An edit moves
one line, a removal drops one line (and swaps the default's value when asked), every other byte of
``PROFILE.md`` stays, and anything that cannot be proven by re-parsing with the reader a run uses
writes nothing at all. A removal that is refused removes nothing: the product's folder stays too.

All names are fictional (``acme`` / ``core`` / ``gadget`` / ``widget``).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from gtm_core import product_declare, run_scope
from gtm_core.locks import LockBusy, profile_lock
from gtm_core.run_scope import ScopeError

_REPO = Path(__file__).resolve().parents[2]

FLOW = """\
# Acme Corp

```
company:         Acme Corp
default_product: core
products:
  - { slug: core, name: Acme Core, capabilities: [api], flagship: true }
  - { slug: gadget, name: Acme Gadget, capabilities: [api], flagship: false }   # second
  - { slug: widget, name: Acme Widget, capabilities: [], flagship: false }
voice_style: friendly
```

Prose after the block.
"""

BLOCK_ENTRIES = """\
# Acme Corp

```yaml
company: Acme Corp
default_product: core
products:
  - slug: core
    name: Acme Core
  - slug: gadget
    name: Acme Gadget
```
"""

SOURCES = ("claims.toml", "proof.toml", "premise-vocab.toml", "angles.toml", "web-sweep.toml")


def _tree(tmp_path: Path, text: str | bytes = FLOW) -> tuple[Path, Path]:
    profiles_root, content_root = tmp_path / "profiles", tmp_path / "content"
    (profiles_root / "acme" / "knowledge").mkdir(parents=True)
    (profiles_root / "acme" / "knowledge" / "company.md").write_text("# Acme\n", encoding="utf-8")
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    (profiles_root / "acme" / "PROFILE.md").write_bytes(data)
    content_root.mkdir()
    return profiles_root, content_root


def _file(profiles_root: Path) -> Path:
    return profiles_root / "acme" / "PROFILE.md"


def _product_folder(profiles_root: Path, content_root: Path, slug: str) -> tuple[Path, Path]:
    live = profiles_root / "acme" / "products" / slug
    staged = content_root / "acme" / "knowledge-staging" / "products" / slug
    for folder in (live, staged):
        folder.mkdir(parents=True)
        for name in SOURCES:
            (folder / name).write_text('name = "x"\n', encoding="utf-8")
    return live, staged


def _edit(profiles_root, content_root, slug="gadget", **kw):
    return product_declare.edit(
        "acme", slug, profiles_root=profiles_root, content_root=content_root, **kw
    )


def _remove(profiles_root, content_root, slug="gadget", **kw):
    return product_declare.remove(
        "acme", slug, profiles_root=profiles_root, content_root=content_root, **kw
    )


def _changed_lines(before: str, after: str) -> list[tuple[str, str]]:
    """(old, new) for every line position that differs, asserting the line count is unchanged."""
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    assert len(old) == len(new), "an edit must not add or remove a line"
    return [(a, b) for a, b in zip(old, new, strict=True) if a != b]


def _refused(call, profiles_root) -> ScopeError:
    before = _file(profiles_root).read_bytes()
    with pytest.raises(ScopeError) as err:
        call()
    assert _file(profiles_root).read_bytes() == before, "a refusal must write nothing"
    return err.value


# --- edit: one line moves ------------------------------------------------------------------------


def test_edit_name_and_capabilities_change_only_that_entrys_line(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _edit(profiles_root, content_root, name="Acme Gadget Plus", capabilities=["api", "sso"])
    after = _file(profiles_root).read_text(encoding="utf-8")
    ((old, new),) = _changed_lines(FLOW, after)
    assert old.startswith("  - { slug: gadget,")
    assert new == (
        '  - { slug: "gadget", name: "Acme Gadget Plus", capabilities: ["api", "sso"], '
        "flagship: false }   # second\n"
    ), "the slug, the flagship flag and the trailing comment survive"
    parsed = run_scope._products_block(after)
    assert [p["slug"] for p in parsed["products"]] == ["core", "gadget", "widget"]
    assert parsed["default_product"] == "core"
    assert parsed["products"][1]["name"] == "Acme Gadget Plus"
    assert parsed["products"][1]["capabilities"] == ["api", "sso"]


def test_edit_name_alone_keeps_the_capabilities_and_capabilities_alone_keeps_the_name(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _edit(profiles_root, content_root, name="Gadget Two")
    entry = run_scope._products_block(_file(profiles_root).read_text("utf-8"))["products"][1]
    assert (entry["name"], entry["capabilities"]) == ("Gadget Two", ["api"])
    _edit(profiles_root, content_root, capabilities=[])
    entry = run_scope._products_block(_file(profiles_root).read_text("utf-8"))["products"][1]
    assert (entry["name"], entry["capabilities"]) == ("Gadget Two", []), "[] clears them"


def test_edit_keeps_the_default_products_flagship_flag(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _edit(profiles_root, content_root, slug="core", name="Acme Core Two")
    entry = run_scope._products_block(_file(profiles_root).read_text("utf-8"))["products"][0]
    assert entry["flagship"] is True and entry["name"] == "Acme Core Two"


HOSTILE = ['Gadget", flagship: true, slug: "evil', "a\nvoice_style: hacked", "x # y", "{z}", "*a"]


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_name_is_json_quoted_and_inert(tmp_path, name):
    profiles_root, content_root = _tree(tmp_path)
    _edit(profiles_root, content_root, name=name)
    after = _file(profiles_root).read_text(encoding="utf-8")
    parsed = run_scope._products_block(after)
    assert parsed["products"][1]["name"] == name.strip()
    assert parsed["products"][1]["slug"] == "gadget"
    assert parsed["products"][1]["flagship"] is False
    assert parsed["voice_style"] == "friendly"
    assert len(_changed_lines(FLOW, after)) == 1


def test_edit_refuses_what_add_refuses_and_writes_nothing(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    cases = [
        ({"name": "  "}, "product-name-invalid"),
        ({"name": "Has `tick`"}, "product-name-invalid"),
        ({"name": "x" * 81}, "product-name-invalid"),
        ({"capabilities": ["Not Valid"]}, "product-capability-invalid"),
        ({"name": "Acme Widget"}, "product-exists"),
        ({"name": "widget"}, "product-exists"),
        ({}, "product-edit-empty"),
    ]
    for kwargs, code in cases:
        err = _refused(lambda kw=kwargs: _edit(profiles_root, content_root, **kw), profiles_root)
        assert err.code == code, (kwargs, err.code)


def test_edit_may_keep_its_own_name(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    _edit(profiles_root, content_root, name="Acme Gadget", capabilities=["api", "sso"])
    entry = run_scope._products_block(_file(profiles_root).read_text("utf-8"))["products"][1]
    assert entry["capabilities"] == ["api", "sso"]


def test_edit_of_a_product_that_is_not_declared_is_refused(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    err = _refused(lambda: _edit(profiles_root, content_root, slug="nope", name="X"), profiles_root)
    assert err.code == "product-unknown"


def test_edit_cannot_change_the_slug(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    with pytest.raises(TypeError):
        _edit(profiles_root, content_root, new_slug="other", name="X")  # type: ignore[call-arg]


@pytest.mark.parametrize("call", ["edit", "remove"])
def test_a_block_that_cannot_be_proven_is_left_alone(tmp_path, call):
    """T26g: a malformed products block, and entries this writer does not edit line by line."""
    broken = FLOW.replace("products:\n", "products:\n  - { slug: core, name: [unclosed\n")
    for body in (broken, BLOCK_ENTRIES):
        profiles_root, content_root = _tree(tmp_path / call / str(hash(body)), body)
        _product_folder(profiles_root, content_root, "gadget")
        if call == "edit":
            err = _refused(lambda: _edit(profiles_root, content_root, name="New"), profiles_root)
        else:
            err = _refused(lambda: _remove(profiles_root, content_root), profiles_root)
        assert err.code == "product-update-unverified"
        assert (profiles_root / "acme" / "products" / "gadget" / "claims.toml").is_file(), (
            "a refused removal must remove nothing, the folder included"
        )


def test_crlf_files_keep_their_line_endings_and_mixed_ones_are_refused(tmp_path):
    profiles_root, content_root = _tree(tmp_path, FLOW.replace("\n", "\r\n").encode())
    _edit(profiles_root, content_root, name="Gadget Two")
    data = _file(profiles_root).read_bytes()
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
    mixed = tmp_path / "mixed"
    profiles_root, content_root = _tree(mixed, FLOW.replace("voice_style", "\r\nvoice_style"))
    err = _refused(lambda: _edit(profiles_root, content_root, name="X"), profiles_root)
    assert err.code in {"products-block-shape", "product-update-unverified"}


def test_edit_waits_for_nothing_when_a_run_holds_the_company(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    with profile_lock(content_root, "acme"):
        before = _file(profiles_root).read_bytes()
        with pytest.raises(LockBusy):
            _edit(profiles_root, content_root, name="X", wait=False)
        with pytest.raises(LockBusy):
            _remove(profiles_root, content_root, wait=False)
    assert _file(profiles_root).read_bytes() == before


def test_a_symlinked_profile_is_not_edited(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    real = tmp_path / "elsewhere.md"
    real.write_bytes(_file(profiles_root).read_bytes())
    _file(profiles_root).unlink()
    _file(profiles_root).symlink_to(real)
    with pytest.raises(ScopeError) as err:
        _edit(profiles_root, content_root, name="X")
    assert err.value.code == "profile-unreadable"
    assert real.read_text("utf-8") == FLOW


def test_a_failed_replace_leaves_the_old_file_and_no_temp(tmp_path, monkeypatch):
    profiles_root, content_root = _tree(tmp_path)
    before = _file(profiles_root).read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        _edit(profiles_root, content_root, name="Gadget Two")
    monkeypatch.undo()
    assert _file(profiles_root).read_bytes() == before
    assert {p.name for p in (profiles_root / "acme").iterdir()} == {"PROFILE.md", "knowledge"}


# --- remove: the entry, the folder and the staged candidates go; nothing else ---------------------


def test_remove_a_non_default_product_drops_its_line_folder_and_staged_candidates(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    live, staged = _product_folder(profiles_root, content_root, "gadget")
    other_live, other_staged = _product_folder(profiles_root, content_root, "widget")
    removed = _remove(profiles_root, content_root)
    after = _file(profiles_root).read_text(encoding="utf-8")
    gadget_line = next(line for line in FLOW.splitlines(keepends=True) if "slug: gadget" in line)
    assert after == FLOW.replace(gadget_line, "", 1), "one line gone, every other byte kept"
    parsed = run_scope._products_block(after)
    assert [p["slug"] for p in parsed["products"]] == ["core", "widget"]
    assert parsed["default_product"] == "core"
    assert not live.exists() and not staged.exists()
    assert other_live.is_dir() and other_staged.is_dir(), "another product's files stay"
    assert (profiles_root / "acme" / "knowledge" / "company.md").is_file()
    assert (removed.slug, removed.was_default, removed.default_product) == ("gadget", False, "core")
    assert removed.folder_removed and removed.staged_removed
    scope = run_scope.resolve("acme", product="core", profiles_root=profiles_root)
    assert isinstance(scope, run_scope.RunScope), "the company's runs still resolve"


def test_a_removed_product_leaves_no_folder_that_refuses_every_run(tmp_path):
    """The reason the folder goes: a folder for an unlisted product refuses the company's runs."""
    profiles_root, content_root = _tree(tmp_path)
    _product_folder(profiles_root, content_root, "gadget")
    _remove(profiles_root, content_root)
    facts = run_scope._load_facts("acme", profiles_root)
    assert facts.stray == []


def test_remove_the_default_needs_a_next_default_and_removes_nothing_without_one(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    live, _ = _product_folder(profiles_root, content_root, "core")
    err = _refused(lambda: _remove(profiles_root, content_root, slug="core"), profiles_root)
    assert err.code == "next-default-required"
    assert live.is_dir()
    for bad in ("core", "nope"):
        err = _refused(
            lambda b=bad: _remove(profiles_root, content_root, slug="core", next_default=b),
            profiles_root,
        )
        assert err.code == "next-default-unknown"
    assert live.is_dir()


def test_remove_the_default_with_next_default_swaps_only_that_value(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    live, _ = _product_folder(profiles_root, content_root, "core")
    removed = _remove(profiles_root, content_root, slug="core", next_default="widget")
    after = _file(profiles_root).read_text(encoding="utf-8")
    core_line = next(line for line in FLOW.splitlines(keepends=True) if "slug: core" in line)
    expected = FLOW.replace(core_line, "", 1).replace(
        "default_product: core\n", 'default_product: "widget"\n', 1
    )
    assert after == expected
    parsed = run_scope._products_block(after)
    assert parsed["default_product"] == "widget"
    assert [p["slug"] for p in parsed["products"]] == ["gadget", "widget"]
    assert not live.exists()
    assert (removed.was_default, removed.default_product) == (True, "widget")


def test_next_default_is_ignored_when_the_default_is_not_the_one_removed(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    removed = _remove(profiles_root, content_root, next_default="widget")
    parsed = run_scope._products_block(_file(profiles_root).read_text("utf-8"))
    assert parsed["default_product"] == "core" and removed.default_product == "core"


def test_the_last_product_cannot_be_removed(tmp_path):
    one = FLOW.replace(
        next(line for line in FLOW.splitlines(keepends=True) if "slug: gadget" in line), ""
    ).replace(next(line for line in FLOW.splitlines(keepends=True) if "slug: widget" in line), "")
    profiles_root, content_root = _tree(tmp_path, one)
    live, _ = _product_folder(profiles_root, content_root, "core")
    err = _refused(lambda: _remove(profiles_root, content_root, slug="core"), profiles_root)
    assert err.code == "last-product"
    assert live.is_dir()


def test_remove_of_a_product_that_is_not_declared_is_refused(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    err = _refused(lambda: _remove(profiles_root, content_root, slug="nope"), profiles_root)
    assert err.code == "product-unknown"


def test_remove_without_a_declared_default_needs_no_next_default(tmp_path):
    body = FLOW.replace("default_product: core\n", "")
    profiles_root, content_root = _tree(tmp_path, body)
    _remove(profiles_root, content_root, slug="core")
    parsed = run_scope._products_block(_file(profiles_root).read_text("utf-8"))
    assert [p["slug"] for p in parsed["products"]] == ["gadget", "widget"]
    assert "default_product" not in parsed


def test_remove_resumes_when_the_folder_is_already_gone(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    removed = _remove(profiles_root, content_root)
    assert not removed.folder_removed and not removed.staged_removed
    assert "gadget" not in _file(profiles_root).read_text("utf-8")


def test_a_symlinked_product_folder_is_refused_and_nothing_is_removed(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    (profiles_root / "acme" / "products").mkdir()
    (profiles_root / "acme" / "products" / "gadget").symlink_to(outside)
    err = _refused(lambda: _remove(profiles_root, content_root), profiles_root)
    assert err.code == "product-folder-unsafe"
    assert (outside / "keep.txt").read_text("utf-8") == "keep"


def test_a_failed_folder_removal_keeps_the_entry_so_the_call_can_be_repeated(tmp_path, monkeypatch):
    profiles_root, content_root = _tree(tmp_path)
    live, _ = _product_folder(profiles_root, content_root, "gadget")
    before = _file(profiles_root).read_bytes()
    import shutil

    def boom(*_a, **_k):
        raise OSError("busy")

    monkeypatch.setattr(shutil, "rmtree", boom)
    with pytest.raises(OSError):
        _remove(profiles_root, content_root)
    monkeypatch.undo()
    assert _file(profiles_root).read_bytes() == before
    _remove(profiles_root, content_root)
    assert not live.exists() and "gadget" not in _file(profiles_root).read_text("utf-8")


# --- the operator CLI is an adapter over the same writers -----------------------------------------


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "gtm_core.product_declare", *args],
        capture_output=True,
        text=True,
        cwd=_REPO,
        check=False,
    )


def test_cli_edit_and_remove_use_the_same_writers(tmp_path):
    profiles_root, content_root = _tree(tmp_path)
    roots = ["--profiles-root", str(profiles_root), "--content-root", str(content_root)]
    done = _cli("edit", "--profile", "acme", "--slug", "gadget", "--name", "Gadget Two", *roots)
    assert done.returncode == 0, done.stderr
    refused = _cli("edit", "--profile", "acme", "--slug", "nope", "--name", "X", *roots)
    assert refused.returncode == 2 and "product-unknown" in refused.stderr
    done = _cli("remove", "--profile", "acme", "--slug", "gadget", *roots)
    assert done.returncode == 0, done.stderr
    assert "gadget" not in _file(profiles_root).read_text("utf-8")
    refused = _cli("remove", "--profile", "acme", "--slug", "core", *roots)
    assert refused.returncode == 2 and "next-default-required" in refused.stderr
    ok = _cli("remove", "--profile", "acme", "--slug", "core", "--next-default", "widget", *roots)
    assert ok.returncode == 0, ok.stderr
    last = _cli("remove", "--profile", "acme", "--slug", "widget", *roots)
    assert last.returncode == 2 and "last-product" in last.stderr
