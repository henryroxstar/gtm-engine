"""A write under products/<slug>/ may not create a state a run refuses (issue #412).

Fictional names only (§R9)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core import run_scope

PROFILE = """\
```yaml
name: Acme Corp
default_product: core
products:
  - slug: core
    name: Acme Core
  - slug: widget-pro
    name: Widget Pro
```
"""


@pytest.fixture
def profiles_root(tmp_path: Path) -> Path:
    root = tmp_path / "profiles"
    (root / "acme" / "knowledge").mkdir(parents=True)
    (root / "acme" / "PROFILE.md").write_text(PROFILE, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("relpath", "code"),
    [
        ("products/ghost/claims.toml", "unlisted-product-folder"),
        ("products/widget-pro/voice.md", "product-overrides-tenant-fact"),
        ("products/widget-pro/mystery.toml", "unclassified-product-file"),
        ("products/Widget-Pro/voice.md", "product-slug-case"),
    ],
)
def test_refuses_what_a_run_would_refuse(profiles_root: Path, relpath: str, code: str) -> None:
    err = run_scope.write_refusal("acme", relpath, profiles_root=profiles_root)
    assert err is not None and err.code == code


@pytest.mark.parametrize(
    "relpath",
    [
        "knowledge/claims.toml",
        "products/widget-pro/claims.toml",
        "products/core/PRODUCT.md",
        "products/core/BRAND.toml",
        "products/core/references/guide.md",
        "products/core/claims.toml",  # the default's folder: no run reads or refuses it
        "products/ghost/PRODUCT.md",  # no prospecting file: not a stray folder
    ],
)
def test_allows_what_a_run_ignores_or_expects(profiles_root: Path, relpath: str) -> None:
    assert run_scope.write_refusal("acme", relpath, profiles_root=profiles_root) is None


def _fill(profiles_root: Path, names: list[str]) -> None:
    folder = profiles_root / "acme" / "products" / "widget-pro"
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_text('a = "b"\n', encoding="utf-8")


def test_completing_a_second_product_is_allowed(profiles_root: Path) -> None:
    """A run can name its product now, so finishing one no longer needs a guard."""
    _fill(profiles_root, ["claims.toml", "proof.toml", "premise-vocab.toml", "web-sweep.toml"])
    rel = "products/widget-pro/angles.toml"
    assert run_scope.write_refusal("acme", rel, profiles_root=profiles_root) is None


def test_the_unattended_argument_is_gone() -> None:
    import inspect

    for fn in (run_scope.write_refusal, ks.stage, ks.promote):
        assert "unattended" not in inspect.signature(fn).parameters, fn.__qualname__


def test_an_existing_bad_file_does_not_block_a_good_write(profiles_root: Path) -> None:
    _fill(profiles_root, [])
    (profiles_root / "acme/products/widget-pro/voice.md").write_text("x", encoding="utf-8")
    assert (
        run_scope.write_refusal(
            "acme", "products/widget-pro/claims.toml", profiles_root=profiles_root
        )
        is None
    )


# ── knowledge_staging: the write verbs carry the guard ─────────────────────────

from datetime import date  # noqa: E402

from gtm_core import knowledge_staging as ks  # noqa: E402

_TODAY = date(2026, 10, 27)


def test_stage_cannot_turn_a_resolving_company_into_a_refusing_one(
    profiles_root: Path, tmp_path: Path
) -> None:
    content_root = tmp_path / "content"
    assert isinstance(run_scope.resolve("acme", profiles_root=profiles_root), run_scope.RunScope)
    for topic in ("products/ghost/claims.toml", "products/widget-pro/voice.md"):
        with pytest.raises(run_scope.ScopeError):
            ks.stage(content_root, "acme", topic, 'a = "b"\n', profiles_root=profiles_root)
    assert isinstance(run_scope.resolve("acme", profiles_root=profiles_root), run_scope.RunScope)


def test_promote_rechecks_a_candidate_staged_before_the_rule(
    profiles_root: Path, tmp_path: Path
) -> None:
    content_root = tmp_path / "content"
    staged = ks.staging_dir(content_root, "acme") / "products/ghost/claims.toml"
    staged.parent.mkdir(parents=True)
    staged.write_text('a = "b"\n', encoding="utf-8")  # landed before this fix
    with pytest.raises(run_scope.ScopeError):
        ks.promote(profiles_root, content_root, "acme", "products/ghost/claims.toml", today=_TODAY)
    assert not (profiles_root / "acme/products/ghost/claims.toml").exists()


def test_default_product_reference_still_promotes(profiles_root: Path, tmp_path: Path) -> None:
    content_root = tmp_path / "content"
    topic = "products/core/references/guide.md"
    ks.stage(
        content_root,
        "acme",
        topic,
        "---\nsource: manual\n---\n# Guide\n",
        profiles_root=profiles_root,
    )
    ks.promote(profiles_root, content_root, "acme", topic, today=_TODAY)
    assert (profiles_root / "acme/products/core/references/guide.md").is_file()


def test_stage_products_topic_without_root_refuses(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="explicit profiles_root"):
        ks.stage(tmp_path / "content", "acme", "products/widget-pro/claims.toml", 'a = "b"\n')


def test_stage_with_a_product_and_no_root_never_reads_a_default_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a decoy tree that declares the product: if stage() fell back to it, it would be read
    decoy = tmp_path / "decoy" / "acme"
    decoy.mkdir(parents=True)
    (decoy / "PROFILE.md").write_text(PROFILE, encoding="utf-8")
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(decoy.parent))

    def _boom(*a: object, **k: object) -> None:
        raise AssertionError("read a PROFILE.md from the process-default root")

    monkeypatch.setattr(run_scope, "_load_facts", _boom)
    with pytest.raises(ValueError, match="explicit profiles_root"):
        ks.stage(tmp_path / "content", "acme", "claims.toml", 'a = "b"\n', product="widget-pro")
