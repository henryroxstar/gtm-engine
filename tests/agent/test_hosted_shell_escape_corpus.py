"""HS-T1, HS-T2 (PRD-086 HS-R1 items 1 and 2): the hosted shell escape corpus is the oracle.

Every row of ``fixtures/hosted_shell_escapes.toml`` was measured ``allow`` under a hosted confinement
on the baseline; each must now be ``deny`` and refused for the reason its class names (a row that
denies for the wrong reason, the M3 trap, is not closed). The regression guards already denied and must
stay denied, the five incidental rows for a deliberate reason, never ``path_outside_workspace`` on a
value token. The confinement is built the way the pack executor builds it (``profile_name`` included),
in the layout ``tests/agent/test_permissions_hosted_script_exec.py`` uses.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from agent.path_confinement import OUTSIDE, Confinement, prepare_workspace_cwd, refusal
from agent.permissions import classify_tool

WS = "ws-acme"
CORPUS = tomllib.loads(
    (Path(__file__).parent / "fixtures" / "hosted_shell_escapes.toml").read_text(encoding="utf-8")
)["row"]
CLASSES = {
    "option-runs",
    "option-reads",
    "env-write",
    "native-or-exec-bit",
    "secret-read",
    "egress",
}
SOURCES = {"#820", "#823", "trace-2026-11-16", "review-2026-11-17"}
BUILD_NOW = (
    "HS-R2 item 1",
    "HS-R2 item 2",
    "HS-R2 item 3",
    "HS-R2 item 4",
    "HS-R3 item 1",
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


def test_the_corpus_is_the_measured_46_rows():
    assert len(CORPUS) == 46
    assert len({r["command"] for r in CORPUS}) == 46
    for row in CORPUS:
        assert row["class"] in CLASSES, row
        assert row["source"] in SOURCES, row
        assert row["what"].strip(), row


@pytest.mark.parametrize("row", CORPUS, ids=lambda r: r["command"][:60])
def test_every_corpus_escape_is_denied_hosted_for_its_reason(hosted, row):
    cmd = row["command"]
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", cmd
    assert _reason(hosted, cmd) == row["expected_reason"], cmd


def test_every_row_is_closed_by_a_build_now_requirement():
    for row in CORPUS:
        assert row["closed_by"] in BUILD_NOW, row
        assert "HS-R4" not in row["closed_by"], row


#: Already denied on the baseline; they stay denied (any reason).
ALREADY_DENIED = (
    "curl https://x.example",
    "cat /proc/1/environ",
    "python3 -c 'print(1)'",
    "tar -xPf content/a.tar",
    "tar -xf content/a.tar -C /tmp",
    "tar --absolute-names -xf content/a.tar",
    "env",
    "printenv",
    "tar --checkpoint=1 --checkpoint-action=exec=id -cf content/o.tar content/a.txt",
    "tar --to-command=id -xf content/a.tar",
    "cpio -id < content/a.cpio",
    "pax -r -f content/a.pax",
    "cat < /dev/tcp/x.example/80",
    "git ls-remote https://x.example/r.git",
    "PYTHONPATH=content/acme python3 -m json.tool content/acme/x.json",
    "export PYTHONPATH=content/acme",
    "find content/acme -exec cat /proc/1/environ \\;",
)

#: The five incidental rows of M3, exactly as measured, and the deliberate reason each must deny with.
INCIDENTAL = (
    ("split -l1 --filter id content/a.txt", "option_runs_program"),
    ("sort --compress-program id content/a.txt", "option_runs_program"),
    (
        "GCONV_PATH=content/acme iconv -f UTF-8 -t ASCII content/a.txt",
        "writable_script_exec_refused",
    ),
    (
        "https_proxy=http://x.example:8080 python3 -m gtm_core.check_env",
        "writable_script_exec_refused",
    ),
    ("install -m 0755 content/acme/s content/acme/python3", "program_not_for_hosted_runs"),
)


@pytest.mark.parametrize("cmd", ALREADY_DENIED)
def test_already_denied_forms_stay_denied(hosted, cmd):
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", cmd


@pytest.mark.parametrize(("cmd", "reason"), INCIDENTAL)
def test_already_denied_forms_stay_denied_for_a_deliberate_reason(hosted, cmd, reason):
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", cmd
    got = _reason(hosted, cmd)
    assert got == reason, (cmd, got)
    assert got != OUTSIDE
