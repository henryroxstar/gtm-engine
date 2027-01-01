"""Hosted shell-model misreads found by the 2026-11-17 skill-command trace, pinned for the PRD-086 follow-up.

Each test states what SHOULD hold and is ``xfail(strict=True)`` because the shell model (``agent/shell_paths.py``,
owned by PRD-086 at the time) does not hold it yet. When the classifier is fixed the test XPASSes, strict turns
that into a failure, and the marker comes off.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.permissions import classify_tool

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def hosted(tmp_path_factory) -> Iterator[Confinement]:
    mp = pytest.MonkeyPatch()
    mp.setenv("GTM_WORKSPACES_ROOT", str(tmp_path_factory.mktemp("workspaces")))
    prepare_workspace_cwd("ws-demo", REPO)
    yield Confinement.for_workspace("ws-demo", REPO)
    mp.undo()


def _allowed(cmd: str, c: Confinement) -> bool:
    return classify_tool("Bash", {"command": cmd}, confine=c) == "allow"


@pytest.mark.xfail(
    strict=True, reason="F1: media_fetch --dest is content/<profile>-relative, read as cwd-relative"
)
def test_f1_media_fetch_dest_is_relative_to_the_content_tree(hosted):
    cmd = (
        "uv run python -m gtm_core.media_fetch --profile demo --url https://example.com/a.jpg "
        "--dest video/demo/heygen/look-preview.jpg"
    )
    assert _allowed(cmd, hosted)


@pytest.mark.xfail(strict=True, reason="F2: text after a shell comment is read as a path operand")
def test_f2_a_trailing_comment_is_not_an_operand(hosted):
    cmd = "python -m gtm_core.resolve_knowledge product.md --profile demo   # per-product/profile knowledge"
    assert _allowed(cmd, hosted)


@pytest.mark.xfail(
    strict=True, reason="F3: NAME=$(cmd) is refused as an unresolvable PATH though no path is named"
)
def test_f3_an_assignment_from_a_safe_substitution(hosted):
    assert _allowed("STAMP=$(date -u +%F)", hosted)


def test_f2_and_f3_stay_refused_when_they_do_name_a_place_outside(hosted):
    """The fix must not over-correct: a real outside path in either position is still refused."""
    assert not _allowed("cat /etc/passwd   # a comment", hosted)
    assert not _allowed("X=$(cat /etc/passwd)", hosted)
