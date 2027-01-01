"""PC-T1 (PRD-106 PC-R1): ``GTM_RLIMIT_AS`` bounds and the ``COST_RESERVATION_ENABLED`` polarity.

Both are startup refusals, so both are tested through :func:`load_settings` — the one door a
service boots through — and not against the helper directly. The address-space ceiling matters
because a JS runtime reserves virtual space far past its resident size: a value below 16 GiB kills
the bundled CLI at startup, and a value that cannot be parsed must refuse boot rather than leave
``deploy/launcher/gtm_launch.c`` with no ceiling at all. The reservation flag matters because it is
default-OPEN: a blank or unset value means "on", and reading it as "off" would let a run start with
no cost reservation behind it.
"""

from __future__ import annotations

import pytest

from gtm_core.settings import SETTINGS_ENVS, load_settings
from gtm_core.settings_guards import RLIMIT_AS_MAX_BYTES, RLIMIT_AS_MIN_BYTES

_DEV = {"ENV": "development"}


def _env(**overrides: str) -> dict[str, str]:
    return {**_DEV, **overrides}


def test_the_variable_is_registered_so_load_settings_passes_it_to_the_model() -> None:
    """Without this the name never reaches ``Settings`` and every assertion below is vacuous."""
    assert "GTM_RLIMIT_AS" in SETTINGS_ENVS
    assert load_settings(environ=_env()).gtm_rlimit_as == ""


@pytest.mark.parametrize(
    "raw", ["", "0", "  0  ", str(RLIMIT_AS_MIN_BYTES), str(RLIMIT_AS_MAX_BYTES)]
)
def test_unset_and_in_bounds_values_boot(raw: str) -> None:
    """PC-T1 positive: ``""`` and ``"0"`` mean "no ceiling"; the two bounds are accepted."""
    assert load_settings(environ=_env(GTM_RLIMIT_AS=raw)).gtm_rlimit_as == raw


@pytest.mark.parametrize(
    "raw",
    [
        "1073741824",  # 1 GiB: below the floor, would kill the bundled CLI at startup
        str(RLIMIT_AS_MIN_BYTES - 1),
        str(RLIMIT_AS_MAX_BYTES + 1),
        "200000000000",  # > 128 GiB, the value PC-T2's negative case names
        "abc",
        "16GiB",
        "-1",
    ],
)
def test_a_non_numeric_or_out_of_bounds_value_refuses_boot(raw: str) -> None:
    """PC-T1 negative: ``RuntimeError`` at ``load_settings``, never a silent ``rlim_as = 0``."""
    with pytest.raises(RuntimeError, match="GTM_RLIMIT_AS"):
        load_settings(environ=_env(GTM_RLIMIT_AS=raw))


def test_the_parsed_ceiling_is_the_configured_number_of_bytes() -> None:
    from gtm_core.settings_guards import parse_rlimit_as

    assert parse_rlimit_as("") == 0 and parse_rlimit_as("0") == 0
    assert parse_rlimit_as(str(RLIMIT_AS_MIN_BYTES)) == RLIMIT_AS_MIN_BYTES


@pytest.mark.parametrize(
    ("raw", "expected"), [("", True), ("0", False), ("1", True), ("true", True)]
)
def test_cost_reservation_enabled_is_open_by_default(raw: str, expected: bool) -> None:
    """PC-T1: a blank ``COST_RESERVATION_ENABLED`` is the DEFAULT (on), not an opt-out."""
    settings = load_settings(environ=_env(COST_RESERVATION_ENABLED=raw))
    assert settings.cost_reservation_enabled is expected
