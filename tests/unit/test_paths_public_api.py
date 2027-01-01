"""The names first-party code imports from ``gtm_core.paths`` must actually exist.

`backend/services/runs/executor.py` and `backend/services/team_bundles.py` have imported
`find_repo_root` from `gtm_core.paths` since the multi-agent runtime feature shipped. The name was
never defined there, so every execution of those two lines raised `ImportError` — the prompt-run
path failed the run with `internal_error` and the team-bundles fallback would have done the same.

Nothing caught it. A local `from x import y` inside a function body is invisible to import-time
checks, Ruff reports nothing because the module genuinely exists, and the only test that reached
the executor line (`tests/live/test_p2_lifecycle.py`'s multi_worker test) was deselected by every
CI job, so it had never run.

These tests are deliberately static for the executor/team-bundles half: they read the source for
`from gtm_core.paths import ...` and check each imported name against the module, so a future dead
import fails here without needing a live run to execute the line.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import gtm_core.paths as paths

REPO = Path(__file__).resolve().parents[2]

#: Every first-party package that may import from gtm_core.paths.
_PACKAGES = ("agent", "backend", "gtm_core", "mcp_server")


def test_find_repo_root_is_public_and_is_the_repo_root():
    """The name the two call sites import, and what it must return."""
    assert paths.find_repo_root() == REPO
    # The in-package alias must not drift into a second implementation.
    assert paths._repo_root_default() == paths.find_repo_root()


def _paths_imports() -> list[tuple[Path, int, str]]:
    """Every `(file, line, name)` imported from gtm_core.paths across the first-party packages."""
    found: list[tuple[Path, int, str]] = []
    for pkg in _PACKAGES:
        for py in sorted((REPO / pkg).rglob("*.py")):
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"))
            except (
                OSError,
                SyntaxError,
            ):  # pragma: no cover - unreadable file is not this test's job
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or not node.module:
                    continue
                # Absolute `gtm_core.paths`, or a relative `from .paths import ...` inside gtm_core.
                absolute = node.module == "gtm_core.paths"
                relative = node.level and node.module == "paths" and py.parts[-2] == "gtm_core"
                if not (absolute or relative):
                    continue
                found.extend((py, node.lineno, alias.name) for alias in node.names)
    return found


def test_the_import_census_is_non_vacuous():
    """A census that found nothing would make the test below pass by accident."""
    assert len(_paths_imports()) >= 10, "no gtm_core.paths imports found — the walk is broken"


@pytest.mark.parametrize(
    ("rel", "lineno", "name"),
    [(p.relative_to(REPO).as_posix(), ln, n) for p, ln, n in _paths_imports()],
    ids=lambda v: str(v),
)
def test_every_name_imported_from_gtm_core_paths_exists(rel, lineno, name):
    assert hasattr(paths, name), (
        f"{rel}:{lineno} imports `{name}` from gtm_core.paths, which does not define it — "
        "that line raises ImportError whenever it runs"
    )
