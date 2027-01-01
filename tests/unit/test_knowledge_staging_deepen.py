"""Unit tests for PRD-111 PD-R2: anti-clobber manifest, batch promote rollback, PRODUCT.md & Wave-4 matrix.

All fixtures use synthetic fictional names and `.example` domains (§R4/§R9).
"""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.onboard import card_save
from agent.onboard import render as onboard_render
from agent.onboard import staging as onboard_staging
from gtm_core import knowledge_staging as ks
from gtm_core import product_manifest, run_scope
from gtm_core.messaging import matrix_view, regenerate

REPO_TEMPLATE_MATRIX = (
    Path(__file__).resolve().parents[2] / "profiles" / "_template" / "knowledge" / "hook-matrix.md"
)

_PREMISE = """schema = 1
[premise.vpc-gate]
claim = "VPC policy gate"
min_distinct = 1
terms = ["envoy", "opa"]
"""

_CLAIMS = """[[claim]]
id = "sub5ms"
group = "latency"
status = "conditional"
statement = "Enforces policy checks inside customer VPC in under 5ms."
source = "https://harborline.example/arch"
"""

_PROOF = """[[proof]]
id = "hma-guide"
kind = "anchor"
figure_kind = "none"
statement = "HMA Cloud Controls Guide mandates verifiable runtime isolation."
source = "https://hma.example/guide"
"""

_ANGLES = """[[angle]]
id = "ciso-vpc"
seat = "security"
premise = "vpc-gate"
claim = "sub5ms"
proof = "hma-guide"
opener_kind = "account-event"
summary = "Enforce runtime policy inside VPC with zero payload egress."
status = "draft"
"""


def _seed_day0_profile(tmp_path: Path) -> tuple[Path, Path, Path, SimpleNamespace]:
    profiles_root = tmp_path / "profiles"
    content_root = tmp_path / "content"
    profiles_root.mkdir(parents=True, exist_ok=True)
    content_root.mkdir(parents=True, exist_ok=True)
    cfg = SimpleNamespace(
        profiles_root=profiles_root,
        content_root=content_root,
        repo_root=Path(__file__).resolve().parents[2],
        is_workspace=False,
    )
    draft = {
        "source": {"type": "url", "value": "https://harborline.example", "crawled_pages": 2},
        "confidence": "medium",
        "company": {
            "name": "Harborline Cloud",
            "slug": "harborline",
            "brand_name": "Harborline",
            "description": "Zero-egress runtime policy engine for regulated cloud workloads.",
            "markets": ["Singapore", "Australia"],
            "social_handle": "https://linkedin.com/company/harborline",
        },
        "voice": {
            "tone": "Direct and technical.",
            "principles": ["Short sentences.", "Evidence first.", "Active voice."],
            "ban_list": ["synergy"],
            "examples": [],
        },
        "icp": {
            "personas": [
                {"title": "CISO", "pain_points": ["audit drift"], "goals": ["zero egress"]}
            ],
            "verticals": ["Regional banks", "Payment processors"],
            "company_size": "200-2000",
        },
        "competitors": [
            {"name": "Crestview Policy", "differentiator": "We run inside customer VPC."}
        ],
        "pillars": ["VPC security", "Runtime controls"],
        "products": [
            {
                "name": "Acme Deploy",
                "slug": "acme-deploy",
                "flagship": True,
                "description": "Runtime policy sidecar for regulated workloads.",
                "technical_notes": "Zero-egress sidecar.",
                "capabilities": ["prospect"],
                "use_cases": ["Policy enforcement"],
                "source_pages": [],
                "references": [],
            }
        ],
        "brand": {"palette": ["#0F172A", "#2563EB"], "assets_note": "Clean enterprise palette."},
        "gaps": [],
    }
    files = onboard_render(
        draft,
        today=date(2026, 11, 1),
        template_knowledge_dir=REPO_TEMPLATE_MATRIX.parent,
    )
    draft_id, staged_dir = onboard_staging.stage(
        "harborline",
        files,
        cfg,
        company_name="Harborline Cloud",
        draft=draft,
    )
    live_dir = onboard_staging.promote("harborline", draft_id, staged_dir, draft, cfg)
    shutil.copy2(REPO_TEMPLATE_MATRIX, live_dir / "knowledge" / "hook-matrix.md")
    return profiles_root, content_root, live_dir, cfg


def test_pdt4_anti_clobber_batch_promote_and_matrix_regen(tmp_path):
    """PD-T4.1: promote --all keeps .rendered_manifest.json intact, regenerates hook-matrix, and
    prevents subsequent card_save from clobbering deepened icp-scoring.toml."""
    profiles_root, content_root, live_dir, cfg = _seed_day0_profile(tmp_path)
    manifest_path = live_dir / ".rendered_manifest.json"
    manifest_before = manifest_path.read_bytes()

    deep_icp = (
        "[[cohort]]\nname = 'payments'\nweight = 50\nkeywords = ['payments']\n"
        "description_keywords = ['payment gateway']\n"
    )
    deep_product = (
        "# Acme Deploy\n\nDeepened product architecture notes for enterprise VPC teams.\n"
    )

    ks.stage(content_root, "harborline", "icp-scoring.toml", deep_icp)
    ks.stage(content_root, "harborline", "premise-vocab.toml", _PREMISE)
    ks.stage(content_root, "harborline", "claims.toml", _CLAIMS)
    ks.stage(content_root, "harborline", "proof.toml", _PROOF)
    ks.stage(content_root, "harborline", "angles.toml", _ANGLES)
    ks.stage(
        content_root,
        "harborline",
        "PRODUCT.md",
        deep_product,
        product="acme-deploy",
        profiles_root=profiles_root,
    )

    res = ks.promote_all(
        profiles_root, content_root, "harborline", today=date(2026, 12, 4), source="wave-1-4"
    )
    assert manifest_path.read_bytes() == manifest_before
    assert res.hook_matrix.get("company") == "regenerated"

    matrix_text = (live_dir / "knowledge" / "hook-matrix.md").read_text(encoding="utf-8")
    assert matrix_text.splitlines()[0].startswith(matrix_view.BANNER_MARK)
    assert "Enforce runtime policy inside VPC" in matrix_text
    assert "Deepened product architecture notes" in (
        live_dir / "products" / "acme-deploy" / "PRODUCT.md"
    ).read_text(encoding="utf-8")

    # Subsequent card save editing ICP verticals MUST skip deepened icp-scoring.toml
    save_res = card_save.update_structured_profile(
        live_dir,
        {"icp": {"verticals": ["Regional banks", "Insurers"]}},
        cfg=cfg,
        content_root=content_root,
        today=date(2026, 12, 4),
    )
    skipped_files = [f for bucket in save_res.skipped for f in bucket["files"]]
    assert "knowledge/icp-scoring.toml" in skipped_files
    assert "payment gateway" in (live_dir / "knowledge" / "icp-scoring.toml").read_text(
        encoding="utf-8"
    )


def test_pdt4_alphabetical_single_file_promotion_and_hand_authored_guard(tmp_path):
    """PD-T4.2: Web-App alphabetical promotion returns pending until final Wave-4 sibling promotes,
    while a genuine hand-authored hook-matrix.md still refuses overwrite."""
    profiles_root, content_root, live_dir, _cfg = _seed_day0_profile(tmp_path)
    for name, body in (
        ("angles.toml", _ANGLES),
        ("claims.toml", _CLAIMS),
        ("premise-vocab.toml", _PREMISE),
        ("proof.toml", _PROOF),
    ):
        ks.stage(content_root, "harborline", name, body)

    statuses = []
    for name in ("angles.toml", "claims.toml", "premise-vocab.toml", "proof.toml"):
        ks.promote(profiles_root, content_root, "harborline", name, today=date(2026, 12, 4))
        statuses.append(
            regenerate.after_promote(
                "harborline", name, profiles_root=profiles_root, content_root=content_root
            )
        )
    assert statuses == ["pending", "pending", "pending", "regenerated"]
    assert (
        (live_dir / "knowledge" / "hook-matrix.md")
        .read_text(encoding="utf-8")
        .startswith(matrix_view.BANNER_MARK)
    )

    # Genuine hand-authored matrix (differs from _template and manifest) still refuses overwrite
    hand_authored = "# Hand-authored Matrix\n\nCurated by founder.\n"
    (live_dir / "knowledge" / "hook-matrix.md").write_text(hand_authored, encoding="utf-8")
    ks.stage(content_root, "harborline", "angles.toml", _ANGLES + "\n# edit\n")
    ks.promote(profiles_root, content_root, "harborline", "angles.toml", today=date(2026, 12, 4))
    failed = regenerate.after_promote(
        "harborline", "angles.toml", profiles_root=profiles_root, content_root=content_root
    )
    assert failed == "failed"
    assert (live_dir / "knowledge" / "hook-matrix.md").read_text(encoding="utf-8") == hand_authored


def test_pdt4_atomic_rollback_on_corrupt_toml_and_generated_banner_no_frontmatter(tmp_path):
    """PD-T4.3: promote --all rolls back atomically on corrupt TOML; generated banner skips frontmatter."""
    profiles_root, content_root, live_dir, _cfg = _seed_day0_profile(tmp_path)
    icp_before = (live_dir / "knowledge" / "icp-scoring.toml").read_text(encoding="utf-8")

    ks.stage(
        content_root,
        "harborline",
        "icp-scoring.toml",
        "[[cohort]]\nname = 'ok'\nweight = 50\nkeywords = ['ok']\n",
    )
    ks.stage(content_root, "harborline", "claims.toml", "[[claim]\nnot valid toml = [")

    with pytest.raises(ValueError, match="not valid TOML"):
        ks.promote_all(profiles_root, content_root, "harborline", today=date(2026, 12, 4))

    assert (live_dir / "knowledge" / "icp-scoring.toml").read_text(encoding="utf-8") == icp_before
    assert len(ks.list_staged(content_root, "harborline")) == 2

    # Generated-banner hook-matrix.md promoted directly keeps banner on line 1 (no frontmatter prepend)
    banner_matrix = f"{matrix_view.BANNER}\n\n# Matrix\n"
    ks.stage(content_root, "harborline", "hook-matrix.md", banner_matrix)
    ks.promote(profiles_root, content_root, "harborline", "hook-matrix.md", today=date(2026, 12, 4))
    assert (live_dir / "knowledge" / "hook-matrix.md").read_text(encoding="utf-8") == banner_matrix


def test_pdt5_product_md_staging_on_default_product_and_dot_segment_filter(tmp_path):
    """PD-T5: PRODUCT.md stage/list/diff/promote works on default product; other topics refuse; dot-dirs ignored."""
    profiles_root, content_root, live_dir, _cfg = _seed_day0_profile(tmp_path)
    assert product_manifest.classify("PRODUCT.md") == "not-product-file"

    # Stage PRODUCT (no extension) on default product 'acme-deploy'
    staged = ks.stage(
        content_root,
        "harborline",
        "PRODUCT",
        "# Acme Deploy\n\nUpdated default product spec.\n",
        product="acme-deploy",
        profiles_root=profiles_root,
    )
    assert staged.name == "PRODUCT.md"

    # Dot-prefixed scratch files inside knowledge-staging are ignored by list_staged()
    dot_file = ks.staging_dir(content_root, "harborline") / ".work" / "scratch.md"
    dot_file.parent.mkdir(parents=True, exist_ok=True)
    dot_file.write_text("# scratch\n", encoding="utf-8")

    listed = ks.list_staged(
        content_root, "harborline", product="acme-deploy", profiles_root=profiles_root
    )
    assert listed == ["products/acme-deploy/PRODUCT"]

    diff_text = ks.diff(
        profiles_root, content_root, "harborline", "PRODUCT.md", product="acme-deploy"
    )
    assert "Updated default product spec." in diff_text

    target = ks.promote(
        profiles_root,
        content_root,
        "harborline",
        "PRODUCT.md",
        today=date(2026, 12, 4),
        product="acme-deploy",
    )
    assert target == live_dir / "products" / "acme-deploy" / "PRODUCT.md"
    assert "Updated default product spec." in target.read_text(encoding="utf-8")

    # Non-PRODUCT.md topic on default product still refuses with product-is-default
    with pytest.raises(run_scope.ScopeError) as exc_info:
        ks.stage(
            content_root,
            "harborline",
            "icp-personas.md",
            "# Personas\n",
            product="acme-deploy",
            profiles_root=profiles_root,
        )
    assert exc_info.value.code == "product-is-default"


def test_rt08_rt10_symlink_refusal_dedupe_diff_all_and_cli_promote(tmp_path, capsys):
    """Regressions: symlink in staging refused; icp-personas + icp-personas.md deduped;
    diff --all & promote --all CLI paths work cleanly; manifest-only hook-matrix is replaceable."""
    profiles_root, content_root, live_dir, _cfg = _seed_day0_profile(tmp_path)

    # RT-08: symlink inside knowledge-staging is refused by both promote and promote_all
    secret = tmp_path / "outside.txt"
    secret.write_text("leaked-secret", encoding="utf-8")
    staged_link = ks.staging_dir(content_root, "harborline") / "voice.md"
    staged_link.parent.mkdir(parents=True, exist_ok=True)
    staged_link.symlink_to(secret)
    with pytest.raises(ValueError, match="symlink"):
        ks.promote(profiles_root, content_root, "harborline", "voice.md", today=date(2026, 12, 4))
    with pytest.raises(ValueError, match="symlink"):
        ks.promote_all(profiles_root, content_root, "harborline", today=date(2026, 12, 4))
    staged_link.unlink()

    # RT-10 + diff_all + CLI promote --all
    ks.stage(
        content_root,
        "harborline",
        "icp-personas.md",
        "# ICP Personas\n\n- VP Platform\n- Head of Risk\n- CISO\n- CTO\n",
    )
    diffs = ks.diff_all(profiles_root, content_root, "harborline")
    assert "icp-personas" in diffs and "VP Platform" in diffs["icp-personas"]

    res = ks.promote_all(
        profiles_root,
        content_root,
        "harborline",
        today=date(2026, 12, 4),
        topics=["icp-personas", "icp-personas.md"],
    )
    assert len(res.promoted) == 1

    # CLI diff --all and promote --all
    ks.stage(
        content_root,
        "harborline",
        "buyer-journey.md",
        "# Journey\n\n- Eval\n- PoV\n- Sign\n- Live\n",
    )
    rc_diff = ks.main(
        [
            "diff",
            "--profile",
            "harborline",
            "--all",
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    assert rc_diff == 0
    assert "buyer-journey" in capsys.readouterr().out
    rc_prom = ks.main(
        [
            "promote",
            "--profile",
            "harborline",
            "--all",
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    assert rc_prom == 0
    assert "promoted" in capsys.readouterr().out
