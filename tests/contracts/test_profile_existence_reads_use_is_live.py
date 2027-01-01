"""T34 (static half), PRD-075 A1-R15: every read of company existence from ``profiles`` asks
``backend/profile_live.py``.

"Is this company live" has one answer (row, not ``deleting_at``, ``PROFILE.md``), so no gateway module may
answer it with its own ``SELECT ... FROM profiles`` (or ``JOIN`` / ``UPDATE profiles``). Every such statement in ``backend/`` and
``mcp_server/`` is either inside ``backend/profile_live.py`` or listed below, per file, with how many it
holds and why it is not an existence read (or why liveness is decided elsewhere). A new site, or one more
in a listed file, fails until it goes through ``profile_live`` or is listed with a reason.

The planted control proves the scanner sees a site at all.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("backend", "mcp_server")
THE_PREDICATE = "backend/profile_live.py"

#: ``FROM profiles``, ``JOIN profiles``, ``UPDATE profiles`` (an UPDATE ... WHERE reads the row it names), the
#: comma join ``FROM workspaces w, profiles p`` and the alias forms ``profiles p`` / ``profiles AS p`` that
#: follow any of them. A bare ``INSERT INTO profiles`` is a writer, not a read.
_SITE = re.compile(
    r"\b(?:FROM|JOIN|UPDATE)\s+profiles\b|\bFROM\s+\w+(?:\s+(?:AS\s+)?\w+)?\s*,\s*profiles\b",
    re.IGNORECASE,
)

#: file -> (sites, why it is not an existence read that must ask is_live)
EXEMPT: dict[str, tuple[int, str]] = {
    "backend/database.py": (1, "a docstring example of workspace_scope, not a query"),
    "backend/profile_rows.py": (
        3,
        "promote's own writer: the row it inserts, the default it claims (read and UPDATE), in promote's "
        "transaction",
    ),
    "backend/routers/profiles_write.py": (
        3,
        "POST /v1/profiles reads back the is_default of the row it just wrote (the folder is checked "
        "first); activate's two UPDATEs move the default flag only after is_live has passed",
    ),
    "backend/services/account_export.py": (
        1,
        "the GDPR export lists every row, a company being deleted included: it is the person's data. "
        "PRD-106 PC-R6 moved the export's queries here out of backend/routers/account.py",
    ),
    "backend/services/profile_reconcile.py": (
        1,
        "the startup reconcile compares rows with folders, so it must see the rows that are not live",
    ),
    "backend/routers/profile_delete.py": (
        1,
        "reads is_default of the company being deleted, to decide whether next_default is required; "
        "row_state (profile_live) has already classified the company as live, deleting or "
        "files_missing, the three states a delete accepts",
    ),
    "backend/services/company_delete_rows.py": (
        9,
        "the delete's own marker and row writers (deleting_at set, verified before ledger purge, "
        "cleared, and the row removed) and settle_default, which moves the default off a company "
        "being deleted: such a company is by definition not live, and the route classified it with "
        "row_state before any of these ran; settle_default's liveness test for the company that "
        "takes over is deleting_at IS NULL plus profile_live.files_present, the same two parts "
        "is_live reads",
    ),
    "backend/services/company_delete.py": (
        2,
        "the resume scan of marked rows at startup, and the re-read of one row's marker inside its "
        "lock: both look for companies that are deleting, which are by definition not live",
    ),
    "backend/services/reply_ceiling.py": (
        1,
        "PRD-080 BL-R18: reads a company's id by name, to bind a held reply to ONE company and to refuse it "
        "at release when that id is gone or replaced; whether the company is live is still decided by "
        "admit_run, which the release goes through and which asks profile_live",
    ),
    "mcp_server/auth.py": (
        1,
        "workspace_has_any_profile: tells 'finish setup' apart from 'not your company' after is_live "
        "has already refused",
    ),
}


def sites(text: str) -> int:
    return len(_SITE.findall(text))


def scan(root: Path = ROOT) -> dict[str, int]:
    found: dict[str, int] = {}
    for top in SCANNED:
        for path in sorted((root / top).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel == THE_PREDICATE:
                continue
            n = sites(path.read_text(encoding="utf-8"))
            if n:
                found[rel] = n
    return found


def unlisted(found: dict[str, int]) -> list[str]:
    bad = []
    for rel, n in found.items():
        allowed = EXEMPT.get(rel, (0, ""))[0]
        if n > allowed:
            bad.append(f"{rel}: {n} `profiles` SQL site(s), {allowed} listed")
    return bad


@pytest.mark.private_tree
def test_every_profiles_read_goes_through_is_live():
    bad = unlisted(scan())
    assert not bad, (
        "read company existence through backend/profile_live.py (is_live, live_profiles, row_state), "
        "or list the site in EXEMPT with why it is not an existence read:\n" + "\n".join(bad)
    )


@pytest.mark.private_tree
def test_the_exemptions_are_not_stale():
    found = scan()
    stale = [rel for rel, (n, _) in EXEMPT.items() if found.get(rel, 0) < n]
    assert not stale, f"these files hold fewer sites than listed; lower or drop the entry: {stale}"


@pytest.mark.private_tree
def test_the_predicate_itself_reads_profiles():
    assert sites((ROOT / THE_PREDICATE).read_text(encoding="utf-8")) >= 1


def test_planted_control_a_new_existence_read_is_reported(tmp_path):
    planted = tmp_path / "backend" / "routers" / "planted.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(
        'SQL = "SELECT 1 FROM profiles WHERE workspace_id = $1::uuid AND profile_name = $2"\n'
    )
    (tmp_path / "mcp_server").mkdir()
    assert unlisted(scan(tmp_path)) == [
        "backend/routers/planted.py: 1 `profiles` SQL site(s), 0 listed"
    ]


def test_planted_control_one_more_site_in_a_listed_file_is_reported(tmp_path):
    # The listed file is the GDPR export's query module: PRD-106 PC-R6 moved those queries out of
    # backend/routers/account.py, and the exemption moved with them.
    planted = tmp_path / "backend" / "services" / "account_export.py"
    planted.parent.mkdir(parents=True)
    planted.write_text('A = "SELECT a FROM profiles"\nB = "select b from  profiles"\n')
    (tmp_path / "mcp_server").mkdir()
    assert unlisted(scan(tmp_path)) == [
        "backend/services/account_export.py: 2 `profiles` SQL site(s), 1 listed"
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT w.id FROM workspaces w JOIN profiles p ON p.workspace_id = w.id",
        "SELECT 1 FROM workspaces w LEFT JOIN profiles AS p ON p.workspace_id = w.id",
        "UPDATE profiles SET is_default = false WHERE workspace_id = $1::uuid",
        "UPDATE profiles p SET deleting_at = now() WHERE p.profile_name = $2",
        "SELECT 1 FROM workspaces w, profiles p WHERE p.workspace_id = w.id",
        "select 1 from\n    profiles p where p.profile_name = $1",
    ],
)
def test_planted_control_every_sql_form_that_names_the_table_is_seen(tmp_path, sql):
    planted = tmp_path / "backend" / "routers" / "planted.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(f'SQL = """{sql}"""\n')
    (tmp_path / "mcp_server").mkdir()
    assert unlisted(scan(tmp_path)) == [
        "backend/routers/planted.py: 1 `profiles` SQL site(s), 0 listed"
    ]


@pytest.mark.parametrize(
    "text",
    [
        "INSERT INTO profiles(workspace_id, profile_name) VALUES($1::uuid, $2)",
        "# the export lists subscription, profiles, runs, and API keys",
        "profile_name FROM agents",
    ],
)
def test_planted_control_a_writer_and_prose_are_not_sites(tmp_path, text):
    planted = tmp_path / "backend" / "routers" / "planted.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(f'X = """{text}"""\n')
    (tmp_path / "mcp_server").mkdir()
    assert unlisted(scan(tmp_path)) == []


#: Red team F12: these five readers asked ``profiles`` for existence themselves and now ask
#: ``backend/profile_live.py``. Each is held to the number of sites it may still hold (0), whatever the exemption list says.
ROUTED_THROUGH_IS_LIVE: dict[str, int] = {
    "backend/agents.py": 0,
    "backend/routers/agents.py": 0,
    "backend/routers/packs.py": 0,
    "backend/routers/webhooks.py": 0,
    "backend/services/team_bundles.py": 0,
}


@pytest.mark.private_tree
def test_the_five_f12_readers_no_longer_read_profiles_themselves():
    found = scan()
    over = {
        rel: (found.get(rel, 0), allowed)
        for rel, allowed in ROUTED_THROUGH_IS_LIVE.items()
        if found.get(rel, 0) > allowed
    }
    assert not over, f"these readers read `profiles` again; route them through profile_live: {over}"
    assert all(
        EXEMPT.get(rel, (0, ""))[0] <= allowed for rel, allowed in ROUTED_THROUGH_IS_LIVE.items()
    )


@pytest.mark.parametrize("rel", sorted(ROUTED_THROUGH_IS_LIVE))
def test_planted_control_a_profiles_read_in_each_f12_reader_is_reported(tmp_path, rel):
    planted = tmp_path / rel
    planted.parent.mkdir(parents=True)
    planted.write_text(
        'SQL = "SELECT 1 FROM profiles WHERE workspace_id = $1::uuid AND profile_name = $2"\n'
        * (ROUTED_THROUGH_IS_LIVE[rel] + 1)
    )
    (tmp_path / "mcp_server").mkdir(exist_ok=True)
    (tmp_path / "backend").mkdir(exist_ok=True)
    found = scan(tmp_path)
    assert found[rel] > ROUTED_THROUGH_IS_LIVE[rel]
    assert unlisted(found) == [
        f"{rel}: {found[rel]} `profiles` SQL site(s), {EXEMPT.get(rel, (0, ''))[0]} listed"
    ]
