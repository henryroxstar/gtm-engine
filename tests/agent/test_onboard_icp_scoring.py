# tests/agent/test_onboard_icp_scoring.py
"""Onboarding ships a `knowledge/icp-scoring.toml` the backlog scorer can load (#415).

`profiles/` is read-only to a run, so a profile onboarded without this file could never be
scored: `prospects_backlog.load_rubric` raised and the prospect skill skipped scoring
silently. The rendered rubric is a DRAFT derived from the ICP the founder confirmed (verticals,
company size, markets) — never a generic default that scores every account the same.
"""

from __future__ import annotations

import pytest

from agent.onboard.render import _size_floors, render
from gtm_core.prospects_backlog import load_rubric
from tests.agent.test_onboard_settings import _base_draft


def test_onboarding_renders_a_rubric_the_backlog_scorer_accepts(tmp_path):
    files = render(_base_draft())
    assert "knowledge/icp-scoring.toml" in files
    root = tmp_path / "profiles"
    (root / "acme" / "knowledge").mkdir(parents=True)
    (root / "acme" / "knowledge" / "icp-scoring.toml").write_text(
        files["knowledge/icp-scoring.toml"], encoding="utf-8"
    )
    rubric = load_rubric("acme", root)
    assert rubric["cohort"] and all(c["weight"] > 0 and c["keywords"] for c in rubric["cohort"])
    assert rubric["geo_bonus"]  # from the company's markets (PROFILE.md target_markets)
    assert "DRAFT" in files["knowledge/icp-scoring.toml"].splitlines()[0]
    assert rubric["segment"]["midmarket_floor"] == 50  # from company_size "50-500"


def test_keywords_with_quotes_stay_valid_toml(tmp_path):
    draft = _base_draft()
    draft["icp"]["verticals"] = ['Fin "tech" / lending']
    files = render(draft)
    root = tmp_path / "profiles"
    (root / "acme" / "knowledge").mkdir(parents=True)
    (root / "acme" / "knowledge" / "icp-scoring.toml").write_text(
        files["knowledge/icp-scoring.toml"], encoding="utf-8"
    )
    rubric = load_rubric("acme", root)
    keywords = rubric["cohort"][0]["keywords"]
    assert keywords[0] == 'fin "tech" / lending'  # the phrase itself survives quoting intact
    assert "lending" in keywords  # and so does each distinctive word, whole


def test_size_floors():
    assert _size_floors("50-500") == (50, 1000)
    assert _size_floors("") == (200, 1000)
    assert _size_floors("mid-market") == (200, 1000)


def test_odd_confirmed_values_still_render_a_rubric_that_parses():
    """Repeated, non-Latin, control-character and non-string entries never abort the render."""
    import tomllib

    from agent.onboard.render import _render_icp_scoring_toml

    text = _render_icp_scoring_toml(
        {"verticals": ["Fin\x7ftech", "fintech", "日本語", 7, 'Say "hi"\\'], "company_size": ""},
        {"markets": ["SG\x7f", "SG", "  "]},
        None,
        "2026-10-27",
    )
    parsed = tomllib.loads(text)
    assert [c["name"] for c in parsed["cohort"]] == ["fintech", "say-hi"]
    assert list(parsed["geo_bonus"]) == ["SG"]


def test_a_draft_with_no_usable_vertical_gets_one_general_cohort():
    import tomllib

    from agent.onboard.render import _render_icp_scoring_toml

    parsed = tomllib.loads(
        _render_icp_scoring_toml({"verticals": ["日本語"]}, {"markets": []}, None, "2026-10-27")
    )
    assert [c["name"] for c in parsed["cohort"]] == ["general"]


@pytest.mark.parametrize("icp", [{"verticals": []}, {}], ids=["empty", "absent"])
def test_a_draft_with_no_verticals_scores_nothing_on_industry(icp):
    """A not-industry-specific ICP has nothing to match an account's industry against.

    The empty list used to be replaced by a literal "general" vertical, which rendered a weight-30
    cohort: any account whose industry happened to contain the word "general" got 30 points the
    founder never chose. It must take the same weight-0 fallback as an unusable vertical.
    """
    import tomllib

    from agent.onboard.render import _render_icp_scoring_toml

    parsed = tomllib.loads(_render_icp_scoring_toml(icp, {"markets": []}, None, "2026-10-29"))
    assert [(c["name"], c["weight"]) for c in parsed["cohort"]] == [("general", 0)]


def test_the_draft_rubric_scores_the_industry_labels_real_accounts_carry():
    """The scorer matches cohort stems against the account's INDUSTRY field only, so a rubric built from a
    free-text vertical must still match "Banking" and "Hospitals & Health Care", and not "Computer Software".

    "Health care providers" is two words on purpose. The one-word "Healthcare" no longer matches "Hospitals &
    Health Care": keywords stay whole words (PRD 2026-10-30 R2 trades that recall for precision), and the
    draft is for the founder to review."""
    import tomllib

    from agent.onboard.render import _render_icp_scoring_toml
    from gtm_core.prospects_backlog import score_account

    rubric = tomllib.loads(
        _render_icp_scoring_toml(
            {"verticals": ["Regional banks and credit unions", "Health care providers"]},
            {"markets": ["SG"]},
            None,
            "2026-10-28",
        )
    )
    for industry in ("Banking", "Credit Unions", "Hospitals & Health Care"):
        assert score_account({"industry": industry}, rubric)[0] >= 30, industry
    assert score_account({"industry": "Computer Software"}, rubric)[0] == 0


# --- PRD 2026-10-30: R2 whole words, R3 size bonus follows the band -------------

# Generic taxonomy names (no companies). The first three were matched by the old 6-character cut of
# "Internet" ("intern"): the scorer's `\bintern\w*` reached them at the full cohort weight.
_COLLISIONS = [
    "International Trade and Development",
    "International Affairs",
    "Internal Audit",
    "Interior Design",
    "Interpretation Services",
    "Informal Education",
    "Technical Illustration",
    "Technician Training",
    "Softwood Lumber",
    "Fine Art",
    "Banking",
    "Insurance",
    "Hospitals and Health Care",
    "Construction",
    "Retail Apparel and Fashion",
    "Restaurants",
    "Farming",
    "Mining and Metals",
    "Oil and Gas",
    "Primary and Secondary Education",
    "Law Practice",
    "Legal Services",
    "Government Administration",
    "Civic and Social Organization",
    "Real Estate",
    "Transportation and Logistics",
    "Utilities",
    "Wholesale",
    "Hospitality",
    "Public Policy",
]

_INTENDED = {
    "Internet": ["Internet", "Technology, Information and Internet", "Internet Publishing"],
    "Software": ["Software Development", "Computer Software"],
    "Information Technology & Services": [
        "Information Technology and Services",
        "Information Technology & Services",
    ],
    "Financial Services": ["Financial Services"],
}


def _rubric_for(tmp_path, vertical: str, size: str = ""):
    from agent.onboard.render import _render_icp_scoring_toml

    root = tmp_path / "profiles"
    (root / "acme" / "knowledge").mkdir(parents=True, exist_ok=True)
    (root / "acme" / "knowledge" / "icp-scoring.toml").write_text(
        _render_icp_scoring_toml(
            {"verticals": [vertical], "company_size": size}, {"markets": ["SG"]}, None, "2026-10-30"
        ),
        encoding="utf-8",
    )
    return load_rubric("acme", root)


@pytest.mark.parametrize("vertical", list(_INTENDED))
def test_keywords_do_not_match_unrelated_industries(tmp_path, vertical):
    from gtm_core.prospects_backlog import score_account

    rubric = _rubric_for(tmp_path, vertical)
    for industry in _INTENDED[vertical]:
        assert score_account({"industry": industry}, rubric)[1], (
            f"{vertical!r} should match {industry!r}"
        )
    for industry in _COLLISIONS:
        assert score_account({"industry": industry}, rubric)[1] == "", (
            f"{vertical!r} must not match {industry!r}: keywords {rubric['cohort'][0]['keywords']}"
        )


def test_keywords_are_whole_words_never_a_cut_stem():
    from agent.onboard.render import _keywords

    assert "internet" in _keywords("Internet") and "intern" not in _keywords("Internet")
    assert "software" in _keywords("Software") and "softwa" not in _keywords("Software")


def _segment(text: str) -> dict:
    import tomllib

    from agent.onboard.render import _render_icp_scoring_toml

    return tomllib.loads(
        _render_icp_scoring_toml(
            {"verticals": ["Software"], "company_size": text}, {"markets": []}, None, "2026-10-30"
        )
    )["segment"]


def test_small_band_gets_no_size_bonus(tmp_path):
    from gtm_core.prospects_backlog import score_account

    rubric = _rubric_for(tmp_path, "Software", "1-50")
    assert rubric["segment"]["midmarket_bonus"] == 0 and rubric["segment"]["enterprise_bonus"] == 0
    assert rubric["segment"]["midmarket_floor"] == 1  # the floors stay: size is a discovery filter
    small = score_account({"industry": "Software", "employees_range": "11-50"}, rubric)[0]
    huge = score_account({"industry": "Software", "employees_range": "5001-10000"}, rubric)[0]
    assert small == huge


def test_other_sizes_unchanged():
    # No upper bound below 1,000 can be read from these, so today's bonuses stay.
    for text in ("Enterprise", "", "50+", "10,001+", "5000", "mid-market", "1000-5000"):
        seg = _segment(text)
        assert (seg["midmarket_bonus"], seg["enterprise_bonus"]) == (5, 10), text


def test_a_band_under_1000_zeroes_the_bonuses_whatever_its_separator():
    # "50-500" is in this list on purpose: PRD R3 says any band whose upper bound is below 1,000.
    for text in ("1-50", "11 - 50", "1–50", "1 to 50", "50-500"):
        seg = _segment(text)
        assert (seg["midmarket_bonus"], seg["enterprise_bonus"]) == (0, 0), text


def test_only_a_plural_ending_is_cut_from_a_keyword():
    from agent.onboard.render import _keywords

    got = {
        w: _keywords(w)[-1]
        for w in ("Banks", "Securities", "Churches", "Marketing", "Lending", "Software")
    }
    assert got == {
        "Banks": "bank",
        "Securities": "security",
        "Churches": "church",
        "Marketing": "marketing",
        "Lending": "lending",
        "Software": "software",
    }


def test_a_size_text_that_is_not_one_plain_band_is_not_read_as_small():
    # Each of these used to read as a band under 1,000 and zero the size bonuses.
    for text in ("1-5k", "10 to 50 thousand", "$1-5M revenue, 500+ staff", "11-50, 1001-5000"):
        seg = _segment(text)
        assert (seg["midmarket_bonus"], seg["enterprise_bonus"]) == (5, 10), text
    assert _segment("11-50 employees")["midmarket_bonus"] == 0


def test_the_generated_file_says_how_to_widen_a_keyword():
    from agent.onboard.render import _render_icp_scoring_toml

    text = _render_icp_scoring_toml(
        {"verticals": ["Software"], "company_size": ""}, {"markets": []}, None, "2026-10-30"
    )
    assert (
        text.splitlines()[0].startswith("# DRAFT") and "check which companies it brings in" in text
    )
