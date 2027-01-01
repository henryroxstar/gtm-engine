"""Every run input a person types has a length limit, declared where the input is declared.

The loader half (``packs/*/inputs.toml`` → ``PackInputSetting.max_length``) and the pure check. The
catalogue half is in ``tests/backend/test_input_limits_catalogue.py``, enforcement at admission in
``tests/backend/test_admit_run.py`` and at schedule creation in
``tests/backend/test_agent_triggers_api.py``. All values are fictional.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core.packs.input_limits import (
    LINE_MAX_LENGTH,
    LONG_MAX_LENGTH,
    UNDECLARED_MAX_LENGTH,
    inputs_over_limit,
)
from gtm_core.packs.loader import (
    PackInputSetting,
    PackValidationError,
    load_pack_inputs,
)

REPO = Path(__file__).resolve().parents[2]


def _load(tmp_path: Path, extra: str) -> PackInputSetting:
    path = tmp_path / "inputs.toml"
    path.write_text(f'[[settings]]\nkey = "brief"\nsource = "ask"\n{extra}\n', encoding="utf-8")
    return load_pack_inputs(path).settings[0]


# ── declaring a limit ────────────────────────────────────────────────────────


def test_a_new_setting_gets_the_short_line_limit_without_declaring_anything(tmp_path):
    assert _load(tmp_path, "").max_length == LINE_MAX_LENGTH == 4_096
    assert PackInputSetting(key="brief", source="ask").max_length == LINE_MAX_LENGTH


def test_a_setting_declares_long_text_or_its_own_number(tmp_path):
    assert _load(tmp_path, 'text = "long"').max_length == LONG_MAX_LENGTH == 10_000
    assert _load(tmp_path, 'text = "line"').max_length == LINE_MAX_LENGTH
    assert _load(tmp_path, "max_length = 250").max_length == 250
    assert _load(tmp_path, 'text = "long"\nmax_length = 250').max_length == 250


@pytest.mark.parametrize(
    ("extra", "rule"),
    [
        ('text = "paragraph"', "unknown_text_kind"),
        ("text = 5", "unknown_text_kind"),
        ("text = []", "unknown_text_kind"),
        ("max_length = 0", "invalid_max_length"),
        ("max_length = -1", "invalid_max_length"),
        ('max_length = "250"', "invalid_max_length"),
        ("max_length = true", "invalid_max_length"),
        ("max_lenght = 5", "misspelt_length_option"),
        ("max_len = 5", "misspelt_length_option"),
        ("maxLength = 5", "misspelt_length_option"),
        ('txt = "long"', "misspelt_length_option"),
    ],
)
def test_a_bad_declaration_is_refused_at_load(tmp_path, extra, rule):
    with pytest.raises(PackValidationError) as err:
        _load(tmp_path, extra)
    assert err.value.rule == rule


def test_any_other_unknown_key_is_still_ignored(tmp_path):
    assert _load(tmp_path, 'note = "why this is asked"').max_length == LINE_MAX_LENGTH


def test_the_shipped_packs_mark_exactly_the_free_text_settings_as_long():
    limits: dict[str, set[int]] = {}
    for path in sorted((REPO / "packs").glob("*/inputs.toml")):
        for s in load_pack_inputs(path).settings:
            limits.setdefault(s.key, set()).add(s.max_length)
    long = {"account", "meeting", "attendees", "target_markets", "travel_policy"}
    assert {k for k, v in limits.items() if v == {LONG_MAX_LENGTH}} == long
    assert {k for k, v in limits.items() if v == {LINE_MAX_LENGTH}} == limits.keys() - long
    assert "account" in limits and "brand_name" in limits  # the glob found the packs


# ── the check ────────────────────────────────────────────────────────────────

_DECLARED = (
    PackInputSetting(key="account", source="ask", max_length=5),
    PackInputSetting(key="meeting", source="ask", max_length=10),
)


def test_the_limit_itself_is_allowed_and_one_more_is_not():
    assert inputs_over_limit(_DECLARED, {"account": "a" * 5, "meeting": "b" * 10}) == []
    assert inputs_over_limit(_DECLARED, {"account": "a" * 6}) == [
        {"key": "account", "max_length": 5, "length": 6}
    ]


def test_length_counts_characters_not_bytes():
    assert len("é東🙂é東".encode()) > 5
    assert inputs_over_limit(_DECLARED, {"account": "é東🙂é東"}) == []


def test_every_field_over_its_limit_is_reported():
    over = inputs_over_limit(_DECLARED, {"meeting": "b" * 11, "account": "a" * 6})
    assert [o["key"] for o in over] == ["meeting", "account"]


def test_a_key_no_setting_declares_has_the_general_limit():
    assert UNDECLARED_MAX_LENGTH == 65_536
    assert inputs_over_limit(_DECLARED, {"topic": "t" * UNDECLARED_MAX_LENGTH}) == []
    assert inputs_over_limit(_DECLARED, {"topic": "t" * (UNDECLARED_MAX_LENGTH + 1)}) == [
        {"key": "topic", "max_length": UNDECLARED_MAX_LENGTH, "length": UNDECLARED_MAX_LENGTH + 1}
    ]


def test_the_companys_own_profile_value_is_never_over():
    """The app prefills a field from the catalogue ``default`` (the PROFILE.md value) and sends it back."""
    own = {"account": "Acme Corp Holdings"}
    assert inputs_over_limit(_DECLARED, {"account": " Acme Corp Holdings "}, own) == []
    assert inputs_over_limit(_DECLARED, {"account": "Acme Corp Holdings!"}, own) != []
    padded = {"account": " Acme Corp Holdings "}  # a quoted PROFILE.md value keeps its spaces
    for sent in ("Acme Corp Holdings", " Acme Corp Holdings "):
        assert inputs_over_limit(_DECLARED, {"account": sent}, padded) == []
    assert inputs_over_limit(_DECLARED, {"account": " " * 6}, {"account": " "}) != []


def test_a_long_key_is_cut_in_the_report():
    over = inputs_over_limit(_DECLARED, {"k" * 5_000: "t" * (UNDECLARED_MAX_LENGTH + 1)})
    assert [o["key"] for o in over] == ["k" * 64]
