"""How long one run input may be: the limits, and the check that lists every value over its own.

A run's ``inputs`` are what a person types to start work, and each value goes into every step's prompt.
The limit is declared where the input is (``[[settings]]`` in ``packs/<pack>/inputs.toml``: ``text =
"line"`` or ``"long"``, or an exact ``max_length``), so a new setting has one without asking for it, and
the catalogue shows it as ``max_length``. Lengths are counted in characters (Unicode code points,
Python's ``len``), never bytes: a limit means the same in every language.

The numbers are generous on purpose. They stop a pasted document in a one-line field, not a long answer.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Protocol, TypedDict

#: A name, a domain, an amount: one line. The default for a setting that declares nothing. Never below
#: a schedule's whole-``inputs`` cap (``MAX_INPUTS_BYTES``), so no saved schedule can be over it.
LINE_MAX_LENGTH = 4_096
#: Free text about the work: notes on an account or a meeting, a list of people, markets, a policy.
LONG_MAX_LENGTH = 10_000
#: A key no setting declares. Callers may send one (it reaches the prompt), so it is held to the size of
#: the largest caller-supplied document slot, 64 Ki, and not to a form field's.
UNDECLARED_MAX_LENGTH = 65_536

#: The closed set of ``text`` values a ``[[settings]]`` entry may declare.
TEXT_KINDS: Mapping[str, int] = {"line": LINE_MAX_LENGTH, "long": LONG_MAX_LENGTH}


class _Setting(Protocol):
    @property
    def key(self) -> str: ...
    @property
    def max_length(self) -> int: ...


class OverLimit(TypedDict):
    """One value over its limit, as the refusal lists it."""

    key: str
    max_length: int
    length: int


def inputs_over_limit(
    settings: Iterable[_Setting], inputs: Mapping[str, str], own: Mapping[str, str] | None = None
) -> list[OverLimit]:
    """``[{key, max_length, length}]`` for every value in ``inputs`` over its limit, in the order sent.

    ``own`` is what the company's ``PROFILE.md`` holds, by key. A value equal to it is never over: the
    catalogue hands it out as the field's ``default`` and clients send it back, so refusing it would block a run over
    text the person did not type here. A long key is cut to 64 characters in the report.
    """
    limits = {s.key: s.max_length for s in settings}
    over: list[OverLimit] = []
    for key, value in inputs.items():
        limit = limits.get(key, UNDECLARED_MAX_LENGTH)
        if len(value) <= limit:
            continue
        held = (own or {}).get(key, "").strip()
        if held and held == value.strip():
            continue
        over.append({"key": key[:64], "max_length": limit, "length": len(value)})
    return over
