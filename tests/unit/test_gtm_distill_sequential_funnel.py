"""PRD-077 R6 (T11/T12): Tournament Method sequential funnel diagnosis.

Views -> Saves -> Profile Visits -> Shares/Comments, evaluated in strict order. A platform that
does not report a metric yields ``None`` for its rate (unmeasured) and that stage is skipped, never
read as 0. All data below is fictional.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gtm_core import gtm_distill as gd
from gtm_core import hooks as hk
from gtm_core import outcomes as oc

SIX_FILES = {
    "hook_performance.json",
    "promote_candidates.json",
    "demote_candidates.json",
    "fatigued_hooks.json",
    "pattern_performance.json",
    "axis_performance.json",
}

HOOK_IDS = (
    "hook-low-n",
    "hook-weak-open",
    "hook-weak-retention",
    "hook-no-saves",
    "hook-no-visits",
    "hook-linkedin-winner",
    "hook-parity",
)


@pytest.fixture
def tmp_profile(tmp_path: Path) -> tuple[Path, Path, str]:
    profiles_root = tmp_path / "profiles"
    content_root = tmp_path / "content"
    profile = "testco"
    (profiles_root / profile / "knowledge").mkdir(parents=True)
    (content_root / profile).mkdir(parents=True)
    return profiles_root, content_root, profile


def _write_hooks(profiles_root: Path, profile: str, ids=HOOK_IDS) -> None:
    bank = hk.HookBank(
        hooks=[
            hk.Hook(
                id=hook_id,
                angle=f"angle for {hook_id}",
                payoff_promise=f"payoff for {hook_id}",
                formats=["reel"],
                status="test",
            )
            for hook_id in ids
        ]
    )
    hk.save_hooks(profiles_root, profile, bank)


def _seed(
    content_root: Path,
    profile: str,
    *,
    hook: str | None,
    posts: int,
    impressions: int,
    platform: str = "tiktok",
    **counts: int,
) -> None:
    """Append one hook's counts. ``counts`` keys are outcome names (saves, shares, ...)."""
    tags = [f"platform:{platform}", "format:reel"]
    if hook:
        tags.insert(0, f"hook:{hook}")
    rows = {"published": posts, "impressions": impressions, **counts}
    for outcome, value in rows.items():
        oc.append_outcome(
            content_root,
            profile,
            {"channel": platform, "outcome": outcome, "value": value, "tags": tags},
        )


def _seed_seven(content_root: Path, profile: str) -> None:
    # Untagged baseline: 10 posts, 10,000 impressions per post, 1.0% saves, 0.5% visits, 0.3% shares.
    _seed(
        content_root,
        profile,
        hook=None,
        posts=10,
        impressions=100_000,
        saves=1000,
        profile_visits=500,
        shares=200,
        comments=100,
    )
    _seed(content_root, profile, hook="hook-low-n", posts=1, impressions=100, saves=5)
    _seed(content_root, profile, hook="hook-weak-open", posts=4, impressions=8000, saves=200)
    _seed(content_root, profile, hook="hook-weak-retention", posts=4, impressions=40_000, saves=120)
    _seed(content_root, profile, hook="hook-no-saves", posts=4, impressions=40_000, saves=0)
    _seed(
        content_root,
        profile,
        hook="hook-no-visits",
        posts=4,
        impressions=40_000,
        saves=800,
        profile_visits=40,
        shares=120,
    )
    _seed(
        content_root,
        profile,
        hook="hook-linkedin-winner",
        posts=4,
        impressions=40_000,
        platform="linkedin",
        shares=300,
        comments=100,
    )
    _seed(
        content_root,
        profile,
        hook="hook-parity",
        posts=4,
        impressions=40_000,
        saves=400,
        profile_visits=200,
        shares=120,
    )


def _diag(summary: dict, hook_id: str) -> dict:
    return summary["by_hook"][hook_id]["funnel_diagnosis"]


# --- T11: the six states, in strict sequential order ---------------------------------------


def test_all_six_states_across_seven_seeded_hooks(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed_seven(content_root, profile)

    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    expected = {
        "hook-low-n": ("insufficient_data", None, []),
        "hook-weak-open": ("hook_bottleneck", "visual", ["views"]),
        "hook-weak-retention": ("payoff_bottleneck", "concept", ["views", "saves"]),
        "hook-no-saves": ("payoff_bottleneck", "concept", ["views", "saves"]),
        "hook-no-visits": (
            "authority_bottleneck",
            "messaging",
            ["views", "saves", "profile_visits"],
        ),
        "hook-linkedin-winner": ("resonant_winner", None, ["views", "shares_comments"]),
        "hook-parity": (
            "baseline_parity",
            None,
            ["views", "saves", "profile_visits", "shares_comments"],
        ),
    }
    for hook_id, (stage, pillar, sequence) in expected.items():
        diag = _diag(summary, hook_id)
        assert diag["bottleneck_stage"] == stage, hook_id
        assert diag["recommended_pillar_upgrade"] == pillar, hook_id
        assert diag["sequence_evaluated"] == sequence, hook_id
    assert {_diag(summary, h)["bottleneck_stage"] for h in HOOK_IDS} == {
        "insufficient_data",
        "hook_bottleneck",
        "payoff_bottleneck",
        "authority_bottleneck",
        "resonant_winner",
        "baseline_parity",
    }


def test_downstream_stages_are_not_evaluated_past_the_first_bottleneck(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed_seven(content_root, profile)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)
    # hook-weak-open has a fine save rate (2.5%) but its hook did not earn the view: still hook.
    assert _diag(summary, "hook-weak-open")["sequence_evaluated"] == ["views"]


def test_linkedin_unreported_metrics_are_none_and_skipped_not_zero(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed_seven(content_root, profile)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    totals = summary["by_hook"]["hook-linkedin-winner"]["totals"]
    assert totals["save_rate"] is None
    assert totals["profile_visit_rate"] is None
    assert totals["share_comment_rate"] == pytest.approx(0.01)
    assert _diag(summary, "hook-linkedin-winner")["bottleneck_stage"] == "resonant_winner"


def test_an_explicit_zero_save_count_is_measured_zero_not_none(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed_seven(content_root, profile)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)
    assert summary["by_hook"]["hook-no-saves"]["totals"]["save_rate"] == 0.0


def test_click_only_post_gives_profile_visit_rate_none(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed(content_root, profile, hook="hook-parity", posts=2, impressions=2000, click=40)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    totals = summary["by_hook"]["hook-parity"]["totals"]
    assert totals["click_rate"] == pytest.approx(0.02)
    assert totals["profile_visit_rate"] is None
    assert totals["save_rate"] is None
    assert totals["share_comment_rate"] is None


def test_profile_visit_outcome_feeds_profile_visit_rate(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed(content_root, profile, hook="hook-parity", posts=2, impressions=2000, profile_visit=10)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)
    assert summary["by_hook"]["hook-parity"]["totals"]["profile_visit_rate"] == pytest.approx(0.005)


def test_baseline_with_no_impressions_has_none_rates(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)
    for key in ("save_rate", "profile_visit_rate", "share_comment_rate"):
        assert summary["baseline"][key] is None


# --- zero-untagged-baseline fallback ----------------------------------------------------------


def test_every_row_hook_tagged_falls_back_to_pooled_baseline(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile, ids=("hook-strong", "hook-weak"))
    _seed(content_root, profile, hook="hook-strong", posts=5, impressions=50_000, saves=2000)
    _seed(content_root, profile, hook="hook-weak", posts=5, impressions=50_000, saves=500)

    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    assert summary["baseline"]["posts"] == 0
    assert summary["baseline"]["impressions"] == 0
    # pooled save rate is 2.5%: 4% is 1.6x (winner), 1% is 0.4x (payoff bottleneck)
    assert _diag(summary, "hook-strong")["bottleneck_stage"] == "resonant_winner"
    assert _diag(summary, "hook-weak")["bottleneck_stage"] == "payoff_bottleneck"


def test_no_hook_rows_at_all_does_not_raise(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)
    assert summary["by_hook"] == {}


# --- diagnose_content_funnel as a pure function -------------------------------------------------


def _bucket(posts, impressions, save=None, visit=None, share=None) -> dict:
    return {
        "posts": posts,
        "impressions": impressions,
        "save_rate": save,
        "profile_visit_rate": visit,
        "share_comment_rate": share,
    }


BASE = _bucket(10, 100_000, save=0.01, visit=0.005, share=0.003)


def test_below_min_impressions_or_min_posts_is_insufficient_data() -> None:
    low_imp = gd.diagnose_content_funnel(_bucket(4, 499, save=0.5), BASE)
    assert low_imp["bottleneck_stage"] == "insufficient_data"
    low_posts = gd.diagnose_content_funnel(_bucket(1, 5000, save=0.5), BASE, min_posts=2)
    assert low_posts["bottleneck_stage"] == "insufficient_data"
    assert low_posts["sequence_evaluated"] == []
    assert low_posts["confidence"] == "watch"
    assert low_posts["powered"] is False


def test_nothing_measurable_is_insufficient_data_not_parity() -> None:
    out = gd.diagnose_content_funnel(_bucket(0, 5000), _bucket(0, 0))
    assert out["bottleneck_stage"] == "insufficient_data"


def test_none_baseline_rate_skips_that_stage() -> None:
    base = _bucket(10, 100_000, save=None, visit=0.005, share=None)
    out = gd.diagnose_content_funnel(_bucket(4, 40_000, save=0.0, visit=0.005), base)
    assert out["sequence_evaluated"] == ["views", "profile_visits"]
    assert out["bottleneck_stage"] == "baseline_parity"


def test_full_funnel_winner() -> None:
    out = gd.diagnose_content_funnel(_bucket(4, 40_000, save=0.02, visit=0.01, share=0.006), BASE)
    assert out["bottleneck_stage"] == "resonant_winner"
    assert out["sequence_evaluated"] == ["views", "saves", "profile_visits", "shares_comments"]
    assert out["recommended_pillar_upgrade"] is None


def test_strong_saves_but_parity_visits_is_parity_not_winner() -> None:
    out = gd.diagnose_content_funnel(_bucket(4, 40_000, save=0.02, visit=0.005, share=0.003), BASE)
    assert out["bottleneck_stage"] == "baseline_parity"


def test_weak_shares_alone_is_not_a_named_bottleneck() -> None:
    out = gd.diagnose_content_funnel(_bucket(4, 40_000, save=0.01, visit=0.005, share=0.0001), BASE)
    assert out["bottleneck_stage"] == "baseline_parity"
    assert out["recommended_pillar_upgrade"] is None


def test_lift_parameter_moves_the_threshold() -> None:
    # saves at 0.6x baseline: under-performs at lift 1.3 (cutoff 0.77) but not at lift 2 (0.5)
    bucket = _bucket(4, 40_000, save=0.006)
    assert gd.diagnose_content_funnel(bucket, BASE)["bottleneck_stage"] == "payoff_bottleneck"
    assert gd.diagnose_content_funnel(bucket, BASE, lift=2.0)["bottleneck_stage"] == (
        "baseline_parity"
    )


def test_power_is_stamped_from_detectable_lift() -> None:
    big = gd.diagnose_content_funnel(_bucket(40, 4_000_000, save=0.02), BASE)
    assert big["mde"] is not None and big["mde"] < 1.3
    assert big["powered"] is True and big["confidence"] == "powered"

    # a baseline with no post count cannot support the views stage, so saves is the first stage
    small = gd.diagnose_content_funnel(_bucket(2, 600, save=0.02), _bucket(0, 100_000, save=0.01))
    assert small["sequence_evaluated"] == ["saves"]
    assert small["mde"] is not None and small["mde"] > 2.0
    assert small["powered"] is False and small["confidence"] == "watch"


def test_power_is_unavailable_when_only_views_were_evaluated() -> None:
    out = gd.diagnose_content_funnel(_bucket(4, 8000), BASE)
    assert out["bottleneck_stage"] == "hook_bottleneck"
    assert out["mde"] is None
    assert out["powered"] is False
    assert out["confidence"] == "watch"


def test_a_zero_rate_stage_is_powered_when_the_mde_exists() -> None:
    out = gd.diagnose_content_funnel(_bucket(40, 4_000_000, save=0.0), BASE)
    assert out["bottleneck_stage"] == "payoff_bottleneck"
    assert out["powered"] is True


# --- RATE_OUTCOME_NAMES + 6-file invariance (T11 refusal, T12 persistence) ----------------------


@pytest.mark.parametrize("name", ["save_rate", "profile_visit_rate", "share_comment_rate"])
def test_new_derived_rate_names_are_refused_by_append_outcome(tmp_path: Path, name: str) -> None:
    assert name in oc.RATE_OUTCOME_NAMES
    with pytest.raises(ValueError, match="derived rate"):
        oc.append_outcome(tmp_path, "acme", {"channel": "tiktok", "outcome": name, "value": 3})
    assert oc.read_outcomes(tmp_path, "acme") == []


def test_outcome_sets_are_disjoint_where_the_rates_need_them() -> None:
    assert oc.CONTENT_PROFILE_VISIT_OUTCOMES == frozenset({"profile_visit", "profile_visits"})
    assert not (oc.CONTENT_PROFILE_VISIT_OUTCOMES & {"click", "clicks", "follow", "follows"})
    assert "save" in oc.CONTENT_SAVE_OUTCOMES and "retweet" in oc.CONTENT_SHARE_COMMENT_OUTCOMES


def test_distill_writes_exactly_six_files_with_funnel_diagnosis(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile)
    _seed_seven(content_root, profile)

    paths = gd.distill_content(content_root, profile, profiles_root=profiles_root)

    assert {p.name for p in paths.values()} == SIX_FILES
    models_dir = content_root / profile / "models"
    assert {p.name for p in models_dir.iterdir()} == SIX_FILES

    data = json.loads(paths["hook_performance"].read_text(encoding="utf-8"))
    for hook_id in ("hook-weak-open", "hook-linkedin-winner", "hook-parity"):
        diag = data["by_hook"][hook_id]["funnel_diagnosis"]
        assert set(diag) >= {
            "bottleneck_stage",
            "recommended_pillar_upgrade",
            "mde",
            "powered",
            "confidence",
            "sequence_evaluated",
        }
    assert data["by_hook"]["hook-weak-open"]["funnel_diagnosis"]["bottleneck_stage"] == (
        "hook_bottleneck"
    )


# --- audit F-1: a platform that never reports a metric must not dilute its rate -----------------


def test_mixed_platform_hook_equal_to_baseline_is_not_a_payoff_bottleneck(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile, ids=("h1",))
    _seed(content_root, profile, hook=None, posts=10, impressions=100_000, saves=1000)
    _seed(content_root, profile, hook="h1", posts=4, impressions=40_000, saves=400)
    # LinkedIn never reports saves: its impressions must not enter the save-rate denominator.
    _seed(content_root, profile, hook="h1", posts=4, impressions=40_000, platform="linkedin")

    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    totals = summary["by_hook"]["h1"]["totals"]
    assert totals["save_rate"] == pytest.approx(0.01)
    assert totals["save_rate_impressions"] == 40_000
    diag = _diag(summary, "h1")
    assert diag["bottleneck_stage"] == "baseline_parity"
    assert "saves" in diag["sequence_evaluated"]


def test_baseline_that_mixes_platforms_is_not_diluted_either(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile, ids=("h1",))
    _seed(content_root, profile, hook=None, posts=10, impressions=100_000, saves=1000)
    _seed(content_root, profile, hook=None, posts=10, impressions=100_000, platform="linkedin")
    _seed(content_root, profile, hook="h1", posts=4, impressions=40_000, saves=400)

    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    assert summary["baseline"]["save_rate"] == pytest.approx(0.01)
    assert _diag(summary, "h1")["bottleneck_stage"] == "baseline_parity"


def test_measured_zero_on_one_platform_is_zero_and_unreported_everywhere_is_none(
    tmp_profile,
) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile, ids=("h1", "h2"))
    _seed(content_root, profile, hook="h1", posts=2, impressions=2000, saves=0)
    _seed(content_root, profile, hook="h1", posts=2, impressions=6000, platform="linkedin")
    _seed(content_root, profile, hook="h2", posts=2, impressions=6000, platform="linkedin")

    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    assert summary["by_hook"]["h1"]["totals"]["save_rate"] == 0.0
    assert summary["by_hook"]["h1"]["totals"]["save_rate_impressions"] == 2000
    assert summary["by_hook"]["h2"]["totals"]["save_rate"] is None
    assert summary["by_hook"]["h2"]["totals"]["save_rate_impressions"] == 0


def test_pooled_baseline_keeps_per_platform_denominators(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile, ids=("h1", "h2"))
    _seed(content_root, profile, hook="h1", posts=4, impressions=40_000, saves=400)
    _seed(content_root, profile, hook="h2", posts=4, impressions=40_000, platform="linkedin")

    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)

    # pooled save rate is 400/40,000 (tiktok only), so h1 (1%) is parity, not a 0.5x laggard
    assert _diag(summary, "h1")["bottleneck_stage"] == "baseline_parity"


# --- audit F-2: a zero rate is only powered when enough events were expected --------------------

NO_POSTS_BASE = _bucket(0, 100_000, save=0.005)


def test_zero_saves_at_low_expected_count_is_not_powered() -> None:
    # 500 impressions at 0.5% expects 2.5 saves; seeing 0 is p~0.08, not a powered finding
    out = gd.diagnose_content_funnel(_bucket(1, 500, save=0.0), NO_POSTS_BASE)
    assert out["bottleneck_stage"] == "payoff_bottleneck"
    assert out["mde"] is not None
    assert out["powered"] is False
    assert out["confidence"] == "watch"


def test_zero_saves_is_powered_once_the_expected_count_clears_the_floor() -> None:
    low = gd.diagnose_content_funnel(_bucket(1, 800, save=0.0), NO_POSTS_BASE)  # expects 4
    high = gd.diagnose_content_funnel(_bucket(1, 1000, save=0.0), NO_POSTS_BASE)  # expects 5
    assert (low["powered"], high["powered"]) == (False, True)


# --- red team 10: lift, non-finite ledger values, a tiny baseline -------------------------------


@pytest.mark.parametrize("lift", [0, -1, 1, 0.5, float("nan"), float("inf")])
def test_lift_must_be_a_finite_ratio_above_one(lift, tmp_profile) -> None:
    with pytest.raises(ValueError, match="lift"):
        gd.diagnose_content_funnel(_bucket(4, 40_000, save=0.01), BASE, lift=lift)
    profiles_root, content_root, profile = tmp_profile
    with pytest.raises(ValueError, match="lift"):
        gd.summarize_content(content_root, profile, profiles_root=profiles_root, lift=lift)


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan"), "nan", "inf"])
def test_non_finite_ledger_values_are_ignored_not_counted(bad) -> None:
    bucket = gd._blank_content_bucket()
    gd._add_content(bucket, {"outcome": "impressions", "value": 1000, "tags": ["platform:tiktok"]})
    gd._add_content(bucket, {"outcome": "saves", "value": bad, "tags": ["platform:tiktok"]})
    gd._finalize_content(bucket)
    assert bucket["saves"] == 0.0
    assert "saves" not in bucket["counts"]
    assert bucket["save_rate"] is None


def test_infinite_saves_row_cannot_manufacture_a_winner(tmp_profile) -> None:
    profiles_root, content_root, profile = tmp_profile
    _write_hooks(profiles_root, profile, ids=("h1",))
    _seed(content_root, profile, hook=None, posts=10, impressions=100_000, saves=1000)
    _seed(content_root, profile, hook="h1", posts=4, impressions=40_000, saves=float("inf"))
    summary = gd.summarize_content(content_root, profile, profiles_root=profiles_root)
    assert summary["by_hook"]["h1"]["totals"]["save_rate"] is None
    assert _diag(summary, "h1")["bottleneck_stage"] != "resonant_winner"


def test_baseline_below_min_impressions_is_insufficient_data() -> None:
    tiny = _bucket(1, 10, save=0.1)
    out = gd.diagnose_content_funnel(_bucket(5, 5000, save=0.01), tiny)
    assert out["bottleneck_stage"] == "insufficient_data"
    assert out["powered"] is False and out["confidence"] == "watch"


def test_a_stage_whose_baseline_sample_is_tiny_is_skipped() -> None:
    base = {**BASE, "save_rate_impressions": 10}  # 100k overall, but only 10 on saves platforms
    out = gd.diagnose_content_funnel(
        {**_bucket(4, 40_000, save=0.0, share=0.003), "save_rate_impressions": 40_000},
        base,
    )
    assert "saves" not in out["sequence_evaluated"]
    assert out["bottleneck_stage"] != "payoff_bottleneck"


def test_a_stage_whose_hook_sample_is_tiny_is_skipped() -> None:
    hook = {**_bucket(4, 40_000, save=0.0), "save_rate_impressions": 10}
    out = gd.diagnose_content_funnel(hook, BASE)
    assert "saves" not in out["sequence_evaluated"]


def test_power_uses_the_smaller_of_the_two_samples() -> None:
    # hook has 4M impressions but the baseline only 600: the comparison is only as strong as 600
    out = gd.diagnose_content_funnel(_bucket(1, 4_000_000, save=0.02), _bucket(0, 600, save=0.01))
    assert out["sequence_evaluated"] == ["saves"]
    assert out["mde"] > 2.0
    assert out["powered"] is False


@pytest.mark.parametrize("value", [-5, -0.5, "-3"])
def test_a_negative_ledger_value_is_skipped_like_any_unreadable_row(value):
    """The importer refuses negative counts (content_outcomes), so one in the ledger is a hand edit
    or corruption. Counting it would shrink impressions or saves and flip a stage's verdict."""
    bucket = gd._blank_content_bucket()
    gd._add_content(bucket, {"outcome": "impressions", "value": 1000, "platform": "tiktok"})
    gd._add_content(bucket, {"outcome": "save", "value": value, "platform": "tiktok"})
    gd._add_content(bucket, {"outcome": "impressions", "value": value, "platform": "tiktok"})
    assert bucket["impressions"] == 1000
    assert "save" not in bucket["counts"]
