"""Unit tests for PRD 2026-10-26: Multi-Product Guided Intake (R1-R7)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core import knowledge_staging as ks
from gtm_core import messaging_intake as mi
from gtm_core import run_scope
from gtm_core.messaging import cli as messaging_cli


def _setup_multi_product_profile(tmp_path: Path) -> tuple[Path, Path]:
    profiles_root = tmp_path / "profiles"
    content_root = tmp_path / "content"
    acme_dir = profiles_root / "acme"
    (acme_dir / "knowledge").mkdir(parents=True, exist_ok=True)
    (acme_dir / "products" / "widget-pro").mkdir(parents=True, exist_ok=True)
    (acme_dir / "PROFILE.md").write_text(
        """\
```yaml
name: Acme Corp
default_product: core
products:
  - slug: core
    name: Acme Core
    flagship: true
  - slug: widget-pro
    name: Widget Pro
```
""",
        encoding="utf-8",
    )
    (acme_dir / "products" / "widget-pro" / "PRODUCT.md").write_text(
        "---\nsource: manual\nrefreshed: 2026-10-26\nreview: 90d\n---\n# Widget Pro\n",
        encoding="utf-8",
    )
    return profiles_root, content_root


SAMPLE_PRODUCT_INTAKE = """\
# Messaging & Hook Intake — Widget Pro

## 1. Target Seats & Pains

### Seat: dev-lead
- **Title / Persona:** Lead Developer, Architect
- **Lead Pain:** Integrating custom auth logic per agent framework.
- **Gain:** One unified gateway boundary.
- **Forbidden Pains:** Budget approvals
- **Register:** technical

---

## 2. Capabilities & Claims

### Claim: widget-inline-boundary
- **Group:** security
- **Status:** verified
- **Statement:** The boundary sits inline with zero code rewrites.
- **Source:** products/widget-pro/PRODUCT.md:5
- **Do Not Say:** magic, instant
- **Boundary:** false

---

## 3. Proof Points & Benchmarks

### Proof: widget-latency-anchor
- **Kind:** anchor
- **Market:** global
- **Figure Kind:** none
- **Statement:** Measured overhead is under 3 milliseconds per call.
- **Source:** products/widget-pro/PRODUCT.md:5
- **Binding:** true

---

## 4. Narrative Angles & Hooks

### Angle: zero-rewrite-widget
- **Seat:** dev-lead
- **Premise:** zero-rewrite
- **Claim:** widget-inline-boundary
- **Proof:** widget-latency-anchor
- **Opener Kind:** account-event
- **Summary:** Inline boundary with zero rewrite.
- **Status:** draft
- **Give-First Gift CTA:** 1-page architecture teardown
"""


def test_resolve_product_topic_normalizes_bare_and_prefixed(tmp_path: Path) -> None:
    profiles_root, _ = _setup_multi_product_profile(tmp_path)
    assert (
        ks.resolve_product_topic("acme", "claims.toml", None, profiles_root=profiles_root)
        == "claims.toml"
    )
    assert (
        ks.resolve_product_topic("acme", "claims.toml", "widget-pro", profiles_root=profiles_root)
        == "products/widget-pro/claims.toml"
    )
    assert (
        ks.resolve_product_topic(
            "acme", "products/widget-pro/claims.toml", "widget-pro", profiles_root=profiles_root
        )
        == "products/widget-pro/claims.toml"
    )
    assert (
        ks.resolve_product_topic("acme", "claims.toml", "Widget Pro", profiles_root=profiles_root)
        == "products/widget-pro/claims.toml"
    )


def test_resolve_product_topic_refuses_default_product(tmp_path: Path) -> None:
    profiles_root, _ = _setup_multi_product_profile(tmp_path)
    with pytest.raises(run_scope.ScopeError) as exc_info:
        ks.resolve_product_topic("acme", "claims.toml", "core", profiles_root=profiles_root)
    assert exc_info.value.code == "product-is-default"


def test_resolve_product_topic_refuses_unknown_product(tmp_path: Path) -> None:
    profiles_root, _ = _setup_multi_product_profile(tmp_path)
    with pytest.raises(run_scope.ScopeError) as exc_info:
        ks.resolve_product_topic("acme", "claims.toml", "nonexistent", profiles_root=profiles_root)
    assert exc_info.value.code == "product-unknown"


def test_resolve_product_topic_refuses_other_product_prefix(tmp_path: Path) -> None:
    profiles_root, _ = _setup_multi_product_profile(tmp_path)
    with pytest.raises(ValueError, match="does not belong to product"):
        ks.resolve_product_topic(
            "acme", "products/other-slug/claims.toml", "widget-pro", profiles_root=profiles_root
        )


@pytest.mark.parametrize("tenant_wide_topic", ["voice.md", "voice-bans.txt", "company.md"])
def test_resolve_product_topic_refuses_tenant_wide_file(
    tmp_path: Path, tenant_wide_topic: str
) -> None:
    profiles_root, _ = _setup_multi_product_profile(tmp_path)
    with pytest.raises(run_scope.ScopeError) as exc_info:
        ks.resolve_product_topic(
            "acme", tenant_wide_topic, "widget-pro", profiles_root=profiles_root
        )
    assert exc_info.value.code == "product-overrides-tenant-fact"


def test_knowledge_staging_product_lifecycle_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profiles_root, content_root = _setup_multi_product_profile(tmp_path)
    candidate = tmp_path / "premise-vocab.toml"
    candidate.write_text(
        '[[premise]]\nid = "zero-rewrite"\nlabel = "Zero rewrite"\n',
        encoding="utf-8",
    )

    rc = ks.main(
        [
            "stage",
            "--profile",
            "acme",
            "--product",
            "widget-pro",
            "--topic",
            "premise-vocab.toml",
            "--from",
            str(candidate),
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    assert rc == 0
    staged_file = (
        content_root
        / "acme"
        / "knowledge-staging"
        / "products"
        / "widget-pro"
        / "premise-vocab.toml"
    )
    assert staged_file.is_file()
    assert not (content_root / "acme" / "knowledge-staging" / "premise-vocab.toml").exists()

    capsys.readouterr()
    rc = ks.main(
        [
            "diff",
            "--profile",
            "acme",
            "--product",
            "widget-pro",
            "--topic",
            "premise-vocab.toml",
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    assert rc == 0
    diff_out = capsys.readouterr().out
    assert "staged/products/widget-pro/premise-vocab.toml" in diff_out

    rc = ks.main(
        [
            "promote",
            "--profile",
            "acme",
            "--product",
            "widget-pro",
            "--topic",
            "premise-vocab.toml",
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    assert rc == 0
    live_file = profiles_root / "acme" / "products" / "widget-pro" / "premise-vocab.toml"
    assert live_file.is_file()
    assert "# refreshed:" in live_file.read_text(encoding="utf-8")
    assert not (profiles_root / "acme" / "knowledge" / "premise-vocab.toml").exists()


def test_knowledge_staging_list_filters_by_product(tmp_path: Path) -> None:
    profiles_root, content_root = _setup_multi_product_profile(tmp_path)
    ks.stage(
        content_root,
        "acme",
        "company",
        "---\nsource: manual\n---\n# Company\n",
        profiles_root=profiles_root,
    )
    ks.stage(
        content_root,
        "acme",
        "claims.toml",
        '[[claim]]\nid = "c1"\n',
        product="widget-pro",
        profiles_root=profiles_root,
    )
    all_staged = ks.list_staged(content_root, "acme", profiles_root=profiles_root)
    assert "company" in all_staged
    assert "products/widget-pro/claims.toml" in all_staged

    prod_staged = ks.list_staged(
        content_root, "acme", product="widget-pro", profiles_root=profiles_root
    )
    assert prod_staged == ["products/widget-pro/claims.toml"]


def test_messaging_intake_stage_refuses_default_product(tmp_path: Path) -> None:
    profiles_root, content_root = _setup_multi_product_profile(tmp_path)
    intake_file = tmp_path / "intake.md"
    intake_file.write_text(SAMPLE_PRODUCT_INTAKE, encoding="utf-8")

    with pytest.raises(run_scope.ScopeError) as exc_info:
        mi.stage_intake(
            "acme",
            intake_file,
            content_root=content_root,
            profiles_root=profiles_root,
            product="core",
            auto_backup=False,
        )
    assert exc_info.value.code == "product-is-default"


def test_messaging_intake_stage_refuses_candidate_bans_for_product(tmp_path: Path) -> None:
    profiles_root, content_root = _setup_multi_product_profile(tmp_path)
    intake_file = tmp_path / "intake-with-bans.md"
    intake_file.write_text(
        SAMPLE_PRODUCT_INTAKE
        + "\n---\n\n## 5. Offer Ladder & Value Equation\n\n### Offer: ladder\n"
        + "- **Touch 1 Offers:** 1-page architecture teardown\n"
        + "- **Internal Quota Bans:** book a demo today\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="voice-bans.txt is a company-wide file"):
        mi.stage_intake(
            "acme",
            intake_file,
            content_root=content_root,
            profiles_root=profiles_root,
            product="widget-pro",
            auto_backup=False,
        )


def test_describe_product_readiness_plain_words_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profiles_root, content_root = _setup_multi_product_profile(tmp_path)
    prod_dir = profiles_root / "acme" / "products" / "widget-pro"
    (prod_dir / "web-sweep.toml").write_text('[queries]\nterms = ["gateway"]\n', encoding="utf-8")

    intake_file = tmp_path / "intake.md"
    intake_file.write_text(SAMPLE_PRODUCT_INTAKE, encoding="utf-8")
    mi.stage_intake(
        "acme",
        intake_file,
        content_root=content_root,
        profiles_root=profiles_root,
        product="widget-pro",
        auto_backup=False,
    )

    lines = mi.describe_product_readiness(
        "acme", "widget-pro", profiles_root=profiles_root, content_root=content_root
    )
    joined = "\n".join(lines)
    assert "Ready in live corpus (1/6): web-sweep.toml" in joined
    assert "Staged awaiting approval (3): claims.toml, proof.toml, angles.toml" in joined
    assert "premise-vocab.toml" in joined
    assert "hook-matrix.md" in joined

    capsys.readouterr()
    mi.main(
        [
            "readiness",
            "--profile",
            "acme",
            "--product",
            "widget-pro",
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    cli_out = capsys.readouterr().out
    assert "Product readiness for acme / widget-pro" in cli_out


def test_messaging_intake_cli_stage_prints_product_commands_and_readiness(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profiles_root, content_root = _setup_multi_product_profile(tmp_path)
    intake_file = tmp_path / "intake.md"
    intake_file.write_text(SAMPLE_PRODUCT_INTAKE, encoding="utf-8")

    mi.main(
        [
            "stage",
            "--profile",
            "acme",
            "--product",
            "widget-pro",
            "--file",
            str(intake_file),
            "--no-backup",
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    out = capsys.readouterr().out
    assert "--product widget-pro --topic products/widget-pro/claims.toml" in out
    assert "gtm_core.messaging matrix --profile acme --product widget-pro" in out
    assert "gtm_core.messaging check --profile acme --product widget-pro" in out
    assert "Product readiness for acme / widget-pro" in out


def test_learn_skill_template_threads_product_flag() -> None:
    root = Path(__file__).resolve().parents[2]
    for rel in ("plugin/skills/learn/body_template.md", "plugin/skills/learn/SKILL.md"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "knowledge_staging stage --profile <active> [--product <slug>]" in text
        assert "knowledge_staging diff --profile <active> [--product <slug>]" in text
        assert "knowledge_staging promote --profile <active> [--product <slug>]" in text
        assert "messaging_intake stage --profile <active> [--product <slug>]" in text
        assert "messaging_intake readiness --profile <active> --product <slug>" in text


def test_confine_matrix_target_refuses_outside_product_dir(tmp_path: Path) -> None:
    profiles_root, _ = _setup_multi_product_profile(tmp_path)
    prod_dir = profiles_root / "acme" / "products" / "widget-pro"
    for fname in (
        "angles.toml",
        "claims.toml",
        "proof.toml",
        "premise-vocab.toml",
        "web-sweep.toml",
    ):
        (prod_dir / fname).write_text('key = "val"\n', encoding="utf-8")

    inside = prod_dir / "hook-matrix.md"
    outside = profiles_root / "acme" / "knowledge" / "hook-matrix.md"

    # Inside products/widget-pro/ succeeds:
    messaging_cli._confine_matrix_target(inside, profiles_root, "acme", "widget-pro")

    # Outside products/widget-pro/ (e.g. company-wide knowledge/) raises RegistryError:
    from gtm_core.messaging import registry

    with pytest.raises(registry.RegistryError, match="refusing to write"):
        messaging_cli._confine_matrix_target(outside, profiles_root, "acme", "widget-pro")
