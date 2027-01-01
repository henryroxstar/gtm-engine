"""Unit tests for gtm_core.profile_readiness (PRD-111 PD-R1: PD-T1, PD-T2, PD-T3).

All fixtures use synthetic fictional company names and `.example` domains (§R4/§R9).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import date
from pathlib import Path

from gtm_core import knowledge_meta as km
from gtm_core import knowledge_staging as ks
from gtm_core import profile_readiness as pr
from gtm_core.messaging import matrix_view, registry

REPO_TEMPLATE = Path(__file__).resolve().parents[2] / "profiles" / "_template" / "knowledge"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _md(body: str, refreshed: str = "2026-11-20") -> str:
    return f"---\nsource: research\nrefreshed: {refreshed}\nreview: 90d\n---\n{body}\n"


def _build_deep_profile(
    profiles_root: Path, slug: str = "harborline", *, with_internal: bool = False
) -> Path:
    pdir = profiles_root / slug
    kdir = pdir / "knowledge"
    _write(
        pdir / "PROFILE.md",
        f"# {slug}\ncompany: Harborline Cloud\nwebsite: https://harborline.example\n"
        "target_markets: SG, AU\ndefault_product: core\nproducts:\n  - { slug: core, name: Core }\n",
    )
    _write(
        kdir / "icp-personas.md",
        _md(
            "# ICP Personas\n\n"
            "Primary buyer is VP of Risk Engineering at mid-market payment processors.\n"
            "Secondary buyer is Head of Platform Security owning production policy gates.\n"
            "Economic buyer is Chief Risk Officer approving annual controls budgets.\n"
            "Pain is manual audit evidence collection across multi-region cloud workloads.\n"
        ),
    )
    _write(
        kdir / "icp-scoring.toml",
        "# refreshed: 2026-11-20  source: wave-1\n"
        "[[cohort]]\nname = 'payments'\nweight = 45\nkeywords = ['payments']\n"
        "description_keywords = ['payment gateway']\n\n"
        "[exclude]\nindustry_keywords = ['staffing']\n\n"
        "[intent]\nhigh_threshold = 70\nhigh_bonus = 15\ntopics = ['Policy Enforcement']\n",
    )
    _write(
        kdir / "scorecard.toml",
        "# refreshed: 2026-11-20  source: wave-1\n"
        "ceiling = 100\nrequired_inputs = ['stack']\nbottom_tier = 'C'\n"
        "[tiers]\nA = 75\nB = 50\nC = 0\n"
        "[[axis]]\nname = 'fit'\nmax_points = 100\ninput = 'stack'\n",
    )
    _write(
        kdir / "regulators.toml",
        "# refreshed: 2026-11-20  source: wave-2\nschema = 1\n"
        "[[body]]\nname = 'Harbor Monetary Authority'\nkind = 'regulator'\n"
        "domains = ['hma.example']\naliases = ['HMA']\nverified = true\n",
    )
    _write(
        kdir / "strategic-accounts.toml",
        "# refreshed: 2026-11-20  source: wave-2\n"
        "[[account]]\nname = 'Meridian Clearing'\ndomains = ['meridian-clearing.example']\n",
    )
    _write(
        kdir / "buyer-journey.md",
        _md(
            "# Buyer Journey\n\n"
            "Trigger is a failed third-party audit or upcoming regulatory deadline.\n"
            "Technical evaluation runs a 2-week sandbox replay on staging workloads.\n"
            "Security review validates zero-egress deployment inside customer VPC.\n"
            "Procurement signs an annual enterprise subscription with SLA terms.\n"
        ),
    )
    _write(
        kdir / "competitors.toml",
        "# refreshed: 2026-11-20  source: wave-4\nschema = 1\n"
        "[[competitor]]\nname = 'Crestview Policy'\ntier = 'direct'\n"
        "domains = ['crestview-policy.example']\nstatus = 'active'\n",
    )
    _write(
        kdir / "competitive-positioning.md",
        _md(
            "# Competitive Positioning\n\n"
            "Crestview Policy operates as a cloud-only SaaS proxy requiring payload egress.\n"
            "Harborline deploys inside customer VPC with deterministic offline policy checks.\n"
            "Win theme centers on zero-data-egress architecture and sub-5ms enforcement latency.\n"
            "Trap question asks whether audit logs can be verified offline without vendor keys.\n"
        ),
    )
    _write(
        kdir / "premise-vocab.toml",
        "# refreshed: 2026-11-20  source: wave-4\nschema = 1\n"
        "[premise.vpc-policy]\nclaim = 'VPC policy gate'\nmin_distinct = 1\n"
        "terms = ['envoy', 'opa']\n",
    )
    _write(
        kdir / "claims.toml",
        "# refreshed: 2026-11-20  source: wave-4\n"
        "[[claim]]\nid = 'sub5ms'\ngroup = 'latency'\nstatus = 'conditional'\n"
        "statement = 'Enforces runtime policy checks in under 5ms inside customer VPC.'\n"
        "source = 'https://harborline.example/architecture'\n",
    )
    _write(
        kdir / "proof.toml",
        "# refreshed: 2026-11-20  source: wave-4\n"
        "[[proof]]\nid = 'hma-rule'\nkind = 'anchor'\nfigure_kind = 'none'\n"
        "statement = 'HMA Cloud Controls Guide requires verifiable runtime isolation.'\n"
        "source = 'https://hma.example/controls'\n",
    )
    _write(
        kdir / "angles.toml",
        "# refreshed: 2026-11-20  source: wave-4\n"
        "[[angle]]\nid = 'eng-vpc'\nseat = 'security'\npremise = 'vpc-policy'\n"
        "claim = 'sub5ms'\nproof = 'hma-rule'\nopener_kind = 'account-event'\n"
        "summary = 'Enforce runtime policy inside VPC without payload egress.'\n"
        "status = 'draft'\n",
    )
    reg = registry.load(slug, profiles_root=profiles_root)
    matrix_view.write_matrix(reg, kdir / "hook-matrix.md")
    _write(
        kdir / "market-scan-config.md",
        _md(
            "# Market Scan Config\n\n## Intent topics\n\n- Policy Enforcement\n- VPC Runtime Security\n\n"
            "## News & developer sources\n\nTrade press and regulator bulletins.\n"
        ),
    )
    _write(
        kdir / "kinetic-chains.toml",
        "# refreshed: 2026-11-20  source: wave-5\n"
        "[chains.audit_hiring]\nevents = ['regulatory', 'hiring']\n"
        "max_duration_days = 60\ndescription = 'Regulatory notice followed by security hire'\n",
    )
    _write(
        kdir / "web-sweep.toml",
        "# refreshed: 2026-11-20  source: wave-5\n"
        "ai_vocabulary = ['policy engine', 'vpc runtime']\n"
        "[queries]\nnewsroom = '(launch OR compliance)'\n",
    )
    if with_internal:
        _write(
            kdir / "case-studies.md",
            _md(
                "# Case Studies\n\n"
                "Customer A reduced audit prep time by 60 percent across 12 services.\n"
                "Deployment completed inside their Singapore VPC in ten business days.\n"
                "Security leadership signed off with zero production latency regressions.\n"
                "Verified by customer engineering director during Q3 review.\n"
            ),
        )
        _write(
            kdir / "commercial" / "pricing.toml",
            "# refreshed: 2026-11-20  source: wave-3\n"
            "[meta]\ncurrency = 'USD'\nsource = 'https://harborline.example/pricing'\nas_of = '2026-11-20'\n"
            "[tiers.enterprise]\nprice_month = 5000\n",
        )
    return pdir


def test_pdt1_four_state_classification_substance_manifest_and_toml_staleness(tmp_path):
    """PD-T1: MISSING, TEMPLATE_STUB, STARTER_SCRAPE, DEEP_VERIFIED + .toml staleness & staged_pending."""
    profiles_root = tmp_path / "profiles"
    content_root = tmp_path / "content"
    pdir = profiles_root / "harborline"
    kdir = pdir / "knowledge"
    kdir.mkdir(parents=True)
    _write(pdir / "PROFILE.md", "# harborline\ncompany: Harborline\ntarget_markets: SG\n")

    # Copy template stubs with bumped refreshed dates — must STILL classify as TEMPLATE_STUB
    for name in (
        "hook-matrix.md",
        "regulators.toml",
        "competitors.toml",
        "premise-vocab.toml",
        "kinetic-chains.toml",
    ):
        src = REPO_TEMPLATE / name
        raw = src.read_text(encoding="utf-8")
        if name.endswith(".md"):
            raw = km.upsert_frontmatter(raw, {"refreshed": "2026-12-01"})
        else:
            raw = "# refreshed: 2026-01-01  source: template\n" + raw
        _write(kdir / name, raw)

    # Flat weight=30 icp-scoring.toml -> TEMPLATE_STUB, and stale refreshed header
    _write(
        kdir / "icp-scoring.toml",
        "# refreshed: 2026-01-01  source: onboarding\n"
        "[[cohort]]\nname = 'fintech'\nweight = 30\nkeywords = ['fintech']\n",
    )
    # buyer-journey.md with ⚠️ confirmation marker -> TEMPLATE_STUB
    _write(
        kdir / "buyer-journey.md",
        _md("Line 1.\nLine 2.\nLine 3.\n⚠️ Confirm procurement steps with sales.\nLine 5."),
    )
    # market-scan-config.md with empty Intent topics -> TEMPLATE_STUB
    _write(kdir / "market-scan-config.md", _md("# Scan\n\n## Intent topics\n\n## Other\nBody."))
    # audience-psychology.md with <4 substantive lines -> TEMPLATE_STUB
    _write(kdir / "audience-psychology.md", _md("# Psych\nOnly two lines.\nSecond line."))
    # icp-personas.md with real substance AND matching .rendered_manifest.json -> STARTER_SCRAPE
    personas_text = _md(
        "# Personas\n\n"
        "VP Risk Engineering owns production runtime gates.\n"
        "Head of Security leads vendor architecture reviews.\n"
        "Compliance Director tracks regulatory deadlines.\n"
        "Platform Lead evaluates latency overhead.\n"
    )
    personas_path = _write(kdir / "icp-personas.md", personas_text)
    manifest = {"knowledge/icp-personas.md": hashlib.sha256(personas_path.read_bytes()).hexdigest()}
    _write(pdir / ".rendered_manifest.json", json.dumps(manifest))

    # Stage a candidate under content_root to verify staged_pending reporting
    ks.stage(content_root, "harborline", "regulators.toml", "schema = 1\n[[body]]\nname = 'HMA'\n")

    report = pr.assess_profile(
        "harborline",
        profiles_root=profiles_root,
        content_root=content_root,
        today=date(2026, 12, 4),
    )
    by_topic = {t.topic: t for t in report.topics}
    opt_by_topic = {t.topic: t for t in report.optional_topics}

    assert by_topic["scorecard.toml"].state == "MISSING"
    assert by_topic["icp-scoring.toml"].state == "TEMPLATE_STUB"
    assert by_topic["regulators.toml"].state == "TEMPLATE_STUB"
    assert by_topic["competitors.toml"].state == "TEMPLATE_STUB"
    assert by_topic["buyer-journey.md"].state == "TEMPLATE_STUB"
    assert by_topic["premise-vocab.toml"].state == "TEMPLATE_STUB"
    assert by_topic["hook-matrix.md"].state == "TEMPLATE_STUB"
    assert by_topic["kinetic-chains.toml"].state == "TEMPLATE_STUB"
    assert by_topic["market-scan-config.md"].state == "TEMPLATE_STUB"
    assert opt_by_topic["audience-psychology.md"].state == "TEMPLATE_STUB"
    assert by_topic["icp-personas.md"].state == "STARTER_SCRAPE"
    assert report.manifest_valid is True
    assert "icp-scoring.toml" in report.stale_topics
    assert km.refreshed_date(kdir / "icp-scoring.toml") == date(2026, 1, 1)
    assert "regulators.toml" in report.staged_pending
    assert by_topic["regulators.toml"].staged_pending is True

    # Malformed .rendered_manifest.json is flagged without mutating the file
    bad_manifest = '{"knowledge/icp-personas.md": "not-a-sha256"}'
    _write(pdir / ".rendered_manifest.json", bad_manifest)
    bad_report = pr.assess_profile(
        "harborline", profiles_root=profiles_root, today=date(2026, 12, 4)
    )
    assert bad_report.manifest_present is True
    assert bad_report.manifest_valid is False
    assert bad_report.manifest_error is not None
    assert (pdir / ".rendered_manifest.json").read_text(encoding="utf-8") == bad_manifest


def test_pdt2_private_pricing_and_case_studies_not_penalized_and_surface_agreement(
    tmp_path, capsys
):
    """PD-T2: Missing pricing/case-studies tagged internal_material_needed; 100% readiness_pct; CLI==JSON."""
    profiles_root = tmp_path / "profiles"
    _build_deep_profile(profiles_root, "harborline", with_internal=False)

    report = pr.assess_profile("harborline", profiles_root=profiles_root, today=date(2026, 12, 4))
    by_topic = {t.topic: t for t in report.topics}

    assert by_topic["case-studies.md"].state == "MISSING"
    assert by_topic["case-studies.md"].remediation == "internal_material_needed"
    assert by_topic["case-studies.md"].excluded_from_denominator is True
    assert by_topic["commercial/pricing.toml"].state == "MISSING"
    assert by_topic["commercial/pricing.toml"].remediation == "internal_material_needed"
    assert by_topic["commercial/pricing.toml"].excluded_from_denominator is True
    assert report.eligible_core_topics == 16
    assert report.readiness_pct == 100
    assert report.parity_score == 100
    assert report.draft_angles == 1
    assert report.live_angles == 0

    rc_json = pr.main(["--profile", "harborline", "--profiles-root", str(profiles_root), "--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["readiness_pct"] == 100
    assert payload["parity_score"] == 100

    rc_txt = pr.main(["--profile", "harborline", "--profiles-root", str(profiles_root)])
    assert rc_txt == 0
    txt = capsys.readouterr().out
    assert "Profile readiness — harborline: 100%" in txt
    assert "0 live, 1 draft" in txt
    assert "DEEP=3 STARTER=0 STUB=0 MISSING=0" in txt


def test_pdt3_nested_paths_overlay_and_multiproduct_scope(tmp_path, monkeypatch):
    """PD-T3: Nested commercial/pricing.toml + overlay industry dir + clean ProductRequired handling."""
    profiles_root = tmp_path / "profiles"
    pdir = _build_deep_profile(profiles_root, "harborline", with_internal=True)
    _write(pdir / "knowledge" / "industry" / "payments.md", _md("# Payments\nDetails.\n"))
    _write(
        pdir / "experiments" / "q4-test" / "industry" / "banking.md",
        _md("# Banking Overlay\nOverlay details.\n"),
    )
    monkeypatch.setenv("GTM_EXPERIMENT_OVERLAY_ENABLED", "1")

    report = pr.assess_profile(
        "harborline", profiles_root=profiles_root, overlay="q4-test", today=date(2026, 12, 4)
    )
    by_topic = {t.topic: t for t in report.topics}
    assert by_topic["commercial/pricing.toml"].state == "DEEP_VERIFIED"
    assert report.optional_dirs["industry"] == 2
    assert report.readiness_pct == 100

    # Multi-product profile without --product surfaces scope_warning cleanly instead of crashing
    _write(
        pdir / "PROFILE.md",
        "# harborline\n\n```\ncompany: Harborline\ntarget_markets: SG\ndefault_product: core\n"
        "products:\n  - { slug: core, name: Core }\n  - { slug: edge, name: Edge }\n```\n",
    )
    edge_dir = pdir / "products" / "edge"
    edge_dir.mkdir(parents=True)
    for fname in (
        "angles.toml",
        "claims.toml",
        "proof.toml",
        "premise-vocab.toml",
        "web-sweep.toml",
        "hook-matrix.md",
    ):
        shutil.copy2(pdir / "knowledge" / fname, edge_dir / fname)

    multi_report = pr.assess_profile(
        "harborline", profiles_root=profiles_root, today=date(2026, 12, 4)
    )
    assert multi_report.scope_warning is not None
    assert "product-required" in multi_report.scope_warning


def test_audit_regressions_wave4_registry_error_product_staleness_and_malformed_types(tmp_path):
    """Regressions: broken Wave-4 registry fails DEEP_VERIFIED; products/<slug>/*.md respects
    frontmatter review cadence; malformed TOML field types return TEMPLATE_STUB without TypeError."""
    profiles_root = tmp_path / "profiles"
    pdir = profiles_root / "northwind"
    kdir = pdir / "knowledge"
    kdir.mkdir(parents=True)
    (pdir / "PROFILE.md").write_text("# northwind\n", encoding="utf-8")

    # Broken Wave-4 registry: claims.toml missing required fields -> msg_registry.load() fails
    (kdir / "premise-vocab.toml").write_text(
        '[premise.p1]\nclaim = "c1"\nmin_distinct = 1\nterms = ["latency"]\n',
        encoding="utf-8",
    )
    (kdir / "claims.toml").write_text(
        '[[claim]]\nstatus = "conditional"\n',  # missing id, group, statement
        encoding="utf-8",
    )
    (kdir / "proof.toml").write_text('[[proof]]\nid = "pf1"\n', encoding="utf-8")
    (kdir / "angles.toml").write_text(
        '[[angle]]\nid = "a1"\nstatus = "live"\nclaim_id = "missing-claim"\n',
        encoding="utf-8",
    )

    # RT-05: malformed TOML field types must classify TEMPLATE_STUB (never TypeError)
    (kdir / "scorecard.toml").write_text("axis = 42\n", encoding="utf-8")
    (kdir / "regulators.toml").write_text("body = 1\n", encoding="utf-8")
    (kdir / "strategic-accounts.toml").write_text("account = 7\n", encoding="utf-8")
    (kdir / "competitors.toml").write_text("competitor = true\n", encoding="utf-8")
    (kdir / "icp-scoring.toml").write_text(
        '[[cohort]]\nname = "a"\nweight = 30\nkeywords = ["pay"]\n'
        '[[cohort]]\nname = "b"\nweight = true\nkeywords = ["fin"]\n',
        encoding="utf-8",
    )

    rep = pr.assess_profile("northwind", profiles_root=profiles_root, today=date(2026, 12, 4))
    by_topic = {r.topic: r for r in rep.topics}
    for reg_topic in ("claims.toml", "proof.toml", "angles.toml", "premise-vocab.toml"):
        assert by_topic[reg_topic].state == "TEMPLATE_STUB", (reg_topic, by_topic[reg_topic])
        assert "registry error" in by_topic[reg_topic].detail
    for bad_topic in (
        "scorecard.toml",
        "regulators.toml",
        "strategic-accounts.toml",
        "competitors.toml",
        "icp-scoring.toml",
    ):
        assert by_topic[bad_topic].state == "TEMPLATE_STUB", bad_topic

    # Product-scoped .md staleness honors frontmatter review: evergreen vs 30d
    edge = pdir / "products" / "edge"
    edge.mkdir(parents=True)
    (edge / "PRODUCT.md").write_text("# Edge\n", encoding="utf-8")
    (edge / "icp-personas.md").write_text(
        "---\nsource: manual\nrefreshed: 2025-01-01\nreview: evergreen\n---\n"
        "# ICP\n- VP Eng\n- CTO\n- Head of Sec\n- CISO\n",
        encoding="utf-8",
    )
    (edge / "buyer-journey.md").write_text(
        "---\nsource: manual\nrefreshed: 2026-10-01\nreview: 30d\n---\n"
        "# Journey\n- Stage 1\n- Stage 2\n- Stage 3\n- Stage 4\n",
        encoding="utf-8",
    )
    prod_rep = pr.assess_profile(
        "northwind", product="edge", profiles_root=profiles_root, today=date(2026, 12, 4)
    )
    prod_by = {r.topic: r for r in prod_rep.topics}
    assert prod_by["icp-personas.md"].stale is False
    assert prod_by["buyer-journey.md"].stale is True
