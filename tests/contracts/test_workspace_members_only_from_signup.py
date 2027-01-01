"""PRD-081 GE-R1 item 2 (T1c): workspace_members rows come only from the sign-up trigger.

Scans every production package — not just ``backend/`` — for writes (INSERT / UPDATE) to
``workspace_members``, plus ``backend/schema/`` for the SQL ones. ``backend/`` is the only
package that writes that table TODAY, but it is not the only one that can reach the pool: the
MCP server, the agent runner, ``gtm_core`` and ``scripts/`` all open DB connections, so a
scanner pointed at ``backend/`` alone would pass a future invite or ownership-transfer write
from any of them (§R18: a guard that cannot see what it claims to cover is not a guard).
Asserts that the only INSERT is the sign-up trigger function ``bootstrap_workspace_for_new_user()``
and that it writes role ``'owner'``. When workspace invites are built later, this contract test is
the prompt to build ownership transfer and multi-member offboarding first.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
SCHEMA_DIR = BACKEND_DIR / "schema"

#: The production packages that can hold a DB connection. (`plugin/skills/` is left out
#: deliberately: it is de-branded, company-agnostic and never opens a pool.)
CODE_DIRS: tuple[Path, ...] = tuple(
    REPO_ROOT / name
    for name in ("backend", "gtm_core", "agent", "mcp_server", "cockpit", "scripts")
)

_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_WRITE_MEMBER_RE = re.compile(
    r"\b(INSERT\s+INTO|UPDATE)\s+(?:public\.)?workspace_members\b",
    re.IGNORECASE,
)
_SIGNUP_TRIGGER_INSERT_RE = re.compile(
    r"CREATE\s+OR\s+REPLACE\s+FUNCTION\s+bootstrap_workspace_for_new_user\s*\(\s*\)"
    r".*?"
    r"INSERT\s+INTO\s+workspace_members\s*\(\s*workspace_id\s*,\s*user_id\s*,\s*role\s*\)\s*"
    r"VALUES\s*\(\s*ws_id\s*,\s*NEW\.id\s*,\s*'owner'\s*\)",
    re.IGNORECASE | re.DOTALL,
)

# The migrations that define the sign-up trigger: the initial schema, the V009 SECURITY
# DEFINER replacement, and V085's slug-fix redefinition (PRD-101 PI-R1.3). Each is held to
# the same shape below: exactly one write, the trigger's 'owner' insert.
_ALLOWED_SCHEMA_FILES = frozenset(
    {
        "V001__data_spine.sql",
        "V009__rls_force_and_role.sql",
        "V085__financial_immutability_sweep_and_erasure.sql",
    }
)


def _strip_sql_comments(text: str) -> str:
    no_block = _BLOCK_COMMENT_RE.sub("", text)
    return _LINE_COMMENT_RE.sub("", no_block)


def find_workspace_member_writes(
    code_dirs: Iterable[Path] = CODE_DIRS,
    schema_dir: Path = SCHEMA_DIR,
) -> list[str]:
    """Return a list of violation descriptions for any disallowed write to workspace_members."""
    violations: list[str] = []

    for code_dir in code_dirs:
        if not code_dir.is_dir():
            violations.append(f"{code_dir}: expected production package is missing")
            continue
        root = REPO_ROOT if code_dir.is_relative_to(REPO_ROOT) else code_dir.parent
        for py_file in sorted(code_dir.rglob("*.py")):
            rel = py_file.relative_to(root)
            content = py_file.read_text(encoding="utf-8")
            for match in _WRITE_MEMBER_RE.finditer(content):
                line_no = content[: match.start()].count("\n") + 1
                violations.append(f"{rel}:{line_no}: unexpected Python write to workspace_members")

    seen_trigger_files: set[str] = set()
    for sql_file in sorted(schema_dir.glob("*.sql")):
        stripped = _strip_sql_comments(sql_file.read_text(encoding="utf-8"))
        matches = list(_WRITE_MEMBER_RE.finditer(stripped))
        if not matches:
            continue
        if sql_file.name not in _ALLOWED_SCHEMA_FILES:
            violations.append(
                f"backend/schema/{sql_file.name}: unexpected workspace_members write outside sign-up trigger"
            )
            continue
        if len(matches) != 1:
            violations.append(
                f"backend/schema/{sql_file.name}: expected exactly 1 workspace_members write, found {len(matches)}"
            )
            continue
        if not _SIGNUP_TRIGGER_INSERT_RE.search(stripped):
            violations.append(
                f"backend/schema/{sql_file.name}: workspace_members insert is not inside "
                "bootstrap_workspace_for_new_user() writing role 'owner'"
            )
        seen_trigger_files.add(sql_file.name)

    missing = _ALLOWED_SCHEMA_FILES - seen_trigger_files
    if missing and schema_dir == SCHEMA_DIR:
        violations.append(f"missing expected sign-up trigger files: {sorted(missing)}")

    return violations


@pytest.mark.private_tree
def test_t1c_workspace_members_written_only_by_signup_trigger_as_owner() -> None:
    """T1c (GE-R1 item 2): only bootstrap_workspace_for_new_user() inserts into workspace_members, with 'owner'."""
    assert find_workspace_member_writes() == []


def test_t1c_detector_flags_non_owner_or_route_writes(tmp_path: Path) -> None:
    """Negative control (§R18): route inserts and non-owner role inserts are flagged."""
    fake_backend = tmp_path / "backend"
    fake_schema = fake_backend / "schema"
    fake_schema.mkdir(parents=True)

    (fake_backend / "invite.py").write_text(
        "await conn.execute(\"INSERT INTO workspace_members (workspace_id, user_id, role) VALUES ($1, $2, 'member')\")\n",
        encoding="utf-8",
    )
    (fake_schema / "V099__invites.sql").write_text(
        "INSERT INTO workspace_members(workspace_id, user_id, role) VALUES (ws_id, u_id, 'member');\n",
        encoding="utf-8",
    )

    problems = find_workspace_member_writes(code_dirs=(fake_backend,), schema_dir=fake_schema)
    assert any("invite.py" in p for p in problems), problems
    assert any("V099__invites.sql" in p for p in problems), problems


@pytest.mark.private_tree
def test_t1c_detector_reads_every_production_package(tmp_path: Path) -> None:
    """Negative control (§R18): a write from a package OUTSIDE backend/ is seen too."""
    for name in ("gtm_core", "agent", "mcp_server", "cockpit", "scripts"):
        pkg = tmp_path / name
        pkg.mkdir()
        (pkg / "members.py").write_text(
            'SQL = "INSERT INTO workspace_members (workspace_id, user_id, role) '
            "VALUES ($1, $2, 'owner')\"\n",
            encoding="utf-8",
        )
        problems = find_workspace_member_writes(code_dirs=(pkg,), schema_dir=tmp_path / "nope")
        assert any(f"{name}/members.py" in p for p in problems), (name, problems)
    # and every package the real scan claims to cover actually exists
    assert find_workspace_member_writes(code_dirs=CODE_DIRS, schema_dir=SCHEMA_DIR) == []
