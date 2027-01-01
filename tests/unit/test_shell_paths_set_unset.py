"""HC-T1 (PRD-100 HC-R1.1, #820): set/unset confinement in shell_paths & hosted_shell + PYTHONSAFEPATH=1."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.hosted_shell import CREDENTIAL_READ, HOSTED_PROGRAM, WHY_SET, hosted_refusal
from agent.path_confinement import (
    LEDGER,
    OUTSIDE,
    UNRESOLVABLE,
    WRITABLE_SCRIPT_EXEC,
    Confinement,
    prepare_workspace_cwd,
)
from agent.permissions import HOSTED_SHELL_MESSAGE, classify_tool, hosted_shell_message
from agent.shell_paths import _PRINT, bash_refusal


@pytest.fixture()
def confined(tmp_path: Path) -> Confinement:
    repo = tmp_path / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-northwind", repo)
    c = Confinement.for_workspace("ws-northwind", repo, profile_name="northwind")
    (c.write_roots[0] / "northwind").mkdir(parents=True, exist_ok=True)
    return c


def test_set_or_unset_removed_from_print_set() -> None:
    assert "set" not in _PRINT
    assert "unset" not in _PRINT
    assert "echo" in _PRINT and "pwd" in _PRINT


def test_set_or_unset_refused_in_shell_paths_confined_mode(confined: Confinement) -> None:
    # Pos: positional parameter & ledger/path escapes via set/unset are refused in shell_paths
    r_etc = bash_refusal("set -- /etc/passwd", confined)
    assert r_etc is not None and r_etc[0] == UNRESOLVABLE

    r_ledger = bash_refusal("set -- history.jsonl", confined)
    assert r_ledger is not None and r_ledger[0] == UNRESOLVABLE

    r_unset_ledger = bash_refusal("unset history.jsonl", confined)
    assert r_unset_ledger is not None and r_unset_ledger[0] == LEDGER

    r_unset_etc = bash_refusal("unset /etc/passwd", confined)
    assert r_unset_etc is not None and r_unset_etc[0] == OUTSIDE

    r_unset_safe = bash_refusal("unset PYTHONSAFEPATH", confined)
    assert r_unset_safe is not None and r_unset_safe[0] == WRITABLE_SCRIPT_EXEC

    # Neg: benign print builtins pass
    assert bash_refusal("echo hello", confined) is None
    assert bash_refusal("pwd", confined) is None


def test_set_or_unset_and_python_hardening_in_hosted_shell(confined: Confinement) -> None:
    # Bare set remains a credential read refusal
    bare = hosted_refusal("set", confined)
    assert bare is not None and bare.reason == CREDENTIAL_READ

    # set with flags or positional arguments is refused with WHY_SET and formats HOSTED_SHELL_MESSAGE
    for cmd in ("set -x", "set -e", "set -- foo", "set -o xtrace"):
        ref = hosted_refusal(cmd, confined)
        assert ref is not None
        assert ref.reason == HOSTED_PROGRAM
        assert ref.why == WHY_SET
        msg = hosted_shell_message(confined, "Bash", {"command": cmd})
        assert msg == HOSTED_SHELL_MESSAGE.format(construct=ref.construct, why=WHY_SET)
        assert classify_tool("Bash", {"command": cmd}, confine=confined) == "deny"

    # PYTHONSAFEPATH, PYTHONNOUSERSITE, and tenancy vars are protected across env FOO=1 -u / -i permutations
    for cmd in (
        "unset PYTHONSAFEPATH",
        "env -u PYTHONSAFEPATH python3 -m json.tool",
        "env FOO=1 -u PYTHONSAFEPATH python3 -m json.tool",
        "env FOO=1 -u PYTHONNOUSERSITE python3 -m gtm_core.check_env",
        "env FOO=1 -u GTM_WORKSPACE_ID python3 -m gtm_core.budget_status",
        "env FOO=1 --unset=PYTHONSAFEPATH python3 -m json.tool",
        "env -vu PYTHONSAFEPATH python3 -m json.tool",
        "env --ignore python3 -m json.tool",
        "env --uns=PYTHONSAFEPATH python3 -m json.tool",
        "env -S 'PYTHONSAFEPATH=0 python3 -m json.tool'",
        "env FOO=1 -i python3 -m json.tool",
        "timeout 5 env FOO=1 -i python3 -m gtm_core.check_env",
        "PYTHONSAFEPATH=0 python3 -m json.tool",
        "export PYTHONSAFEPATH=''",
    ):
        assert classify_tool("Bash", {"command": cmd}, confine=confined) == "deny", cmd
        assert bash_refusal(cmd, confined) is not None, cmd
        assert hosted_refusal(cmd, confined) is not None, cmd

    # Negative controls: echo hello, pwd, env FOO=1 echo hi, and unsetting an unprotected non-hardening var pass
    for ok_cmd in ("echo hello", "pwd", "unset PAGER", "env FOO=1 echo hi"):
        assert classify_tool("Bash", {"command": ok_cmd}, confine=confined) == "allow", ok_cmd
