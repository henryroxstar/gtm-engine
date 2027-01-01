"""§R12 positive control for the `private_tree` skip: the detector must agree with the tree it is in.

`tests/conftest.py` skips every ``private_tree``-marked test when it decides this is a public OSS
cut, and that decision rests on ONE file existing: ``scripts/oss-export.sh``. Rename or move it and
every marked module silently skips — including the modules whose own guards exist to stop a
contract going dark. A marked test cannot catch that, because the skip is applied at collection,
before any test body runs.

**So this module must never carry the marker.** It is the one unmarked check on the detector, and
it cross-checks it against two directories the carve also removes (``docs/prds/`` and
``backend/``): if either is present, this is the private tree and the detector must say so.

Found by the invariant review of the carve-safety change on 2026-11-16, which pointed out that
"a route losing live coverage can never turn into a quiet skip" was stronger than the detector
supported — the probe had no positive control. This is it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: Directories the carve withholds, any one of which means "this is the private tree".
#: `docs/prds` is the primary; `backend` is a second so a docs reorganisation alone cannot
#: silently turn this check into a permanent skip. Every entry must satisfy
#: `test_every_private_only_signal_is_one_the_carve_withholds` below — an entry the carve
#: actually ships makes BOTH checks above fail inside the cut, which is how `.claude` (created
#: there by `mkdir -p "$DEST/.claude"`) was wrong here until 2026-11-16.
_PRIVATE_ONLY_DIRS = ("docs/prds", "backend")


def _private_signals() -> list[str]:
    return [d for d in _PRIVATE_ONLY_DIRS if (REPO / d).is_dir()]


def test_the_detector_file_is_where_conftest_looks_for_it():
    """The detector is a path, so it rots like one. Named here so a move is caught, not inferred."""
    if not _private_signals():
        pytest.skip("no private-only directory present: public cut or partial checkout")
    assert (REPO / "scripts" / "oss-export.sh").is_file(), (
        f"{_private_signals()} present, so this is the private tree, but "
        "scripts/oss-export.sh — the file tests/conftest.py uses to detect a public cut — is not "
        "where it looks. Every private_tree-marked test is now skipping silently. Move the "
        "detector back, or update tests/conftest.py and this test together."
    )


def test_the_public_cut_detector_agrees_with_a_second_private_only_signal():
    """The assertion the marked guards cannot make for themselves."""
    from tests.conftest import IS_PUBLIC_CUT

    signals = _private_signals()
    if not signals:
        pytest.skip("no private-only directory present: public cut or partial checkout")
    assert not IS_PUBLIC_CUT, (
        f"{signals} present, so this is the private tree, but tests/conftest.py's IS_PUBLIC_CUT "
        "says otherwise. Every private_tree-marked test is skipping, including the route-coverage "
        "contract and its own input guard. Fix the detector; do not widen this test."
    )


def test_every_private_only_signal_is_one_the_carve_withholds():
    """The control on the signals themselves — the check that was missing.

    A signal the carve SHIPS inverts both assertions above: inside the cut the signal is
    present, so they conclude "private tree" and then fail on a detector that is correctly
    absent. `.claude` was exactly that — not in the export's ALLOW_DIRS, so an allowlist check
    would have passed it, but created directly with ``mkdir -p "$DEST/.claude"``. Writing into
    ``$DEST`` is therefore what this reads, because that is what "ships" means here.
    """
    export = REPO / "scripts" / "oss-export.sh"
    if not export.is_file():
        pytest.skip("scripts/oss-export.sh absent: public cut or partial checkout")
    body = export.read_text(encoding="utf-8")
    shipped = [d for d in _PRIVATE_ONLY_DIRS if f"$DEST/{d}" in body]
    assert not shipped, (
        f"{shipped} is listed as private-only, but scripts/oss-export.sh writes it into the cut "
        'via "$DEST/". A directory the carve ships cannot be a private-tree signal: inside the '
        "cut it would be present, the two checks above would conclude they are in the private "
        "tree, and both would fail on a detector that is correctly absent. Drop the entry or "
        "pick a directory the carve withholds."
    )


def test_this_module_is_not_private_tree_marked():
    """A marker here would make this control skip in exactly the case it exists to catch.

    Checked by AST, not by searching for the word: this module's own docstrings discuss the
    marker, so a text search would either flag itself or be defeated by rewording.
    """
    import ast

    found: list[str] = []
    for node in ast.walk(ast.parse(Path(__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
        ):
            found.append("pytestmark")
        if isinstance(node, ast.Attribute) and node.attr == "private_tree":
            found.append("pytest.mark.private_tree")
    assert not found, (
        f"this module must not use the private_tree marker (found {sorted(set(found))}): the skip "
        "it guards would then apply to the guard itself"
    )
