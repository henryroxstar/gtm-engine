"""T51 (PRD-075 A1-R13.9): a hosted run cannot Write or Edit an opt-out ledger.

The suppression ledger is the record that keeps a person who opted out from being contacted. A run
that could edit it could erase an opt-out; the workspace ledger (``content/_workspace/``) holds the
opt-outs of every company in the workspace, so it is protected the same way as ``_system``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.path_confinement import LEDGER, Confinement, check_write


@pytest.fixture
def confined(tmp_path: Path) -> tuple[Confinement, Path]:
    c = Confinement.for_workspace("ws-fictional-1", tmp_path, profile_name="acme")
    content = c.write_roots[0]
    content.mkdir(parents=True, exist_ok=True)
    return c, content


@pytest.mark.parametrize(
    "rel",
    [
        "acme/prospects/sequences/.pool/suppression.csv",  # the company ledger
        "acme/prospects/.pool/suppression.csv",  # an old spelling, until the fold removes it
        "_workspace/suppression.csv",  # the workspace ledger (C1)
        "_workspace/anything-else.csv",  # nothing under _workspace is a tenant write
    ],
)
def test_a_hosted_run_cannot_write_an_opt_out_ledger(confined, rel):
    c, content = confined
    target = content / rel
    assert check_write(str(target), c, c.cwd) == (LEDGER, str(target))


def test_control_an_ordinary_content_file_is_writable(confined):
    c, content = confined
    assert (
        check_write(str(content / "acme" / "accounts" / "example-co" / "brief.md"), c, c.cwd)
        is None
    )
