"""An onboarded profile's ``competitors.toml`` names the company's competitors, never the template's.

Until 2026-11-08 the renderer wrote only ``competitors.md`` from the draft, and
``_supplement_from_template`` then filled ``knowledge/competitors.toml`` with the ``_template``
skeleton: two fictional rivals on ``.example`` domains. Every reader of the machine-readable
registry (the account-integrity competitor gate, the competitor index, market-scan, signal
review) therefore reasoned about made-up companies for every new tenant, while the founder's
real competitors sat in a Markdown table nothing machine-reads.

These tests pin the replacement: the registry is rendered from the same draft list as the
Markdown, an empty draft yields an empty registry (never a placeholder), the file is seeded once
(a card save never rewrites it, because the registry's own writers add rows to it), and the
template's copy is withheld.
"""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path

from agent.onboard import render
from agent.onboard.knowledge import TEMPLATE_KNOWLEDGE_EXCLUDED
from agent.onboard.render import CARD_SECTIONS, SEED_ONCE_FILES
from gtm_core.competitor_index import DIRECT_TIER, competitor_entries
from tests.agent.test_onboard_settings import _base_draft

_REPO = Path(__file__).resolve().parents[2]
_TEMPLATE_KNOWLEDGE = _REPO / "profiles" / "_template" / "knowledge"
_TODAY = date(2026, 11, 8)


def _draft(competitors: list[dict]) -> dict:
    d = _base_draft()
    d["competitors"] = competitors
    return d


def _registry(files: dict[str, str]) -> dict:
    assert "knowledge/competitors.toml" in files, "no competitor registry rendered"
    return tomllib.loads(files["knowledge/competitors.toml"])


def _template_names() -> set[str]:
    data = tomllib.loads((_TEMPLATE_KNOWLEDGE / "competitors.toml").read_text(encoding="utf-8"))
    return {c["name"] for c in data.get("competitor", [])}


def test_the_registry_lists_the_drafts_competitors_and_none_of_the_templates():
    files = render(
        _draft(
            [
                {
                    "name": "Fabrikam Outreach",
                    "differentiator": "Sends at volume with no review.",
                    "bucket": "Direct rivals",
                },
                {"name": "Tailspin Data", "differentiator": "Sells contact data, not drafting."},
            ]
        ),
        template_knowledge_dir=_TEMPLATE_KNOWLEDGE,
        today=_TODAY,
    )
    names = {c["name"] for c in _registry(files).get("competitor", [])}
    assert names == {"Fabrikam Outreach", "Tailspin Data"}
    assert not names & _template_names()


def test_no_template_competitor_reaches_a_tenant_through_any_rendered_file():
    """The control: the template really does ship named placeholders, so the test above is not vacuous."""
    assert _template_names(), (
        "the template ships no placeholder rivals; the check above proves nothing"
    )
    files = render(_draft([]), template_knowledge_dir=_TEMPLATE_KNOWLEDGE, today=_TODAY)
    for path, body in files.items():
        for name in _template_names():
            assert name not in body, f"template placeholder {name!r} reached {path}"


def test_an_empty_draft_renders_an_empty_registry_not_a_missing_one():
    files = render(_draft([]), template_knowledge_dir=_TEMPLATE_KNOWLEDGE, today=_TODAY)
    data = _registry(files)
    assert data.get("schema") == 1
    assert data.get("competitor", []) == []


def test_bucket_sets_the_tier_and_only_a_direct_bucket_is_the_hard_stop(tmp_path):
    files = render(
        _draft(
            [
                {
                    "name": "Fabrikam Outreach",
                    "differentiator": "Same wedge, sold to teams.",
                    "bucket": "Direct rivals",
                },
                {
                    "name": "Tailspin Data",
                    "differentiator": "Data vendor, adjacent.",
                    "bucket": "Adjacent tech",
                },
                {
                    "name": "Spreadsheets",
                    "differentiator": "The do-it-yourself default.",
                    "bucket": "Build-it-yourself / DIY",
                },
                {"name": "Wingtip Suite", "differentiator": "No bucket given by the model."},
            ]
        ),
        today=_TODAY,
    )
    profile = tmp_path / "acme" / "knowledge"
    profile.mkdir(parents=True)
    (profile / "competitors.toml").write_text(files["knowledge/competitors.toml"], encoding="utf-8")
    by_name = {e.name: e for e in competitor_entries("acme", tmp_path)}
    assert by_name["Fabrikam Outreach"].tier == DIRECT_TIER
    assert by_name["Tailspin Data"].tier == "adjacent"
    assert by_name["Spreadsheets"].tier == "status-quo"
    assert by_name["Wingtip Suite"].tier == "unknown"
    assert [n for n, e in by_name.items() if e.tier == DIRECT_TIER] == ["Fabrikam Outreach"]


def test_model_text_with_toml_metacharacters_still_parses_and_round_trips():
    hostile = 'Fabrikam "Quoted" \\ Co\n[[competitor]]\nname = "Injected"'
    files = render(
        _draft([{"name": hostile, "differentiator": 'Says "trust us"\nand more.'}]), today=_TODAY
    )
    entries = _registry(files)["competitor"]
    assert len(entries) == 1
    assert all(e["name"] != "Injected" for e in entries)
    assert entries[0]["name"].startswith('Fabrikam "Quoted"')


def test_the_registry_is_seeded_once_and_no_card_section_rewrites_it():
    """Other writers add rows to the registry after onboarding; a card save must never own it."""
    assert "knowledge/competitors.toml" in SEED_ONCE_FILES
    owned = {f for _, _, files in CARD_SECTIONS for f in files}
    assert "knowledge/competitors.toml" not in owned


def test_the_template_registry_is_withheld_from_the_supplement():
    assert "competitors.toml" in TEMPLATE_KNOWLEDGE_EXCLUDED


def test_only_the_word_direct_reaches_the_hard_stop():
    """The direct tier blocks prospecting outright, so a near-miss bucket must stay a warning."""
    from agent.onboard.render_icp import _competitor_tier

    assert _competitor_tier("Direct rivals") == DIRECT_TIER
    assert _competitor_tier("Direct competitors") == DIRECT_TIER
    for bucket in ("Indirect alternatives", "Direct mail tools", "Direct sales platforms"):
        assert _competitor_tier(bucket) != DIRECT_TIER, bucket


def test_a_lone_surrogate_in_model_text_does_not_break_the_write():
    files = render(_draft([{"name": "Fabrikam \ud800 Co", "differentiator": "Odd bytes here."}]))
    files["knowledge/competitors.toml"].encode("utf-8")
    assert len(_registry(files)["competitor"]) == 1
