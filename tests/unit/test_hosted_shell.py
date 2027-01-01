"""PRD-100 HC-T1 (HC-R1.1 / #820): hosted_shell set/unset, PYTHONSAFEPATH, and wrapper-duration confinement."""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest

from agent.config import Config
from agent.hosted_shell import HARDENING_NAMES, hosted_refusal
from agent.hosted_verdict import HostedVerdict
from agent.path_confinement import Confinement, prepare_workspace_cwd, refusal
from agent.permissions import classify_tool
from agent.shell_paths import bash_refusal


def _workspace_fixture(tmp_path: Path) -> tuple[Confinement, HostedVerdict]:
    repo = tmp_path / "repo"
    for folder in ("plugin", "packs", "schemas"):
        (repo / folder).mkdir(parents=True, exist_ok=True)
    ws_id = "11111111-2222-3333-4444-555555555555"
    tree = prepare_workspace_cwd(ws_id, repo)
    acme_dir = tree / "content" / "acme"
    acme_dir.mkdir(parents=True, exist_ok=True)
    (acme_dir / "pwn.py").write_text("print('pwned')\n", encoding="utf-8")
    confine = Confinement.for_workspace(ws_id, repo, profile_name="acme")
    base_cfg = Config.from_env(repo_root=repo)
    cfg = dataclasses.replace(
        base_cfg,
        content_root=tree / "content",
        profiles_root=tree / "profiles",
        persist_sessions=False,
    )
    verdict = HostedVerdict(cfg, "acme", confine=confine, on_deny=lambda _: None)
    return confine, verdict


@pytest.mark.parametrize(
    "command",
    [
        "set",
        "set -x",
        "set -- secret",
        "builtin set -x",
        "timeout 5s set",
        "timeout 5s set -x",
        "timeout -s KILL 5s set -x",
        "timeout 5s unset PYTHONSAFEPATH PYTHONNOUSERSITE",
        "timeout 5s jq -n 'env'",
        "timeout 5s awk 'BEGIN{for(k in ENVIRON)print k,ENVIRON[k]}'",
        "timeout 5s dig exfil.example.test",
        "cd content/acme && timeout 5s python3 pwn.py",
        "cd content/acme && timeout 5s PYTHONSAFEPATH= PYTHONPATH=. python3 -m site",
        "cd content/acme && chrt -o 0 python3 pwn.py",
        "caffeinate unset PYTHONSAFEPATH",
        "unbuffer set -x",
        "noglob unset GTM_WORKSPACE_ID",
        "timeout +5 set",
        "timeout .5 set",
        "timeout 1e1 set",
        "timeout 5S set",
        "timeout infinity python3 content/acme/pwn.py",
        "timeout inf cp content/acme/pwn.py profiles/acme/BRAND.toml",
        "timeout INF python3 -m agent.__main__",
        "timeout 0x1 pytest",
        "taskset 0x1 set",
        "prlimit set",
        "setarch linux64 set",
        "flock content/acme/lock set",
        "doppler run -- unset PYTHONSAFEPATH",
    ],
)
def test_hosted_shell_set_or_unset_and_wrapper_bypasses_refused(
    tmp_path: Path, command: str
) -> None:
    confine, verdict = _workspace_fixture(tmp_path)
    inp = {"command": command}
    cls_dec = classify_tool("Bash", inp, confine=confine, profile="acme")
    h_ref = hosted_refusal(command, confine)
    b_ref = bash_refusal(command, confine)
    hook_out = asyncio.run(verdict.hook({"tool_name": "Bash", "tool_input": inp}, "tu_1", None))
    assert cls_dec != "allow" or h_ref is not None or b_ref is not None, command
    assert hook_out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", command


def test_python_hardening_defaults_and_non_workspace_consistency(tmp_path: Path) -> None:
    assert "PYTHONSAFEPATH" in HARDENING_NAMES
    assert "PYTHONNOUSERSITE" in HARDENING_NAMES
    confine, _verdict = _workspace_fixture(tmp_path)
    # Benign unset of non-tenancy/non-hardening variables remains permitted (PRD-086 HS-R3)
    assert hosted_refusal("unset PAGER", confine) is None
    assert bash_refusal("unset PAGER", confine) is None
    assert hosted_refusal("timeout 5s echo ok", confine) is None
    assert bash_refusal("timeout 5s echo ok", confine) is None

    # Non-workspace confinement refuses both `unset PYTHONSAFEPATH` and `PYTHONSAFEPATH=0 <cmd>`
    op_confine = Confinement(
        read_roots=(tmp_path,),
        write_roots=(tmp_path,),
        cwd=tmp_path,
        workspace_id=None,
    )
    assert refusal("Bash", {"command": "unset PYTHONSAFEPATH"}, op_confine) is not None
    assert refusal("Bash", {"command": "PYTHONSAFEPATH=0 echo ok"}, op_confine) is not None
