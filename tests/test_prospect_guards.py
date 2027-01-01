"""Tests for gtm_core.prospect_guards (deterministic CLI runtime guards)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gtm_core.prospect_guards import (
    check_budget_cap,
    check_generic_lane_cap,
    check_interpreter_sanity,
    main,
)


def test_interpreter_sanity_passes() -> None:
    ok, msg = check_interpreter_sanity()
    assert ok is True
    assert "ok" in msg.lower() or "paths" in msg.lower()


def test_generic_lane_cap_under_limit(tmp_path: Path) -> None:
    # 4 out of 10 is 40% <= 50% cap
    ok, msg = check_generic_lane_cap(
        "test-p", generic_count=4, total_count=10, content_root=tmp_path
    )
    assert ok is True
    assert "within cap" in msg


def test_generic_lane_cap_over_limit(tmp_path: Path) -> None:
    # 6 out of 10 is 60% > 50% cap
    ok, msg = check_generic_lane_cap(
        "test-p", generic_count=6, total_count=10, content_root=tmp_path
    )
    assert ok is False
    assert "exceeds cap" in msg


def test_generic_lane_cap_custom_setting(tmp_path: Path) -> None:
    # Custom cap of 0.25 in settings.json
    profile_dir = tmp_path / "custom-p"
    profile_dir.mkdir(parents=True, exist_ok=True)
    settings_file = profile_dir / "settings.json"
    settings_file.write_text(json.dumps({"generic_lane_share_cap": 0.25}), encoding="utf-8")

    # 3 out of 10 is 30% > 25%
    ok, msg = check_generic_lane_cap(
        "custom-p", generic_count=3, total_count=10, content_root=tmp_path
    )
    assert ok is False
    assert "exceeds cap 25.0%" in msg

    # 2 out of 10 is 20% <= 25%
    ok2, msg2 = check_generic_lane_cap(
        "custom-p", generic_count=2, total_count=10, content_root=tmp_path
    )
    assert ok2 is True


def test_generic_lane_cap_zero_total(tmp_path: Path) -> None:
    ok, msg = check_generic_lane_cap(
        "test-p", generic_count=0, total_count=0, content_root=tmp_path
    )
    assert ok is True


def test_budget_cap_enforcement(tmp_path: Path) -> None:
    # Setup mock profile with PROFILE.md
    profiles_root = tmp_path / "profiles"
    profile_dir = profiles_root / "acme"
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile_md = profile_dir / "PROFILE.md"
    profile_md.write_text(
        """```
company: "Acme Corp"
per_run_cap_usd: 10.0
monthly_tool_budget_usd: 50.0
```""",
        encoding="utf-8",
    )

    content_root = tmp_path / "content"
    prospects_dir = content_root / "acme"
    prospects_dir.mkdir(parents=True, exist_ok=True)

    # 1. Under per-run cap
    ok, msg = check_budget_cap(
        "acme",
        estimated_spend_usd=5.0,
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert ok is True

    # 2. Exceeds per-run cap (15.0 > 10.0)
    ok, msg = check_budget_cap(
        "acme",
        estimated_spend_usd=15.0,
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert ok is False
    assert "per_run_cap_usd" in msg

    # 3. Simulate existing costs in costs.jsonl reaching near monthly cap
    costs_jsonl = prospects_dir / "costs.jsonl"
    # First instant of the CURRENT month: a fixed date stops counting once the month rolls over.
    month_start = datetime.now(UTC).strftime("%Y-%m-01T00:00:00Z")
    costs_jsonl.write_text(
        f'{{"ts": "{month_start}", "cost_usd": 45.0}}\n',
        encoding="utf-8",
    )

    # 8.0 estimated + 45.0 existing = 53.0 > 50.0 monthly cap
    ok, msg = check_budget_cap(
        "acme",
        estimated_spend_usd=8.0,
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert ok is False
    assert "monthly_tool_budget_usd" in msg


def test_cli_guards_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Test CLI interface
    assert main(["--check", "interpreter"]) == 0

    assert (
        main(
            [
                "--check",
                "generic-lane-cap",
                "--profile",
                "test",
                "--generic-count",
                "2",
                "--total-count",
                "10",
            ]
        )
        == 0
    )

    assert (
        main(
            [
                "--check",
                "generic-lane-cap",
                "--profile",
                "test",
                "--generic-count",
                "8",
                "--total-count",
                "10",
            ]
        )
        == 2
    )


def test_t7_workspace_budget_environment_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T7 (R5): workspace-mode PROFILE.md, GTM_WORKSPACE_* caps, and Settings next_step guidance."""
    from agent.onboard import render

    valid_draft = {
        "source": {"type": "text", "value": "sample", "crawled_pages": 0},
        "confidence": "medium",
        "company": {
            "name": "Acme Corp",
            "slug": "acme",
            "brand_name": "Acme",
            "description": "Enterprise widgets.",
            "markets": ["United States"],
            "social_handle": "https://linkedin.com/company/acme",
        },
        "voice": {
            "tone": "Direct and technical.",
            "principles": ["Short sentences.", "Active voice.", "Data-first."],
            "ban_list": ["synergy"],
            "examples": [],
        },
        "icp": {
            "personas": [{"title": "VP Eng", "pain_points": ["slow builds"], "goals": ["fast CI"]}],
            "verticals": ["DevOps"],
            "company_size": "50-500",
        },
        "competitors": [],
        "pillars": ["DevOps"],
        "products": [
            {
                "name": "AcmeDeploy",
                "slug": "acme-deploy",
                "flagship": True,
                "description": "Fast CI.",
                "technical_notes": "Cloud-native.",
                "capabilities": ["prospect"],
                "use_cases": ["Deploy"],
                "source_pages": [],
                "references": [],
            }
        ],
        "brand": {"palette": ["#000000"], "assets_note": "Monochrome."},
        "gaps": [],
    }

    files = render(valid_draft, workspace_mode=True)
    profile_md = files["PROFILE.md"]
    assert "monthly_tool_budget_usd: 50" not in profile_md
    assert "per_run_cap_usd: 10" not in profile_md
    assert "Budget governed by workspace plan & spending cap in Settings" in profile_md

    # Setup profile with old hardcoded limits on disk
    profiles_root = tmp_path / "profiles"
    profile_dir = profiles_root / "acme"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "PROFILE.md").write_text(
        "```\ncompany: 'Acme Corp'\nper_run_cap_usd: 10.0\nmonthly_tool_budget_usd: 50.0\n```",
        encoding="utf-8",
    )
    content_root = tmp_path / "content"

    # Set workspace environment variables
    monkeypatch.setenv("GTM_WORKSPACE_ID", "44444444-4444-4444-4444-444444444444")
    monkeypatch.setenv("GTM_WORKSPACE_PER_RUN_CAP_USD", "45.0")
    monkeypatch.setenv("GTM_WORKSPACE_MONTHLY_CAP_USD", "45.0")

    # 1. Spend of $15.00 exceeds hardcoded $10.00 in PROFILE.md, but is allowed by $45.00 workspace cap
    ok, msg = check_budget_cap(
        "acme",
        estimated_spend_usd=15.0,
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert ok is True, f"Expected run to be admitted under workspace cap, got: {msg}"

    # 2. Spend of $50.00 exceeds $45.00 workspace cap -> refuses and instructs Settings upgrade
    ok2, msg2 = check_budget_cap(
        "acme",
        estimated_spend_usd=50.0,
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert ok2 is False
    assert "Upgrade your plan or top up credits in Settings" in msg2
