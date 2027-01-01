"""Contract: every test directory under tests/ is included in .github/workflows/ci.yml tests-sharded.

Added in response to Issue #490:
When the test suite was sharded across 5 parallel shards in ci.yml, the matrix hardcoded
specific directory paths. Any newly created test directory (e.g., tests/adhoc/ or a future
tests/perf/) would silently be omitted from CI unless explicitly added to ci.yml.

This contract test scans the tests/ tree on disk, discovers every directory containing test
files, and asserts that each one is explicitly assigned to a shard in ci.yml. It also verifies
that no dead or non-existent paths remain in the shard definitions.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
TESTS_DIR = REPO_ROOT / "tests"

# Directories under tests/ that contain fixtures, test data, or helper modules, not runnable test suites
NON_TEST_DIRECTORIES = frozenset(
    {
        "fixtures",
        "perf",
        "__pycache__",
        ".pytest_cache",
    }
)


def _extract_sharded_test_paths(ci_content: str) -> list[str]:
    """Parse shard path strings from the `tests-sharded` job in ci.yml."""
    start_marker = "tests-sharded:"
    if start_marker not in ci_content:
        raise AssertionError("Could not find `tests-sharded:` job in ci.yml")

    job_text = ci_content.split(start_marker, 1)[1]
    # Terminate at next job at 2-space indentation
    next_job_match = re.search(r"\n  [a-zA-Z0-9_-]+:\n", job_text)
    if next_job_match:
        job_text = job_text[: next_job_match.start()]

    paths: list[str] = []
    # Match lines like `paths: tests/unit/` or lines following `paths: >-`
    in_paths_block = False
    for line in job_text.splitlines():
        trimmed = line.strip()
        if not trimmed or trimmed.startswith("#"):
            continue

        if trimmed.startswith("paths:"):
            rest = trimmed[len("paths:") :].strip()
            if rest in (">-", ">", "|"):
                in_paths_block = True
                continue
            else:
                in_paths_block = False
                for token in rest.split():
                    paths.append(token.strip())
                continue

        if in_paths_block:
            # Check if this line is still part of the indented paths block
            if line.startswith("            ") or line.startswith("              "):
                for token in trimmed.split():
                    paths.append(token.strip())
            else:
                in_paths_block = False

    return paths


def _extract_fast_tier_dirs(ci_content: str) -> set[str]:
    """The directories the `fast-tests` job runs in full (its `pytest (fast tier)` step).

    They run there on every event a shard runs on, so a shard must not run them again: that
    duplicate cost ~9 minutes per run (2026-11-07). They count as covered for the check below.
    """
    job = ci_content.split("\n  fast-tests:\n", 1)[1]
    nxt = re.search(r"\n  [a-zA-Z0-9_-]+:\n", job)
    job = job[: nxt.start()] if nxt else job
    match = re.search(
        r"- name: pytest \(fast tier\)\n\s+run: python -m pytest ((?:tests/\S+\s*)+)", job
    )
    assert match, "could not find the `pytest (fast tier)` step in the fast-tests job"
    return {tok.strip("/")[len("tests/") :] for tok in match.group(1).split()}


def test_ci_sharded_paths_exist_on_disk():
    """Every path listed in tests-sharded matrix must actually exist."""
    assert CI_YML_PATH.exists(), f"Missing CI workflow file: {CI_YML_PATH}"
    ci_text = CI_YML_PATH.read_text(encoding="utf-8")
    shard_paths = _extract_sharded_test_paths(ci_text)

    on_disk_test_dirs = [
        d for d in (REPO_ROOT / "tests").iterdir() if d.is_dir() and any(d.rglob("test_*.py"))
    ]
    min_expected = min(20, len(on_disk_test_dirs))
    assert len(shard_paths) >= min_expected, (
        f"Expected at least {min_expected} shard paths in ci.yml, found {len(shard_paths)}"
    )

    for rel_path in shard_paths:
        if "*" in rel_path:
            # Glob pattern (e.g. tests/test_*.py)
            matching = list(REPO_ROOT.glob(rel_path))
            assert len(matching) > 0, f"Shard path pattern {rel_path} matched 0 files"
        else:
            full_path = REPO_ROOT / rel_path
            assert full_path.exists(), f"Shard path {rel_path} in ci.yml does not exist on disk"


def test_all_test_directories_are_covered_by_ci_shards():
    """Every directory under tests/ containing test files must be assigned to a CI shard.

    Catches silent test omissions in CI when new test directories are introduced (Issue #490).
    """
    assert CI_YML_PATH.exists(), f"Missing CI workflow file: {CI_YML_PATH}"
    ci_text = CI_YML_PATH.read_text(encoding="utf-8")
    shard_paths = _extract_sharded_test_paths(ci_text)

    # Normalize shard directories (e.g. "tests/unit/" -> "unit")
    covered_dirs = set()
    for p in shard_paths:
        cleaned = p.strip("/")
        if cleaned.startswith("tests/"):
            sub = cleaned[len("tests/") :]
            if "/" not in sub and not sub.startswith("test_"):
                covered_dirs.add(sub)

    # Discover all directories directly under tests/ that contain test files
    discovered_test_dirs = set()
    for child in TESTS_DIR.iterdir():
        if not child.is_dir():
            continue
        if child.name in NON_TEST_DIRECTORIES or child.name.startswith("."):
            continue

        # Check if the directory or any subdirectory contains python test files
        has_tests = any(
            f.name.startswith("test_") and f.name.endswith(".py") for f in child.rglob("*.py")
        )
        if has_tests:
            discovered_test_dirs.add(child.name)

    # A directory split across shards by globs (tests/media, 2026-11-07) is covered only when every
    # test file in it matches one of those globs: a file the globs miss would silently never run.
    globs_by_dir: dict[str, list[str]] = {}
    for p in shard_paths:
        if "*" in p and p.startswith("tests/") and p.count("/") == 2:
            d, pat = p[len("tests/") :].split("/", 1)
            globs_by_dir.setdefault(d, []).append(pat)
    for d, pats in globs_by_dir.items():
        files = sorted(f for f in (TESTS_DIR / d).rglob("test_*.py"))
        missed = [
            str(f.relative_to(REPO_ROOT)) for f in files if not any(f.match(pt) for pt in pats)
        ]
        assert not missed, f"tests/{d} is split across shards by {pats}, which miss {missed}"
        assert all(f.parent == TESTS_DIR / d for f in files), (
            f"tests/{d} has test files in a subfolder, which a shard glob does not reach"
        )
        covered_dirs.add(d)

    fast_tier = _extract_fast_tier_dirs(ci_text)
    uncovered_dirs = discovered_test_dirs - covered_dirs - fast_tier
    assert not uncovered_dirs, (
        f"The following test directories are present under tests/ but are NOT included in "
        f".github/workflows/ci.yml `tests-sharded` matrix or the fast tier: {sorted(uncovered_dirs)}.\n"
        f"Every test directory must be assigned to a shard in ci.yml so that CI actually executes it.\n"
        f"See GitHub Issue #490."
    )


def test_a_directory_runs_in_the_fast_tier_or_a_shard_never_both():
    """The fast tier runs on every event a shard does, so running its directories again in a shard
    is pure duplicate time. And the fast job must actually run wherever the shards do."""
    ci_text = CI_YML_PATH.read_text(encoding="utf-8")
    shard_dirs = {
        p.strip("/")[len("tests/") :]
        for p in _extract_sharded_test_paths(ci_text)
        if p.strip("/").startswith("tests/") and "*" not in p
    }
    both = _extract_fast_tier_dirs(ci_text) & shard_dirs
    assert not both, f"run in both the fast tier and a shard: {sorted(both)}"

    fast_if_m = re.search(r"\n  fast-tests:\n(?:.*\n)*?    if: (.+)\n", ci_text)
    assert fast_if_m is not None
    fast_if = fast_if_m.group(1)
    for event in ("pull_request", "workflow_dispatch"):
        assert event in fast_if, f"fast-tests no longer runs on {event}, where the shards do"


def test_all_test_files_match_at_most_one_shard():
    """Every test_*.py under tests/ matches at most one shard (disjoint partitioning)."""
    assert CI_YML_PATH.exists()
    ci_text = CI_YML_PATH.read_text(encoding="utf-8")
    shard_paths = _extract_sharded_test_paths(ci_text)

    # Check for duplicate path tokens in ci.yml
    assert len(shard_paths) == len(set(shard_paths)), (
        f"Duplicate path entries in ci.yml tests-sharded: "
        f"{[p for p in shard_paths if shard_paths.count(p) > 1]}"
    )

    all_test_files = [
        f
        for f in TESTS_DIR.rglob("test_*.py")
        if not any(part in NON_TEST_DIRECTORIES or part.startswith(".") for part in f.parts)
    ]

    for test_file in all_test_files:
        rel_path = str(test_file.relative_to(REPO_ROOT))
        matched_shards = []
        for sp in shard_paths:
            if "*" in sp:
                dir_part, pat = sp.rsplit("/", 1)
                if str(test_file.parent.relative_to(REPO_ROOT)) == dir_part and test_file.match(
                    pat
                ):
                    matched_shards.append(sp)
            else:
                norm_sp = sp.strip("/")
                if rel_path.startswith(norm_sp + "/"):
                    matched_shards.append(sp)
        assert len(matched_shards) <= 1, (
            f"Test file {rel_path} matched multiple shards: {matched_shards}"
        )
