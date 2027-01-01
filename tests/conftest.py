"""Repo-wide pytest guard: don't let a tests/ package shadow a real package.

A ``tests/mcp/`` package used to live here. Under pytest's default ``prepend`` import
mode, collecting any test inside a tests-tree package (i.e. any ``tests/<x>/`` that
ships ``__init__.py``) puts this ``tests/`` directory itself on ``sys.path``. With
``tests/`` on the path, a bare ``import mcp`` bound ``tests/mcp/`` — a stub with no
``types``/``server`` submodules — instead of the pip-installed ``mcp``. The real
Claude Agent SDK does ``from mcp.types import ToolAnnotations`` at import time and the
``agent.mcp.*`` workers do ``from mcp.server.fastmcp import FastMCP``, so both died
with ``ModuleNotFoundError`` — but only under collection orders that put ``tests/`` on
the path before ``mcp`` was first imported, which made the suite order-dependent.

The dead ``tests/mcp/`` stub has been removed (its tests live in
``tests/test_deck_mcp_server.py`` at the top level). This guard generalizes the single
hardcoded check that incident left behind: it runs at collection and fails the whole
suite loudly if a ``tests/<x>/__init__.py`` reappears for ANY ``<x>`` that names a real
top-level package this repo or its venv provides — ``mcp`` (the incident), or the
repo's own ``agent``/``backend``/``cockpit``/``gtm_core``/``mcp_server`` (a directory
under ``tests/`` sharing one of those names is a live shadow waiting for someone to add
an ``__init__.py`` to it, same mechanism, different victim). Today only
``tests/journey/`` has one, and ``journey`` isn't in the list, so this guard is
currently a no-op — it exists to stay that way.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

# Hand-maintained, not derived: a derived list (e.g. "every dir at repo root with an
# __init__.py") would need the same sys.path-timing care this guard exists to sidestep,
# and the point is to be trivially auditable, not clever. Extend when a new top-level
# package is added to the repo (or a new PyPI dependency the SDK/workers import bare).
_ALL_CANDIDATE_PACKAGES = frozenset(
    {
        "agent",
        "backend",
        "cockpit",
        "gtm_core",
        "mcp_server",
        "mcp",
        "plugin",
        "scripts",
    }
)
_REPO = Path(__file__).resolve().parent.parent
_SHADOWABLE_PACKAGE_NAMES = frozenset(
    name for name in _ALL_CANDIDATE_PACKAGES if name == "mcp" or (_REPO / name).is_dir()
)


def _shadowing_init_files(tests_dir: Path) -> list[Path]:
    """``tests/<x>/__init__.py`` files where ``<x>`` collides with a real package name."""
    return sorted(
        init
        for init in tests_dir.glob("*/__init__.py")
        if init.parent.name in _SHADOWABLE_PACKAGE_NAMES
    )


_violations = _shadowing_init_files(Path(__file__).resolve().parent)
assert not _violations, (
    f"{[str(p) for p in _violations]} would shadow a real top-level package once pytest "
    "puts tests/ on sys.path under the default 'prepend' import mode (see this module's "
    "docstring for the tests/mcp/ incident this generalizes). Move these tests to a "
    "directory name that doesn't collide with agent/backend/cockpit/gtm_core/mcp_server/"
    "mcp/plugin/scripts, or make the directory a namespace package (no __init__.py)."
)


# ── Private-tree-only tests (the OSS carve is a genuinely different tree) ────────
# `scripts/oss-export.sh` carves a public cut of this repo: only `profiles/_template`
# ships, `scripts/` is reduced to `bootstrap.sh`, `backend/`, `mcp_server/`, `systemd/`
# and `docs/prds/` are withheld, `.claude/` and `deploy/` ship only a small public set
# from `oss/overlays/`, and `docker-compose.yml` is swapped for the overlay version. A
# test that runs a private hook or operator script, or scans `backend/`, is in the same
# position as the census tests below. Some
# contract tests assert over a census that only the private tree has — "at least three
# committed tenant profiles", "some profile activates the `inbound` pack", "the two
# SHIPPING_DOCS arrays agree" (one of them lives in the un-carved oss-export.sh). Those
# assertions are correct HERE and vacuous THERE, and the export runs the whole suite
# inside the carve as a release gate, so an unguarded one fails the export rather than
# finding a bug. Mark such a test `@pytest.mark.private_tree`.
#
# The detector is the un-carved export script itself — one unambiguous file, and the
# same signal a public clone would see, because a public clone IS the carve. It is
# deliberately NOT "count the profiles": that would silently start skipping in the
# private tree the moment a profile was renamed.
#
# This marker is for a test whose PREMISE the carve removes. It is never the fix for a
# test that fails in the carve because the shipped artifact is wrong — an overlay that
# has drifted behind the file it shadows is a real public defect, and skipping it there
# is how the drift ships.
#
# Nothing at PR time tells you a test needs this marker. The nightly `oss-carve` workflow
# runs the real export against `dev` and reports an unmarked one the next morning.
_REPO_ROOT = Path(__file__).resolve().parents[1]
_OSS_EXPORT_SCRIPT = _REPO_ROOT / "scripts" / "oss-export.sh"
IS_PUBLIC_CUT = not _OSS_EXPORT_SCRIPT.exists()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip `private_tree`-marked tests when running inside a public carve."""
    if not IS_PUBLIC_CUT:
        return
    skip = pytest.mark.skip(
        reason="private-tree-only: this assertion's premise does not exist in the OSS carve"
    )
    for item in items:
        if "private_tree" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def one_product_profiles(tmp_path: Path) -> Path:
    """A private, writable copy of ``tests/fixtures/one_product/profiles`` (fictional tenants).

    ``realshape`` is the live shape (the default product's files at profile level, a second product
    under ``products/``), ``oneprod`` one product with no product files, ``branddirs`` three
    product folders that hold only brand and product docs. A test mutates its own copy freely.
    """
    import shutil

    dest = tmp_path / "profiles"
    shutil.copytree(Path(__file__).parent / "fixtures" / "one_product" / "profiles", dest)
    return dest


@pytest.fixture
def live_company(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every company reads as live (PRD-075 A1-R15) for a test whose database is a fake.

    The worker claim and admission refuse a company with no ``profiles`` row, so a fake connection that
    holds no rows would refuse every run. A fake test is about something else, so it states the answer to
    "is this company live" here, once, instead of modelling rows and folders. The real predicate is held
    by ``tests/backend/test_profile_liveness_live.py`` against a real Postgres.
    """

    async def live(conn, workspace_id, profile, profiles_root):
        return "live"

    monkeypatch.setattr("backend.profile_live.row_state", live)
    monkeypatch.setattr("backend.services.runs.admission.agents.row_state", live)


@pytest.fixture
def isolation_lifted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every workspace may run in process mode (PRD-086 HS-R6, ``086-D13``) for a test about something else.

    pytest runs with ``ENV`` unset, which is hardened, and in process mode with no
    ``GTM_UNISOLATED_WORKSPACE_IDS``, so admission and the worker's first claim refuse every run ``403
    hosted_isolation_unavailable``. A suite that admits or claims runs to test another rule states the
    answer to "may this workspace run unisolated" here, once. Never autouse: a test of hardened behaviour
    must meet the rule. The rule itself is held by ``tests/backend/test_hosted_isolation_admission.py``.

    The public cut ships no ``backend/``, so it has no admission to lift and this is a no-op there.
    """
    if importlib.util.find_spec("backend") is None:
        return
    monkeypatch.setattr(
        "backend.services.runs.principal_admission.isolation_refusal", lambda *a, **k: None
    )


@pytest.fixture(autouse=True)
def _no_inherited_git_location(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that makes its own repository must not inherit the one the caller is inside.

    Run from a git hook (the pre-push gate), the environment carries ``GIT_DIR`` and friends; a test that
    runs ``git init`` or ``git clone`` in a temp folder then works on the hook's repository, or none.
    Tests that need a git location set it themselves.
    """
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _reset_gtm_settings_cache():
    """Ensure cached startup Settings never leaks across tests that monkeypatch os.environ."""
    import sys

    settings_mod = sys.modules.get("gtm_core.settings")
    if settings_mod is not None:
        settings_mod._cached_settings = None
    yield
    settings_mod = sys.modules.get("gtm_core.settings")
    if settings_mod is not None:
        settings_mod._cached_settings = None
