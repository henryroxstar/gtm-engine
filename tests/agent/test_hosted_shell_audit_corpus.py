"""HS-T1b (PRD-086 HS-R1 item 1, after the 2026-11-17 audit): the audit's escapes are corpus rows.

Every row of ``fixtures/hosted_shell_escapes_audit.toml`` was measured ``allow`` under a hosted confinement
at 28eb7eb9 by the audit's red team or its shard B probe. Each must now be ``deny`` for the reason its
class names, and a row marked ``operator = "deny"`` must be refused on the operator path too (the tar
abbreviations sit in the table every path reads). The controls beside it are the forms the new rules
must leave alone: a quoted here-document, literal arithmetic, an awk or sed program written in the
command, creating or listing an archive. The confinement is built the way the escape corpus builds it.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from agent.path_confinement import Confinement, prepare_workspace_cwd, refusal
from agent.permissions import classify_tool

WS = "ws-acme"
ROWS = tomllib.loads(
    (Path(__file__).parent / "fixtures" / "hosted_shell_escapes_audit.toml").read_text(
        encoding="utf-8"
    )
)["row"]
CLASSES = {
    "option-runs",
    "env-write",
    "secret-read",
    "archive-or-link",
    "program-text",
    "tenancy",
}
BUILD_NOW = (
    "HS-R2 item 1",
    "HS-R2 item 3",
    "HS-R2 item 5",
    "HS-R2 item 6",
    "HS-R3 item 2",
)


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.delenv("GTM_WORKSPACES_ROOT", raising=False)
    repo = tmp_path / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd(WS, repo)
    c = Confinement.for_workspace(WS, repo, profile_name="acme")
    (c.write_roots[0] / "acme").mkdir(parents=True, exist_ok=True)
    return c


def _reason(c, cmd: str) -> str | None:
    found = refusal("Bash", {"command": cmd}, c)
    return found[0] if found else None


def test_the_audit_rows_are_well_formed():
    assert len({r["id"] for r in ROWS}) == len(ROWS)
    assert len({r["command"] for r in ROWS}) == len(ROWS)
    for row in ROWS:
        assert row["class"] in CLASSES, row
        assert row["source"] == "audit-2026-11-17", row
        assert row["closed_by"] in BUILD_NOW, row
        assert row["what"].strip(), row
        assert row.get("operator", "deny") == "deny", row


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_every_audit_escape_is_denied_hosted_for_its_reason(hosted, row):
    cmd = row["command"]
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", cmd
    assert _reason(hosted, cmd) == row["expected_reason"], cmd


@pytest.mark.parametrize(
    "row", [r for r in ROWS if r.get("operator") == "deny"], ids=lambda r: r["id"]
)
def test_rows_in_the_every_path_table_are_denied_on_the_operator_path(row):
    assert classify_tool("Bash", {"command": row["command"]}) == "deny", row["command"]


#: What the new rules must leave alone (hosted ``allow``).
CONTROLS = (
    "cat <<'EOF'\n$ANTHROPIC_API_KEY\nEOF",
    "cat <<'EOF' > content/acme/notes.md\nset the $GITHUB_TOKEN in CI\nEOF",
    "cat <<EOF > content/acme/notes.md\nplain text, cost is 5 dollars\nEOF",
    "cat <<EOF > content/acme/notes.md\nnamed $FIRST_NAME\nEOF",
    "awk '{print $1}' content/acme/a.txt",
    "awk -F, '{s += $2} END {print s}' content/acme/a.txt",
    "sed 's/a/b/' content/acme/a.txt",
    "sed -n '1,3p' content/acme/a.txt",
    "jq '.x' content/acme/a.json",
    "echo $((3*4))",
    "a=(1 2); echo ${a[0]} ${a[@]} ${#a[@]}",
    "x=abc; echo ${x:-default} ${x: -1} ${x:1:2}",
    "for i in 1 2; do echo $i; done",
    "tar -cf content/acme/o.tar content/acme/a.txt",
    "tar -czf content/acme/o.tgz content/acme/a.txt",
    "tar -tf content/acme/a.tar",
    "cp content/acme/a.txt content/acme/b.txt",
    "cp -r content/acme/x content/acme/y",
    "export FOO=1",
    "declare -a items",
    "python -m gtm_core.hooks fatigued --profile acme --content-root content/acme",
)


@pytest.mark.parametrize("cmd", CONTROLS)
def test_the_controls_stay_allowed(hosted, cmd):
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "allow", (
        cmd,
        _reason(hosted, cmd),
    )


#: Refused before the audit's fixes, and still refused (any reason): git cannot make a link or a tree.
STILL_DENIED = (
    "git clone content/acme/r content/acme/s",
    "git -C content/acme/r checkout main",
    "git -C content/acme/r restore x",
    "git apply content/acme/p.diff",
    "git am content/acme/p.mbox",
    "git worktree add content/acme/w",
    "cpio -id < content/acme/a.cpio",
    "pax -r -f content/acme/a.pax",
    "python3 -m zipfile -e content/acme/a.zip content/acme/",
)


@pytest.mark.parametrize("cmd", STILL_DENIED)
def test_link_making_forms_refused_before_stay_refused(hosted, cmd):
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", cmd


def test_a_link_planted_earlier_is_followed_for_every_path(hosted, tmp_path):
    """A link made before this command (by any route) is resolved, so nothing reaches through it."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("fictional\n")
    acme = hosted.write_roots[0] / "acme"
    (acme / "a.txt").write_text("one\n")
    (acme / "l").symlink_to(outside)
    (acme / "f").symlink_to(outside / "secret.txt")
    for cmd in (
        "cat content/acme/f",
        "cat content/acme/l/secret.txt",
        "cd content/acme && cat f",
        "cd content/acme && wc -l f",
        "cd content/acme && base32 f",  # a program nobody modelled, handed a bare name
        "cd content/acme && xmllint l",
        "printf x > content/acme/f",
        "cp content/acme/a.txt content/acme/l/",
        "grep -r x content/acme/l",
    ):
        assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", cmd
        assert _reason(hosted, cmd) == "path_outside_workspace", cmd
    for tool, inp in (
        ("Read", {"file_path": "content/acme/f"}),
        ("Write", {"file_path": "content/acme/l/new.txt", "content": "x"}),
        ("Edit", {"file_path": "content/acme/f", "old_string": "a", "new_string": "b"}),
    ):
        assert classify_tool(tool, inp, confine=hosted) == "deny", (tool, inp)
