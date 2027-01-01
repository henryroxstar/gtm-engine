"""Unit tests for PRD-111 PD-R3..PD-R5 (PD-T6..PD-T11, PD-T24): negative ICP & scoped intent.

All fixtures are synthetic fictional companies on `.example` domains (§R4/§R9).
"""

from __future__ import annotations

import csv
import json
import tomllib
from pathlib import Path

import pytest

from agent.onboard import icp_scoring as onboard_icp
from gtm_core import icp_gates
from gtm_core import prospects_backlog as pb
from gtm_core.account_relation import RelationConfigError
from gtm_core.icp_check import checks as icp_checks
from gtm_core.icp_check import cli as icp_cli


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_csv(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "business_id",
        "company_name",
        "website",
        "country",
        "industry",
        "description",
        "company_size",
        "revenue_range",
        "intent_topics",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    return path


def _seed_profile(
    tmp_path: Path, rubric_toml: str, *, slug: str = "harborline"
) -> tuple[Path, Path]:
    profiles_root = tmp_path / "profiles"
    content_root = tmp_path / "content"
    _write(
        profiles_root / slug / "PROFILE.md",
        "# harborline\n\n```\ncompany: Harborline\ntarget_markets: [SG, US]\n```\n",
    )
    _write(profiles_root / slug / "knowledge" / "icp-scoring.toml", rubric_toml)
    return profiles_root, content_root


def test_pdt7_pdt24_exclude_boundary_precision_domain_problem_and_cli(tmp_path, capsys):
    """PD-T7 + PD-T24: Exact boundary matching on industry, phrase, domain, TLD + CLI check."""
    rubric_toml = """
[[cohort]]
name = "payments"
weight = 40
keywords = ["payments", "software", "hospitality"]

[exclude]
industry_keywords = ["staffing"]
description_phrases = ["custom software shop"]
domains = ["outsourcer.example"]
academic_tlds = [".uni.example", ".ac.example"]

[geo_bonus]
singapore = 10
"united states" = 8
"""
    profiles_root, _ = _seed_profile(tmp_path, rubric_toml)
    rubric = pb.load_rubric("harborline", profiles_root)

    # Industry keyword boundary: Staffing dropped, Hospitality kept
    assert icp_gates.exclude_reason({"industry": "Staffing and Recruiting"}, rubric) == (
        "industry_keywords",
        "staffing",
    )
    assert icp_gates.exclude_reason({"industry": "Hospitality"}, rubric) is None

    # Description phrase boundary: custom software shop dropped, enterprise software kept
    assert icp_gates.exclude_reason(
        {"description": "Boutique custom software shop in APAC"}, rubric
    ) == (
        "description_phrases",
        "custom software shop",
    )
    assert (
        icp_gates.exclude_reason({"description": "Enterprise software for risk teams"}, rubric)
        is None
    )

    # Domain boundary: root, www, subdomain dropped; superstring notoutsourcer.example kept (§R12/PD-T24)
    for host in ("outsourcer.example", "www.outsourcer.example", "emea.outsourcer.example"):
        assert icp_gates.exclude_reason({"domain": host}, rubric) == (
            "domains",
            "outsourcer.example",
        )
    assert icp_gates.exclude_reason({"domain": "notoutsourcer.example"}, rubric) is None

    # Academic TLD boundary: .ac.example and .uni.example dropped; edtech.example kept
    assert icp_gates.exclude_reason({"domain": "campus.ac.example"}, rubric) == (
        "academic_tlds",
        ".ac.example",
    )
    assert icp_gates.exclude_reason({"domain": "state.uni.example"}, rubric) == (
        "academic_tlds",
        ".uni.example",
    )
    assert icp_gates.exclude_reason({"domain": "edtech.example"}, rubric) is None

    # domain_problem refuses URL paths and freemail at load_rubric()
    for bad_dom in ("github.com/agency", "gmail.com"):
        with pytest.raises(icp_gates.RubricGateError):
            icp_gates.normalise_rubric({"exclude": {"domains": [bad_dom]}})

    # CLI candidate screening for standard prospect runs
    rc = icp_gates.main(
        [
            "check",
            "--profile",
            "harborline",
            "--profiles-root",
            str(profiles_root),
            "--domain",
            "campus.ac.example",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "harborline",
        "excluded": True,
        "reason": "academic_tlds",
        "rule": ".ac.example",
    }


def test_pdt8_pdt24_account_relations_preserves_hold_kinds_and_fails_closed(tmp_path):
    """PD-T8 + PD-T24: use_account_relations drops direct rival/regulator/.gov, keeps HOLD_KINDS,
    and fails closed on corrupt regulators.toml OR corrupt competitors.toml."""
    rubric_toml = """
[[cohort]]
name = "finance"
weight = 40
keywords = ["financial"]

[exclude]
use_account_relations = true

[geo_bonus]
singapore = 10
"united states" = 8
"""
    profiles_root, content_root = _seed_profile(tmp_path, rubric_toml)
    _write(
        profiles_root / "harborline" / "knowledge" / "regulators.toml",
        """schema = 1
reviewed = "2026-11-20"
[[body]]
name = "Harbor Monetary Authority"
kind = "regulator"
domains = ["hma.example"]
[[body]]
name = "Meridian Exchange"
kind = "exchange"
domains = ["meridian-ex.example"]
[[body]]
name = "Summitline Clearing House"
kind = "clearing"
domains = ["summitline-clear.example"]
""",
    )
    _write(
        profiles_root / "harborline" / "knowledge" / "competitors.toml",
        """schema = 1
[[competitor]]
name = "Direct Rival"
tier = "direct"
domains = ["direct-rival.example"]
[[competitor]]
name = "Adjacent Peer"
tier = "adjacent"
domains = ["adjacent-peer.example"]
""",
    )

    rels = icp_gates.load_strict_relations("harborline", profiles_root)
    rubric = pb.load_rubric("harborline", profiles_root)

    # Hard drops: direct competitor, regulator, built-in .gov / .gov.sg FLOOR_ENDINGS
    assert icp_gates.exclude_reason(
        {"company": "Direct Rival", "domain": "direct-rival.example"}, rubric, relations=rels
    ) == (
        "account_relation",
        "competitor-direct",
    )
    assert icp_gates.exclude_reason(
        {"company": "Harbor Monetary Authority", "domain": "hma.example"}, rubric, relations=rels
    ) == (
        "account_relation",
        "regulator",
    )
    assert icp_gates.exclude_reason(
        {"company": "Public Agency", "domain": "agency.gov.sg"}, rubric, relations=rels
    ) == (
        "account_relation",
        "government",
    )

    # Positive controls (§R12/PD-T24): HOLD_KINDS (exchange, clearing) and competitor-adjacent stay eligible
    assert (
        icp_gates.exclude_reason(
            {"company": "Meridian Exchange", "domain": "meridian-ex.example"},
            rubric,
            relations=rels,
        )
        is None
    )
    assert (
        icp_gates.exclude_reason(
            {"company": "Summitline Clearing House", "domain": "summitline-clear.example"},
            rubric,
            relations=rels,
        )
        is None
    )
    assert (
        icp_gates.exclude_reason(
            {"company": "Adjacent Peer", "domain": "adjacent-peer.example"}, rubric, relations=rels
        )
        is None
    )

    # Corrupt competitors.toml (schema or URL path) fails closed with RelationConfigError
    _write(
        profiles_root / "harborline" / "knowledge" / "competitors.toml",
        'schema = 1\n[[competitor]]\nname = "Bad"\ndomains = ["https://x.example/path"]\n',
    )
    with pytest.raises(RelationConfigError):
        icp_gates.load_strict_relations("harborline", profiles_root)

    _write(
        profiles_root / "harborline" / "knowledge" / "competitors.toml",
        'schema = 1\ncompetitor = "not-a-list"\n',
    )
    with pytest.raises(RelationConfigError):
        icp_gates.load_strict_relations("harborline", profiles_root)

    # Corrupt regulators.toml fails closed too
    _write(profiles_root / "harborline" / "knowledge" / "competitors.toml", "schema = 1\n")
    _write(
        profiles_root / "harborline" / "knowledge" / "regulators.toml",
        "schema = 1\n[[body]]\nname = 'Bad'\nkind = 'bogus'\n",
    )
    with pytest.raises(RelationConfigError):
        pb.select_backlog("harborline", content_root=content_root, profiles_root=profiles_root)


def test_pdt9_precedence_conservation_and_empty_queue_warning(tmp_path, capsys):
    """PD-T9: Deterministic first-match precedence, exact sum conservation, and broad-exclusion warning."""
    rubric_toml = """
[[cohort]]
name = "payments"
weight = 40
keywords = ["payments"]

[exclude]
academic_tlds = [".uni.example"]
description_phrases = ["custom software shop"]

[geo_bonus]
singapore = 10
"united states" = 8
"""
    profiles_root, content_root = _seed_profile(tmp_path, rubric_toml)
    _write_csv(
        content_root / "harborline" / "prospects" / "imports" / "batch1.csv",
        [
            {
                "business_id": "b1",
                "company_name": "Campus Dev Lab",
                "website": "lab.state.uni.example",
                "country": "United States",
                "industry": "Payments",
                "description": "University custom software shop",
                "company_size": "200-500",
            }
        ],
    )

    res = pb.select_backlog("harborline", content_root=content_root, profiles_root=profiles_root)
    err = capsys.readouterr().err
    assert res["excluded_skipped"] == 1
    assert sum(res["excluded_by_reason"].values()) == res["excluded_skipped"]
    assert res["excluded_by_reason"] == {"academic_tlds": 1}
    assert res["excluded_by_rule"] == {"academic_tlds:.uni.example": 1}
    assert res["queued"] == 0
    assert "warning[harborline]: 0 accounts queued and 1 excluded" in err


def test_pdt10_multi_csv_intent_merge_scoped_ranking_and_product_flag(tmp_path):
    """PD-T10: Multi-CSV dedupe unions intent_topics; [intent].topics ranks category intent above generic;
    --product resolves products/<slug>/icp-scoring.toml."""
    rubric_toml = """
[[cohort]]
name = "payments"
weight = 40
keywords = ["payments"]

[intent]
high_score = 70
high_bonus = 15
elevated_score = 50
elevated_bonus = 8
topics = ["Smart Contract Security"]

[geo_bonus]
singapore = 10
"united states" = 8
"""
    profiles_root, content_root = _seed_profile(tmp_path, rubric_toml)
    # CSV-1 gives bid-1 high generic IT intent (95); CSV-2 gives bid-1 category intent (78)
    _write_csv(
        content_root / "harborline" / "prospects" / "imports" / "csv1.csv",
        [
            {
                "business_id": "bid-1",
                "company_name": "Summitline Pay",
                "website": "summitline-pay.example",
                "country": "Singapore",
                "industry": "Payments",
                "company_size": "200-500",
                "intent_topics": json.dumps([{"topic": "Cloud Computing", "score": 95}]),
            },
            {
                "business_id": "bid-2",
                "company_name": "Generic Cloud Co",
                "website": "generic-cloud.example",
                "country": "Singapore",
                "industry": "Payments",
                "company_size": "200-500",
                "intent_topics": json.dumps([{"topic": "Cloud Computing", "score": 90}]),
            },
        ],
    )
    _write_csv(
        content_root / "harborline" / "prospects" / "imports" / "csv2.csv",
        [
            {
                "business_id": "bid-1",
                "company_name": "Summitline Pay",
                "website": "summitline-pay.example",
                "country": "Singapore",
                "industry": "Payments",
                "company_size": "200-500",
                "intent_topics": json.dumps(
                    [{"topic": "  smart   contract security ", "score": 78}]
                ),
            }
        ],
    )

    res = pb.select_backlog("harborline", content_root=content_root, profiles_root=profiles_root)
    assert res["queued"] == 2
    qpath = Path(res["queue_path"])
    with qpath.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0].keys()) == pb.QUEUE_COLS
    assert rows[0]["business_id"] == "bid-1"
    assert int(rows[0]["top_intent_score"]) == 78
    assert rows[1]["business_id"] == "bid-2"
    assert int(rows[1]["top_intent_score"]) == 0
    assert int(rows[0]["icp_backlog_score"]) > int(rows[1]["icp_backlog_score"])

    # Product-scoped icp-scoring.toml via select_backlog(..., product="second-prod")
    _write(
        profiles_root / "harborline" / "products" / "second-prod" / "icp-scoring.toml",
        """
[[cohort]]
name = "second-prod-fit"
weight = 60
keywords = ["payments"]

[geo_bonus]
singapore = 10
"united states" = 8
""",
    )
    prod_res = pb.select_backlog(
        "harborline",
        content_root=content_root,
        profiles_root=profiles_root,
        product="second-prod",
    )
    assert prod_res["by_cohort"] == {"second-prod-fit": 2}


def test_pdt6_pdt11_rubric_usable_icp_check_and_onboard_icp_scoring_flags(tmp_path):
    """PD-T6 & PD-T11: Distinct §R5-safe rubric_usable errors, icp_check operator-fixable errors,
    and agent.onboard.icp_scoring new flags."""
    bad_exclude = _write(
        tmp_path / "bad_exclude.toml",
        "[[cohort]]\nname = 'pay'\nweight = 30\nkeywords = ['pay']\n[exclude]\nbogus = ['secret-echo']\n",
    )
    bad_intent = _write(
        tmp_path / "bad_intent.toml",
        "[[cohort]]\nname = 'pay'\nweight = 30\nkeywords = ['pay']\n[intent]\ntopics = []\n",
    )
    err_excl = pb.rubric_usable(bad_exclude)
    err_int = pb.rubric_usable(bad_intent)
    assert err_excl is not None and "leave out" in err_excl and "secret-echo" not in err_excl
    assert err_int is not None and "topics that show interest" in err_int

    assert ValueError in icp_cli._OPERATOR_FIXABLE
    assert RelationConfigError in icp_cli._OPERATOR_FIXABLE

    # agent.onboard.icp_scoring renders valid [exclude] + [intent].topics via CLI flags
    draft_text = onboard_icp.render_draft(
        ["Payments"],
        ["SG"],
        "50-500",
        today="2026-12-04",
        exclude_industries=["staffing"],
        exclude_phrases=["custom software shop"],
        academic_tlds=[".edu"],
        use_account_relations=True,
        intent_topics=["Policy Enforcement"],
    )
    parsed = icp_gates.normalise_rubric(tomllib.loads(draft_text))
    assert parsed["exclude"]["industry_keywords"] == ["staffing"]
    assert parsed["exclude"]["use_account_relations"] is True
    assert parsed["intent"]["topics"] == ["Policy Enforcement"]

    # icp_check excludes [exclude]-matched accounts before measuring rubric_undiscriminating
    profiles_root, content_root = _seed_profile(
        tmp_path,
        """
[[cohort]]
name = "payments"
weight = 40
keywords = ["payments"]

[exclude]
industry_keywords = ["staffing"]

[geo_bonus]
singapore = 10
""",
    )
    _write_csv(
        content_root / "harborline" / "prospects" / "imports" / "pool.csv",
        [
            {
                "business_id": "1",
                "company_name": "Pay A",
                "website": "a.example",
                "country": "SG",
                "industry": "Payments",
            },
            {
                "business_id": "2",
                "company_name": "Staff 1",
                "website": "s1.example",
                "country": "SG",
                "industry": "Staffing",
            },
            {
                "business_id": "3",
                "company_name": "Staff 2",
                "website": "s2.example",
                "country": "SG",
                "industry": "Staffing",
            },
        ],
    )
    res = icp_checks.run_checks(
        "harborline", profiles_root=profiles_root, content_root=content_root
    )
    assert res.backlog_size == 1


def test_rt03_rt09_merge_preserves_firmographics_email_domain_and_cli_product(
    tmp_path, capsys, monkeypatch
):
    """Regressions: RT-03 winner/other firmographic preservation on multi-CSV merge,
    RT-09 email-domain exclusion + non-word industry keyword, and _cli --product."""
    # RT-03: CSV-2 has higher intent score but blank country/domain/industry -> must keep CSV-1 firmographics
    prev = {
        "business_id": "bid-99",
        "org_token": "org-99",
        "company": "Northwind Pay",
        "domain": "northwind.example",
        "country": "United States",
        "industry": "Payments",
        "description": "Treasury platform",
        "employees_range": "201-500",
        "revenue_range": "$50M-$100M",
        "intent_topics": [{"topic": "Payments", "score": 60}],
        "top_intent_score": 60,
    }
    rec = {
        "business_id": "bid-99",
        "org_token": "org-99",
        "company": "Northwind Pay",
        "domain": "",
        "country": "",
        "industry": "",
        "description": "",
        "employees_range": "",
        "revenue_range": "",
        "intent_topics": [{"topic": "Cloud Security", "score": 95}],
        "top_intent_score": 95,
    }
    merged = icp_gates.merge_backlog_records(prev, rec)
    assert merged["country"] == "United States"
    assert merged["domain"] == "northwind.example"
    assert merged["industry"] == "Payments"
    assert merged["description"] == "Treasury platform"
    assert merged["top_intent_score"] == 95
    assert {t["topic"] for t in merged["intent_topics"]} == {"Payments", "Cloud Security"}

    # RT-09: email host checked for domains & academic_tlds; non-word prefix '.net' matched
    rubric = icp_gates.normalise_rubric(
        {
            "exclude": {
                "domains": ["outsourcer.example"],
                "academic_tlds": [".ac.example"],
                "industry_keywords": [".net"],
            }
        }
    )
    assert icp_gates.exclude_reason(
        {"domain": "", "email": "alice@outsourcer.example"}, rubric
    ) == ("domains", "outsourcer.example")
    assert icp_gates.exclude_reason({"domain": "", "email": "prof@campus.ac.example"}, rubric) == (
        "academic_tlds",
        ".ac.example",
    )
    assert icp_gates.exclude_reason({"industry": "Custom .net consulting"}, rubric) == (
        "industry_keywords",
        ".net",
    )

    # CLI --product resolves products/second/icp-scoring.toml
    profiles_root, content_root = _seed_profile(
        tmp_path,
        '[[cohort]]\nname = "default"\nweight = 30\nkeywords = ["payments"]\n',
    )
    second = profiles_root / "harborline" / "products" / "second"
    second.mkdir(parents=True)
    (second / "icp-scoring.toml").write_text(
        '[[cohort]]\nname = "sec"\nweight = 50\nkeywords = ["security"]\n'
        '[exclude]\nindustry_keywords = ["staffing"]\n',
        encoding="utf-8",
    )
    _write_csv(
        content_root / "harborline" / "prospects" / "imports" / "b1.csv",
        [
            {
                "business_id": "s1",
                "company_name": "Shield Corp",
                "website": "shield.example",
                "country": "Singapore",
                "industry": "Security",
            },
            {
                "business_id": "s2",
                "company_name": "Hire Agency",
                "website": "hire.example",
                "country": "Singapore",
                "industry": "Staffing",
            },
        ],
    )
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(profiles_root))
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content_root))
    rc = pb._cli(["select", "--profile", "harborline", "--product", "second"])
    assert rc == 0
    out_err = capsys.readouterr().err
    assert "1 to enrich" in out_err and "1 excluded" in out_err
