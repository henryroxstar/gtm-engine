"""One antithesis detector, two homes that must never disagree (PRD-077 R1/R5, errata item 5).

The content linter (`gtm_core/linters/content_linter/`, relocated from `tests/linter/` 2026-11-22,
PI-R4.2) runs as a standalone subprocess and its modules stay stdlib-only, so it keeps its own
copy of the patterns. The plan-time checks (`craft.hook-antithesis`, the creator brief) use
`gtm_core.antithesis`. If the two sets drift, a hook that passes planning is refused at publish
time, or the reverse. This test is the only thing holding them together.
"""

from __future__ import annotations

import pytest

from gtm_core import antithesis
from gtm_core.linters import content_linter as _linter


def _linter_patterns() -> set[tuple[str, int]]:
    return {(p.pattern, p.flags) for p in _linter._ANTITHESIS_RES}


def test_the_linter_and_the_shared_module_carry_identical_patterns():
    shared = {(p.pattern, p.flags) for p in antithesis.ANTITHESIS_RES}
    assert shared == _linter_patterns()


def test_there_are_five_patterns_including_the_you_are_not_form():
    assert len(antithesis.ANTITHESIS_RES) == 5


@pytest.mark.parametrize(
    "text",
    [
        "It's not a model problem, it's a state problem.",
        "This is not just a tool but a whole workflow.",
        "That isn't a bug, it's a missing contract.",
        "Don't hire another SDR, instead fix the list.",
        "You're not bad at outbound, you're just using stale intent data.",
        "You are not lazy, you are missing a system.",
    ],
)
def test_the_stock_antitheses_are_caught(text):
    assert antithesis.has_antithesis(text)


@pytest.mark.parametrize(
    "text",
    [
        "Three API calls leaked customer tokens before the staging check ran.",
        "The proxy blocked all three rogue calls in 4ms.",
        "You are not alone on this call.",
        "",
    ],
)
def test_concrete_copy_is_not_flagged(text):
    assert not antithesis.has_antithesis(text)


@pytest.mark.parametrize(
    "text",
    [
        "It’s not a model problem, it’s a state problem.",
        "It‘s not a model problem, itʼs a state problem.",
        "You’re not bad at outbound, you’re just using stale data.",
        "That isn’t a bug, it’s a missing contract.",
        "Don’t hire another SDR, instead fix the list.",
        "It's not a model problem,\nit's a state problem.",
        "It's not a model problem,\r\n\tit's a state problem.",
        "It's  not a  model problem,   it's a state problem.",
        "You're not\nbad at outbound, you're just using stale data.",
        "NOT  JUST\na tool\tBUT a workflow.",
    ],
)
def test_curly_apostrophes_and_odd_whitespace_do_not_hide_an_antithesis(text):
    assert antithesis.has_antithesis(text)


@pytest.mark.parametrize(
    "text",
    [
        "The proxy didn’t block it.\n\nIt’s three calls in 4ms.",
        "You are not\nalone on this call.",
    ],
)
def test_normalising_does_not_flag_concrete_copy(text):
    assert not antithesis.has_antithesis(text)


def test_the_patterns_are_not_changed_by_the_normalisation():
    # The standalone publish-time linter keeps its own copy; the sets must stay equal.
    assert {(p.pattern, p.flags) for p in antithesis.ANTITHESIS_RES} == _linter_patterns()


def _linter_module():
    return _linter


@pytest.mark.parametrize(
    "text",
    [
        "It’s not a model problem, it’s a state problem.",
        "That isn’t a bug, it’s a missing contract.",
        "It's not a model problem,\nit's a state problem.",
        "It's  not a  model problem,   it's a state problem.",
    ],
)
def test_the_publish_time_linter_sees_the_same_bypasses_the_plan_time_check_does(text):
    """The patterns are equal (above); the BEHAVIOUR must be too, or a hook that planning refuses
    would still publish. Run the linter itself, not just its pattern list."""
    assert antithesis.has_antithesis(text)
    rules = {v.rule for v in _linter_module().lint_prose_quality(text)}
    assert "prose.antithesis" in rules, text
