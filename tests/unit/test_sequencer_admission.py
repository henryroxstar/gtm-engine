"""U24 — kill-switch parsing, against hardcoded literals.

`GTM_EMAIL_ENROLL_ENABLED` is an emergency-off switch: absent or empty means ON, so no deployment
silently stops enrolling because a compose file lacks a line. `GTM_SEQUENCER_PROVIDERS_ENABLED` is the
closed list of providers a deployment admits (default `saleshandy`).
"""

from __future__ import annotations

import pytest

from gtm_core.sequencer_admission import enabled_providers, enroll_enabled, sequencer_admitted


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, True),  # absent = on
        ({"GTM_EMAIL_ENROLL_ENABLED": ""}, True),
        ({"GTM_EMAIL_ENROLL_ENABLED": "  "}, True),
        ({"GTM_EMAIL_ENROLL_ENABLED": "1"}, True),
        ({"GTM_EMAIL_ENROLL_ENABLED": "TRUE"}, True),
        ({"GTM_EMAIL_ENROLL_ENABLED": " on "}, True),
        ({"GTM_EMAIL_ENROLL_ENABLED": "0"}, False),
        ({"GTM_EMAIL_ENROLL_ENABLED": "false"}, False),
        ({"GTM_EMAIL_ENROLL_ENABLED": "Off"}, False),
        ({"GTM_EMAIL_ENROLL_ENABLED": "no"}, False),
        # Something typed into an emergency switch that is not a clear "on" means pull it.
        ({"GTM_EMAIL_ENROLL_ENABLED": "disabled"}, False),
        ({"GTM_EMAIL_ENROLL_ENABLED": "maybe"}, False),
    ],
)
def test_enroll_switch_parsing(env, expected):
    assert enroll_enabled(env) is expected


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, {"saleshandy"}),  # default
        ({"GTM_SEQUENCER_PROVIDERS_ENABLED": ""}, set()),  # explicit empty admits none
        ({"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy"}, {"saleshandy"}),
        (
            {"GTM_SEQUENCER_PROVIDERS_ENABLED": " Instantly , SALESHANDY "},
            {"instantly", "saleshandy"},
        ),
        ({"GTM_SEQUENCER_PROVIDERS_ENABLED": "instantly,,smartlead,"}, {"instantly", "smartlead"}),
        ({"GTM_SEQUENCER_PROVIDERS_ENABLED": "instantly,apollo,nonsense"}, {"instantly"}),
    ],
)
def test_provider_list_parsing(env, expected):
    assert enabled_providers(env) == expected


def test_stage_and_enroll_follow_the_list_and_the_emergency_switch():
    on = {"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy,instantly"}
    assert sequencer_admitted("instantly", "stage", env=on)
    assert sequencer_admitted("instantly", "enroll", env=on)
    assert not sequencer_admitted("smartlead", "stage", env=on)
    assert not sequencer_admitted("smartlead", "enroll", env=on)
    pulled = {**on, "GTM_EMAIL_ENROLL_ENABLED": "0"}
    assert sequencer_admitted("instantly", "stage", env=pulled)  # staging is not enrolling
    assert not sequencer_admitted("instantly", "enroll", env=pulled)
    assert not sequencer_admitted("saleshandy", "enroll", env=pulled)


def test_read_stays_open_for_a_disabled_provider_that_still_has_live_campaigns():
    env = {"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy"}
    assert not sequencer_admitted("instantly", "read", env=env)
    assert not sequencer_admitted("instantly", "read", has_key=True, env=env)
    assert not sequencer_admitted("instantly", "read", recent_enrollment=True, env=env)
    assert sequencer_admitted("instantly", "read", has_key=True, recent_enrollment=True, env=env)


@pytest.mark.parametrize("provider", [None, "", "apollo", "gmass", "manual", "Instantly "])
def test_unknown_provider_or_purpose_is_refused(provider):
    env = {"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy,instantly"}
    if provider == "Instantly ":
        assert sequencer_admitted(provider, "stage", env=env)  # normalised, not refused
        return
    for purpose in ("stage", "enroll", "read"):
        assert not sequencer_admitted(provider, purpose, env=env)
    assert not sequencer_admitted("saleshandy", "activate", env=env)  # type: ignore[arg-type]
