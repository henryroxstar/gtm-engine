"""The pricing-pack shape gate: gtm_core.commercial.pricing_problems, enforced at stage, promote and
in the readiness check, and the shape the profile-deepen skill reference tells authors to write.

Incident shape: a profile-deepen run staged a pack whose ``[open_questions]`` held bare strings
(``id = "text"``) instead of one table per question; it passed every gate and broke
``test_real_pricing_packs_are_quotable`` on dev. All fixtures are fictional.
"""

from __future__ import annotations

import re
import tomllib
from datetime import date
from pathlib import Path

import pytest

from gtm_core import knowledge_staging as ks
from gtm_core.commercial import is_pricing_topic, pricing_problems, quote
from gtm_core.knowledge_staging.cli import main as ks_main
from gtm_core.profile_readiness_checks import check_pricing

TODAY = date(2026, 6, 1)
TOPIC = "commercial/pricing.toml"
REFERENCE = (
    Path(__file__).resolve().parents[1]
    / "plugin/skills/profile-deepen/references/research-waves.md"
)

GOOD = """
[meta]
source = "fictional rate card"
as_of = "2026-01-01"
currency = "USD"

[tiers.starter]
price_month = 100
seats = 3

[tiers.scale]
price_month_from = 900

[addons]
extra_seat = 10

[partner.revenue_share]
partner_sourced = 0.35

[open_questions.list_price]
question = "Is it 100 or 101?"
evidence = "two pages disagree"
status = "OPEN"
"""

# the incident: open questions as bare strings under one [open_questions] table
BARE_QUESTIONS = GOOD.split("[open_questions.list_price]")[0] + (
    '[open_questions]\nlist_price = "Is it 100 or 101?"\n'
)


def _profiles(tmp_path):
    prof = tmp_path / "profiles" / "acme"
    prof.mkdir(parents=True)
    (prof / "PROFILE.md").write_text("name: Acme\n", encoding="utf-8")
    return tmp_path / "profiles", tmp_path / "content"


def test_a_well_formed_pack_has_no_problems():
    assert pricing_problems(tomllib.loads(GOOD)) == []


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        (BARE_QUESTIONS, "not a bare value"),
        (GOOD.replace('evidence = "two pages disagree"\n', ""), "lacks evidence"),
        (GOOD.replace('as_of = "2026-01-01"', "as_of = 2026-01-01"), "quoted ISO date"),
        (GOOD.replace('as_of = "2026-01-01"', 'as_of = "January 2026"'), "quoted ISO date"),
        (GOOD.replace('currency = "USD"', 'currency = ""'), "[meta].currency"),
        (GOOD.replace("[meta]", "[about]"), "missing [meta]"),
        (GOOD.replace("price_month_from = 900", "list = 900"), "[tiers.scale] needs"),
        (GOOD.replace("price_month = 100", "price_month = -100"), "negative"),
        (GOOD.replace("partner_sourced = 0.35", "partner_sourced = 35"), "fraction"),
        (
            '[meta]\nsource = "s"\nas_of = "2026-01-01"\ncurrency = "USD"\n[limits]\nseats = 3\n',
            "no monthly price key",
        ),
    ],
)
def test_each_malformation_is_named(text, needle):
    problems = pricing_problems(tomllib.loads(text))
    assert any(needle in p for p in problems), problems


def test_the_incident_shape_is_what_raised_in_the_quotable_test():
    """Discrimination (§R18): the bare-string shape is exactly what the real-pack test trips on."""
    data = tomllib.loads(BARE_QUESTIONS)
    with pytest.raises(AttributeError):
        for q in data["open_questions"].values():
            q.get("question")
    assert pricing_problems(data)


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        (TOPIC, True),
        ("products/core/commercial/pricing.toml", True),
        ("pricing.toml", False),
        ("commercial/pricing.md", False),
        ("commercial/pricing.toml.bak", False),
    ],
)
def test_is_pricing_topic(topic, expected):
    assert is_pricing_topic(topic) is expected


def test_stage_refuses_a_malformed_pack_and_writes_nothing(tmp_path):
    _, content_root = _profiles(tmp_path)
    with pytest.raises(ValueError, match="not a valid pricing pack.*not a bare value"):
        ks.stage(content_root, "acme", TOPIC, BARE_QUESTIONS)
    assert ks.list_staged(content_root, "acme") == []


def test_stage_refuses_an_unparsable_pack(tmp_path):
    _, content_root = _profiles(tmp_path)
    with pytest.raises(ValueError, match="not valid TOML"):
        ks.stage(content_root, "acme", TOPIC, "[meta\n")


def test_stage_and_promote_accept_a_well_formed_pack(tmp_path):
    profiles_root, content_root = _profiles(tmp_path)
    ks.stage(content_root, "acme", TOPIC, GOOD)
    target = ks.promote(profiles_root, content_root, "acme", TOPIC, today=TODAY)
    assert pricing_problems(tomllib.loads(target.read_text(encoding="utf-8"))) == []


def test_promote_refuses_a_malformed_pack_placed_past_stage(tmp_path):
    """A staged file written by hand (not through ``stage``) still cannot reach profiles/."""
    profiles_root, content_root = _profiles(tmp_path)
    live = ks.live_path(profiles_root, "acme", TOPIC)
    live.parent.mkdir(parents=True)
    live.write_text(GOOD, encoding="utf-8")
    staged = ks.staged_path(content_root, "acme", TOPIC)
    staged.parent.mkdir(parents=True)
    staged.write_text(BARE_QUESTIONS, encoding="utf-8")

    with pytest.raises(ValueError, match="not a valid pricing pack"):
        ks.promote(profiles_root, content_root, "acme", TOPIC, today=TODAY)
    with pytest.raises(ValueError, match="not a valid pricing pack"):
        ks.promote_all(profiles_root, content_root, "acme", today=TODAY)
    assert live.read_text(encoding="utf-8") == GOOD
    assert staged.is_file()  # kept for repair


def test_the_stage_cli_reports_the_problem_and_exits_2(tmp_path, capsys):
    profiles_root, content_root = _profiles(tmp_path)
    draft = tmp_path / "draft.toml"
    draft.write_text(BARE_QUESTIONS, encoding="utf-8")
    rc = ks_main(
        [
            "stage",
            "--profile",
            "acme",
            "--topic",
            TOPIC,
            "--from",
            str(draft),
            "--profiles-root",
            str(profiles_root),
            "--content-root",
            str(content_root),
        ]
    )
    assert rc == 2
    assert "open_questions.list_price" in capsys.readouterr().err


def test_readiness_marks_a_malformed_pack_not_ready(tmp_path):
    bad, good = tmp_path / "bad.toml", tmp_path / "good.toml"
    bad.write_text(BARE_QUESTIONS, encoding="utf-8")
    good.write_text(GOOD, encoding="utf-8")
    ok, detail = check_pricing(bad)
    assert not ok and "malformed pricing pack" in detail
    assert check_pricing(good) == (True, "3 public price key(s)")


def test_the_skill_reference_example_passes_the_gate():
    """The example profile-deepen copies from must itself be a valid, quotable pack."""
    text = REFERENCE.read_text(encoding="utf-8")
    wave3 = text.split("## Wave 3", 1)[1].split("## Wave 4", 1)[0]
    blocks = re.findall(r"```toml\n(.*?)```", wave3, flags=re.S)
    assert len(blocks) == 1, "Wave 3 should carry exactly one pricing.toml example"
    example = "\n".join(line.removeprefix("   ") for line in blocks[0].splitlines())
    data = tomllib.loads(example)
    assert pricing_problems(data) == []
    assert quote(data, "tiers.starter.price_month").year1_total == 49 * 12
