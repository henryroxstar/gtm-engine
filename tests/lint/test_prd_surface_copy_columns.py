"""Every requirement in PRD-075 A1 section 1.A has a copy column (test plan T42a, A1-R20).

The surface table says, per requirement, what happens on each of the three copies of a company: C1
hosted, C2 operator VPS, C3 laptop. A row with a copy missing is a requirement that says nothing about
that copy, which is how a "delete" ended up described for the hosted tenant and nowhere else. The table is
parsed from the PRD itself, so a row added later is held to the same rule.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PRD = REPO / "docs" / "prds" / "2026-11-03-prd-075-a1-profile-state-write-contract.md"
COPIES = ("C1", "C2", "C3")

pytestmark = pytest.mark.skipif(not PRD.is_file(), reason="the PRD is private to the engine repo")


def surface_table(text: str) -> tuple[list[str], list[list[str]]]:
    """The header cells and the data rows of the table under ``### 1.A``."""
    start = text.index("### 1.A")
    end = text.index("\n### ", start + 1)
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in text[start:end].splitlines()
        if line.lstrip().startswith("|")
    ]
    assert len(rows) > 2, "section 1.A holds no table"
    header, separator, data = rows[0], rows[1], rows[2:]
    assert all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator), "no header separator row"
    return header, data


def uncovered(header: list[str], data: list[list[str]]) -> list[str]:
    """The ``requirement / copy`` pairs the table leaves blank or has no column for."""
    columns = {c: next((i for i, h in enumerate(header) if h.startswith(c)), None) for c in COPIES}
    out = [f"(header) / {copy}" for copy, index in columns.items() if index is None]
    for row in data:
        for copy, index in columns.items():
            if index is not None and (len(row) <= index or not row[index].strip(" -")):
                out.append(f"{row[0]} / {copy}")
    return out


def test_every_requirement_row_says_what_happens_on_each_copy():
    header, data = surface_table(PRD.read_text(encoding="utf-8"))
    assert len(data) >= 7, "the surface table lost rows"
    assert all(row[0].startswith("A1-R") for row in data), "a row names no requirement"
    assert uncovered(header, data) == []


def test_every_requirement_the_table_names_is_one_the_prd_states():
    text = PRD.read_text(encoding="utf-8")
    _, data = surface_table(text)
    stated = set(re.findall(r"`A1-R(\d+)`", text[text.index("### 1.B") :]))
    for row in data:
        named = re.findall(r"\bR(\d+)", row[0])
        assert named, f"{row[0]!r} names no requirement number"
        for number in named:
            assert number in stated, f"1.A cites R{number}, which section 1.B does not state"


# ── controls: the check goes red on each bad shape ────────────────────────────────────────────

_TABLE = """### 1.A Surfaces
| Requirement | C1 hosted | C2 operator VPS | C3 laptop |
|---|---|---|---|
| A1-R2 card save | applies | n/a | n/a |
| A1-R5 liveness | applies | folder has PROFILE.md | same as C2 |

### 1.B Next
"""


def test_control_a_complete_table_passes():
    assert uncovered(*surface_table(_TABLE)) == []


def test_control_a_row_with_a_copy_left_blank_is_reported():
    broken = _TABLE.replace("| applies | n/a | n/a |", "| applies | n/a |  |")
    assert uncovered(*surface_table(broken)) == ["A1-R2 card save / C3"]


def test_control_a_row_that_stops_short_is_reported():
    broken = _TABLE.replace("| applies | n/a | n/a |", "| applies |")
    assert uncovered(*surface_table(broken)) == ["A1-R2 card save / C2", "A1-R2 card save / C3"]


def test_control_a_table_without_a_copy_column_is_reported():
    broken = _TABLE.replace(" | C3 laptop |", " |").replace("| n/a | n/a |", "| n/a |")
    assert "(header) / C3" in uncovered(*surface_table(broken))
