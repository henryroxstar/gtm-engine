"""A stand-in for Saleshandy's Do Not Contact list, for tests whose subject is something else.

An approved enrolment reads that list and enrols nobody when it cannot, so a test that fakes only the
enrol request has to say what the list holds.
"""

from __future__ import annotations

from agent.dnc_read import DncRead, split_values


def saleshandy_list(monkeypatch, *values: str) -> None:
    """Saleshandy answers its list with ``values`` (none: a list that is really empty)."""

    async def read(_tools):
        return DncRead("ok", *split_values(values))

    monkeypatch.setattr("agent.enroll_dnc.read_provider_dnc", read)
