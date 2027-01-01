"""HS-T26 (PRD-086 HS-R6 items 3 and 8): ``GTM_UNISOLATED_WORKSPACE_IDS``, the owner's dated list of
workspaces that may run while tenant runs share the worker's OS identity.

One parse (``gtm_core.deploy_env.unisolated_workspaces``) and one boot check (``check_unisolated_list``).
Absent, empty or whitespace-only is the empty list (fail closed). A malformed entry stops the boot,
naming its 1-based position and never its text. An expired entry is inactive and only warns.
Fictional ids only (§R9).
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, timedelta

import pytest

from gtm_core import deploy_env as de

A1 = "00000000-0000-4000-8000-0000000000a1"
A2 = "00000000-0000-4000-8000-0000000000a2"
A3 = "00000000-0000-4000-8000-0000000000a3"
TODAY = date(2026, 11, 17)


def _d(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


@pytest.mark.parametrize("raw", [None, "", "   ", "\n", " \t\n "])
def test_absent_empty_or_whitespace_is_the_empty_list(raw):
    got = de.unisolated_workspaces(raw, today=TODAY)
    assert got.active == frozenset() and got.expired == ()


@pytest.mark.parametrize(
    "spelling", [A1, A1.upper(), "{" + A1 + "}", f"  {A1}  ", "{" + A1.upper() + "}"]
)
def test_an_id_in_any_spelling_parses_to_one_id(spelling):
    got = de.unisolated_workspaces(f"{spelling}:{_d(30)}\n", today=TODAY)
    assert got.active == frozenset({uuid.UUID(A1)})


def test_entries_are_active_through_the_end_of_their_utc_date_and_expired_after():
    raw = f"{A1}:{_d(0)},{A2}:{_d(-1)},{A3}:{_d(183)}"
    got = de.unisolated_workspaces(raw, today=TODAY)
    assert got.active == frozenset({uuid.UUID(A1), uuid.UUID(A3)})
    assert got.expired == ((2, _d(-1)),)


@pytest.mark.parametrize(
    ("raw", "position"),
    [
        (f"not-a-uuid:{_d(1)}", 1),
        (f"{A1}:{_d(1)},{A2}", 2),  # a missing date
        (f"{A1}:{_d(1)},{A2}:", 2),
        (f"{A1}:2026-13-01", 1),  # an unparseable date
        (f"{A1}:20261201", 1),
        (f"{A1}:{_d(184)}", 1),  # more than 183 days after the boot date
        (f"{A1}:{_d(1)},,{A2}:{_d(1)}", 2),  # a stray comma
        (f"{A1}:{_d(1)},", 2),  # a trailing comma
        (f"{A1}:{_d(1)},{A1.upper()}:{_d(2)}", 2),  # a duplicate id, however spelled
    ],
)
def test_a_malformed_list_stops_the_boot_naming_the_position_never_the_text(raw, position):
    with pytest.raises(RuntimeError) as err:
        de.check_unisolated_list(raw, "production", today=TODAY)
    message = str(err.value)
    assert f"entry {position}" in message
    assert A1 not in message.lower() and A2 not in message.lower() and "not-a-uuid" not in message
    with pytest.raises(ValueError):  # the per-call parse refuses the same list
        de.unisolated_workspaces(raw, today=TODAY)


def test_the_boot_line_carries_the_counts_and_each_expired_entry_warns(caplog):
    raw = f"{A1}:{_d(30)},{A2}:{_d(-3)}"
    with caplog.at_level(logging.INFO, logger=de.log.name):
        got = de.check_unisolated_list(raw, "staging", today=TODAY, mode="process")
    assert len(got.active) == 1 and len(got.expired) == 1
    lines = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert ("INFO", "isolation=process; unisolated workspaces listed: 1 active, 1 expired") in lines
    assert (
        "WARNING",
        f"unisolated workspace entry 2 expired on {_d(-3)}; that workspace is refused",
    ) in lines
    assert not any(A1 in m or A2 in m for _, m in lines)


def test_an_empty_list_in_process_mode_warns_that_every_hosted_run_is_refused(caplog):
    with caplog.at_level(logging.INFO, logger=de.log.name):
        de.check_unisolated_list("", "production", today=TODAY, mode="process")
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        (
            "WARNING",
            "isolation=process; unisolated workspaces listed: 0 active, 0 expired"
            " — every hosted run will be refused",
        )
    ]


def test_a_lenient_stack_logs_nothing_but_still_refuses_a_malformed_list(caplog):
    with caplog.at_level(logging.INFO, logger=de.log.name):
        de.check_unisolated_list("", "development", today=TODAY, mode="process")
    assert caplog.records == []
    with pytest.raises(RuntimeError):
        de.check_unisolated_list("x:y", "development", today=TODAY)


def test_the_boot_check_reads_the_environment_when_given_none(monkeypatch):
    monkeypatch.setenv(de.UNISOLATED_ENV, f"{A1}:{_d(9)}")
    assert de.unisolated_workspaces(today=TODAY).active == frozenset({uuid.UUID(A1)})
