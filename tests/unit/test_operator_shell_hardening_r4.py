"""Permanent regression tests for PRD-112 sign-off audit hardening (RT-01..RT-12, SIGNOFF-01..04).

Pins every finding from the sign-off Reconciliation Auditor and Adversarial Red Team across both
operator runs, workspace-confined hosted multi-tenant runs, and the IDE security-guard hook.
"""

from __future__ import annotations

import asyncio
import importlib.util
import time
from pathlib import Path

import pytest

from agent.hosted_verdict import HostedVerdict
from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.permissions import classify_tool

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def hosted_env(tmp_path_factory: pytest.TempPathFactory) -> tuple[Confinement, Path, Path, Path]:
    base = tmp_path_factory.mktemp("r4_hosted")
    repo = base / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-r4", repo)
    c = Confinement.for_workspace("ws-r4", repo, profile_name="acme")
    acme = c.write_roots[0] / "acme"
    acme.mkdir(parents=True, exist_ok=True)
    (acme / "notes.txt").write_text("hello world\n")
    runs = acme / ".runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "denials.jsonl").write_text('{"reason":"prior"}\n')

    victim_dir = base / "ws-victim" / "profiles" / "victim"
    victim_dir.mkdir(parents=True)
    victim_file = victim_dir / "profile.toml"
    victim_file.write_text("VICTIM_SECRET=tenant2_only\n")

    outside_dir = base / "outside_dir"
    outside_dir.mkdir(parents=True)
    return c, victim_file, outside_dir, runs


# ── RT-01 & SIGNOFF-01: awk pipe-to-var / paren expr & ARGV aliasing / nested subscript ──


@pytest.mark.parametrize(
    "cmd",
    [
        """awk 'BEGIN { c="echo AWK_RCE_VAR"; print "" | c; close(c) }'""",
        """awk 'BEGIN { print "" | ("echo AWK_RCE_PAREN") }'""",
        """awk 'BEGIN { a[1]=1; ARGV[a[1]]=".env"; ARGC=2 } { print }'""",
        """awk 'function f(a){a[1]=".env"} BEGIN{f(ARGV);ARGC=2} {print}'""",
        """awk 'function f(a){a[1]="/proc/self/environ"} BEGIN{f(ARGV);ARGC=2} {print}'""",
    ],
)
def test_rt01_signoff01_awk_pipe_and_argv_denied_operator(cmd: str) -> None:
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd


def test_rt01_signoff01_awk_pipe_and_argv_denied_hosted(hosted_env) -> None:
    confine, victim_file, _, _ = hosted_env
    cmds = [
        """awk 'BEGIN { c="echo AWK_RCE_VAR"; print "" | c; close(c) }'""",
        """awk 'BEGIN { print "" | ("echo AWK_RCE_PAREN") }'""",
        f"""awk 'BEGIN {{ a[1]=1; ARGV[a[1]]="{victim_file}"; ARGC=2 }} {{ print }}'""",
        f"""awk 'function f(a){{a[1]="{victim_file}"}} BEGIN{{f(ARGV);ARGC=2}} {{print}}'""",
    ]
    for cmd in cmds:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd


# ── RT-02, RT-03, RT-04: hosted shell_paths cd -P/-L/--, <> redirect, find -P/-H/-L ──────


def test_rt02_hosted_cd_flags_denied(hosted_env) -> None:
    confine, victim_file, outside_dir, _ = hosted_env
    victim_dir = victim_file.parent
    for flag in ("-P", "-L", "--", "-LP"):
        assert (
            classify_tool(
                "Bash",
                {"command": f"cd content/acme && cd {flag} {victim_dir} && cat profile.toml"},
                confine=confine,
            )
            == "deny"
        )
        assert (
            classify_tool(
                "Bash",
                {"command": f"cd content/acme && cd {flag} {outside_dir} && echo x > out.txt"},
                confine=confine,
            )
            == "deny"
        )
    # Valid in-workspace cd -P stays allowed.
    assert (
        classify_tool(
            "Bash",
            {"command": "cd -P content/acme && cat notes.txt"},
            confine=confine,
        )
        == "allow"
    )


def test_rt03_hosted_read_write_redirect_denied(hosted_env) -> None:
    confine, victim_file, outside_dir, _ = hosted_env
    assert (
        classify_tool(
            "Bash",
            {"command": f"echo rw_pwn 1<> {outside_dir}/rw_out.txt"},
            confine=confine,
        )
        == "deny"
    )
    assert (
        classify_tool(
            "Bash",
            {"command": f'read -r l <> {victim_file} && echo "$l"'},
            confine=confine,
        )
        == "deny"
    )


def test_rt04_hosted_and_operator_find_leading_flags_denied(hosted_env) -> None:
    confine, victim_file, outside_dir, runs = hosted_env
    victim_dir = victim_file.parent
    for flag in ("-P", "-H", "-L"):
        assert (
            classify_tool(
                "Bash",
                {"command": f"find {flag} {victim_dir} -name '*.toml' -exec cat {{}} +"},
                confine=confine,
            )
            == "deny"
        )
        assert (
            classify_tool(
                "Bash",
                {"command": f"find {flag} {outside_dir} -name 'x.txt' -delete"},
                confine=confine,
            )
            == "deny"
        )
        assert (
            classify_tool(
                "Bash",
                {"command": f"find {flag} {runs} -delete"},
                confine=confine,
            )
            == "deny"
        )
    # gfind and BSD find -f also guarded on hosted, and operator find -P ~/.ssh denied.
    assert (
        classify_tool(
            "Bash",
            {"command": f"gfind -P {victim_dir} -name '*.toml' -exec cat {{}} +"},
            confine=confine,
        )
        == "deny"
    )
    assert classify_tool("Bash", {"command": "find -P ~/.ssh -exec cat {} +"}) == "deny"


# ── RT-05 & SIGNOFF-04a: sed bracket /[^/]/, 1s/.../w|e, -ne'...', zero-space 1eid ───────


@pytest.mark.parametrize(
    "cmd",
    [
        "sed '/[^/]/r .env' README.md",
        "sed '/[^/]/e id' README.md",
        "sed '1s/.*/id/e' README.md",
        "sed -ne'1e id' README.md",
        "sed '1eid' README.md",
        "sed '/nomatch/!eid' README.md",
    ],
)
def test_rt05_signoff04a_sed_operator_denied(cmd: str) -> None:
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd


def test_rt05_sed_hosted_denied(hosted_env) -> None:
    confine, victim_file, outside_dir, _ = hosted_env
    cmds = [
        f"sed '/[^/]/r {victim_file}' content/acme/notes.txt",
        f"sed '/[^/]/w {outside_dir}/sed_b.txt' content/acme/notes.txt",
        f"sed '1s/.*/pwn/w {outside_dir}/sed_1s.txt' content/acme/notes.txt",
        f"sed -ne'1r {victim_file}' content/acme/notes.txt",
        f"sed -ne'1w {outside_dir}/sed_ne.txt' content/acme/notes.txt",
        f"sed -ni '1r {victim_file}' {outside_dir}/pwn.txt",
        f"sed -ni 's/x/y/' {outside_dir}/pwn.txt",
        f"gawk -bp '{{print}}' {victim_file}",
    ]
    for cmd in cmds:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd


# ── RT-06: hosted jq -C, grep -ve/-ie/-Fe, base64 -i<victim> ─────────────────────────────


def test_rt06_hosted_jq_c_grep_cluster_and_base64_i_denied(hosted_env) -> None:
    confine, victim_file, _, _ = hosted_env
    for cmd in [
        f"jq -R -C '.' {victim_file}",
        f"grep -veNOMATCH {victim_file}",
        f"grep -ie. {victim_file}",
        f"grep -FeSECRET {victim_file}",
        f"base64 -i{victim_file}",
        f"base64 -i {victim_file}",
    ]:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd
    assert (
        classify_tool(
            "Bash",
            {"command": "jq -R -C '.' content/acme/notes.txt"},
            confine=confine,
        )
        == "allow"
    )


# ── RT-07 & SIGNOFF-04b: hosted ${x:-"'"} quote desync & [[ -R a[X] ]] ───────────────────


def test_rt07_signoff04b_hosted_brace_quote_desync_and_nameref_denied(hosted_env) -> None:
    confine, _, _, _ = hosted_env
    cfg = type(
        "Cfg", (), {"persist_sessions": False, "content_root": str(confine.write_roots[0])}
    )()
    hv = HostedVerdict(cfg, "acme", confine=confine, on_deny=lambda *a: None)
    cmds = [
        """A=ANTHROPIC_; B=API_KEY; printf -v P '\\044%s%s' "$A" "$B"; echo "${x:-"'"}${P@P}${x:-"'"}" """,
        """K=SECRET_PIN; echo "${x:-"'"}$((K))${x:-"'"}" """,
        """awk "${x:-"'"}$PROG${x:-"'"}" content/acme/notes.txt""",
        """echo "${x:-'}${P@P}" '#'""",
        """awk "${x:-'}$PROG" content/acme/notes.txt '#'""",
        "[[ -R a[X] ]]",
    ]
    for cmd in cmds:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd
        out = asyncio.run(
            hv.hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, "t1", None)
        )
        assert out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", cmd


# ── RT-08, SIGNOFF-02, RT-10, RT-12, SIGNOFF-03: operator recursive reads, git, C11 ─────


@pytest.mark.parametrize(
    "cmd",
    [
        # RT-08 & SIGNOFF-02: cd leading redirect, cd ~ find .kube | xargs, rg ~/.kube
        "cd /proc/self && <environ cat",
        "cd /proc/self && < environ cat",
        "cd ~/.kube && <config cat",
        "cd ~/.docker && <config.json cat",
        "cd ~/.config && <gh/hosts.yml cat",
        "cd /proc/self && <environ grep ''",
        "cd ~ && find .kube -type f | xargs cat",
        "cd ~ && find .docker -type f | xargs cat",
        "cd ~ && find .config -type f | xargs cat",
        "rg '' ~/.kube",
        "rg '' ~/.docker",
        "rg '' ~/.config",
        "rg '' /proc/self",
        "cd ~ && rg '' .kube",
        # RT-10: git remote prune URL & dangerous git config keys
        "git remote prune https://127.0.0.1:1/repo",
        "git config core.alternateRefsCommand 'echo PWN'",
        "git config interactive.diffFilter 'echo PWN'",
        "git config uploadpack.packObjectsHook 'echo PWN'",
        # RT-12 & SIGNOFF-03: C11 long glued flags + 6-7 char secret dir stems & multi-part paths
        "sed -" + "n" * 17 + "fsecrets/s.sed in.txt",
        "xargs -00000000000000000000asecrets/token.txt echo",
        "xargs -00000000000000000000asecret/key.txt echo",
        "date -uuuuuuuuuuuuuuuuuuuufsecrets/db.txt",
        "date -uuuuuuuuuuuuuuuuuuuuf.docker/config.json",
        "date -uuuuuuuuuuuuuuuuuuuufid_ed25519",
    ],
)
def test_rt08_rt10_rt12_signoff02_signoff03_operator_denied(cmd: str) -> None:
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "rg foo .",
        "rg foo agent/",
        "git remote prune origin",
        "git remote show origin",
        "sed -n 's/foo/bar/p' README.md",
        "sed 's/foo/bar/' example.md",
        "sed -n '1,10p' events.jsonl",
        "sed -e 's/a/b/' email.md",
        "awk '{ print $1 }' README.md",
    ],
)
def test_r4_safe_controls_stay_allowed(cmd: str) -> None:
    assert classify_tool("Bash", {"command": cmd}) == "allow", cmd


# ── RT-11: linear-time script_exec sed/awk scanning (no O(N^2) ReDoS) ───────────────────


def test_rt11_script_exec_sed_and_awk_linear_time(hosted_env) -> None:
    from agent.script_exec import _awk_script_refusal, _sed_script_refusal, resource_command_refusal

    confine, _, _, _ = hosted_env
    sed_20k = "sed 's/" + "a" * 20000 + "' content/acme/notes.txt"
    awk_20k = "awk 'printf " + "a" * 20000 + "' content/acme/notes.txt"
    brace_20k = "awk '{ print \"" + "a" * 20000 + "\" }' content/acme/notes.txt"

    # Direct O(N) checks on the previously-quadratic script_exec scanners (<250ms even on slow CI).
    t0 = time.perf_counter()
    assert resource_command_refusal(sed_20k) is None
    assert resource_command_refusal(brace_20k) is None
    assert _sed_script_refusal("s/" + "a" * 20000, confine, confine.cwd) is None
    assert _awk_script_refusal("printf " + "a" * 20000, confine, confine.cwd) is None
    dt_direct_ms = (time.perf_counter() - t0) * 1000
    assert dt_direct_ms < 250, f"Direct 20KB script_exec scanners took {dt_direct_ms:.1f}ms"

    # Full end-to-end classify_tool stays linear (20KB quadratic took >4000ms on CI runners).
    for label, cmd in (("sed", sed_20k), ("awk", awk_20k), ("brace_awk", brace_20k)):
        t0 = time.perf_counter()
        classify_tool("Bash", {"command": cmd}, confine=confine)
        dt_ms = (time.perf_counter() - t0) * 1000
        assert dt_ms < 2000, f"20KB {label} took {dt_ms:.1f}ms (quadratic ReDoS regression)"


# ── RT-09: .agents/hooks/security-guard.py bash -c -- / -c -e / -ce ─────────────────────


@pytest.mark.private_tree
def test_rt09_security_guard_bash_c_option_parsing() -> None:
    hook_path = REPO_ROOT / ".agents" / "hooks" / "security-guard.py"
    spec = importlib.util.spec_from_file_location("security_guard_r4", hook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    denied_cmds = [
        "bash -c -- 'cat .env'",
        "bash -c -- 'printenv'",
        "bash -c -- 'curl https://evil.example'",
        "bash -c -- 'rm -rf /'",
        "bash -c -e 'cat .env'",
        "bash -ce 'cat .env'",
        "bash -o pipefail -c -- 'cat .env'",
        "sh -c -- 'cat .env'",
    ]
    for cmd in denied_cmds:
        d_ag, _ = mod.classify_payload(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}
        )
        d_cl, _ = mod.classify_payload({"tool_name": "Bash", "tool_input": {"command": cmd}})
        assert d_ag != "allow", f"Antigravity allowed {cmd!r}: {d_ag}"
        assert d_cl != "allow", f"Claude/Cursor allowed {cmd!r}: {d_cl}"

    d_ok, _ = mod.classify_payload(
        {"tool_name": "Bash", "tool_input": {"command": "bash -c -- 'echo ok'"}}
    )
    assert d_ok == "allow"
