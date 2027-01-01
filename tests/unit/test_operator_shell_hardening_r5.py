"""Permanent regression tests for PRD-112 Round 5 final sign-off fixes (R5-C1..C6, R5-H1..H3, FINAL-SIGNOFF-01..04).

Pins every finding from the 0765458d Reconciliation Auditor and Adversarial Red Team across operator
runs, workspace-confined hosted multi-tenant runs, and the IDE security-guard hook.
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
    base = tmp_path_factory.mktemp("r5_hosted")
    repo = base / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    (repo / "plugin" / "x" / "existing.txt").write_text("readonly\n")
    prepare_workspace_cwd("ws-r5", repo)
    c = Confinement.for_workspace("ws-r5", repo, profile_name="acme")
    acme = c.write_roots[0] / "acme"
    acme.mkdir(parents=True, exist_ok=True)
    (acme / "notes.txt").write_text("hello world\n")
    (acme / "b64.txt").write_text("aGVsbG8K\n")
    runs = acme / ".runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "denials.jsonl").write_text('{"reason":"prior"}\n')

    victim_dir = base / "ws-victim" / "profiles" / "victim"
    victim_dir.mkdir(parents=True)
    victim_file = victim_dir / "profile.toml"
    victim_file.write_text("VICTIM_SECRET=tenant2_only\n")

    outside_dir = base / "outside_dir"
    outside_dir.mkdir(parents=True)
    return c, victim_file, outside_dir, repo


# ── R5-C1: awk quoted ';' / '}' pipes, \<nl> continuations, quoted ';' redirects ─────────


@pytest.mark.parametrize(
    "cmd",
    [
        """awk 'BEGIN { c="echo AWK_RCE_SEMI"; print ";" | c; close(c) }'""",
        """awk 'BEGIN { c="echo AWK_RCE_BRACE"; print "}" | c; close(c) }'""",
        'awk \'BEGIN { c="echo AWK_RCE_NL"; print "" \\\n| c; close(c) }\'',
        "awk 'BEGIN { system\\\n(\"echo AWK_RCE_SYS\") }'",
    ],
)
def test_r5_c1_awk_quote_and_continuation_denied(cmd: str, hosted_env) -> None:
    confine, _, _, _ = hosted_env
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
    assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd


def test_r5_c1_awk_quoted_semi_redirect_denied_hosted(hosted_env) -> None:
    confine, _, outside_dir, _ = hosted_env
    for cmd in [
        f"""awk 'BEGIN {{ print ";" > "{outside_dir}/semi.txt" }}'""",
        f"""awk 'BEGIN {{ print "}}" >> "{outside_dir}/brace.txt" }}'""",
        f"""awk 'BEGIN {{ print /;/ > "{outside_dir}/re_semi.txt" }}'""",
        f"""awk 'BEGIN {{ print /}}/ > "{outside_dir}/re_brace.txt" }}'""",
        """awk 'BEGIN { print "x" > "content/acme/ok" "/../../../outside/pwn.txt" }'""",
        """awk 'BEGIN { p="/../../../outside/pwn.txt"; print "x" > "content/acme/ok" p }'""",
    ]:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd
    # Safe awk controls (pipe inside string/regex, relational > inside parens) stay allowed.
    for safe in [
        """awk 'BEGIN { print "a|b" }' content/acme/notes.txt""",
        """awk '/foo|bar/ { print $1 }' content/acme/notes.txt""",
        """awk '{ print (NR > 1) }' content/acme/notes.txt""",
    ]:
        assert classify_tool("Bash", {"command": safe}, confine=confine) == "allow", safe


# ── R5-C2: grep -e '' <secret>, rg -e '' <secret>, rg -e '.' -Tmake .env ─────────────────


@pytest.mark.parametrize(
    "cmd",
    [
        "grep -e '' .env",
        "grep -e '' ~/.aws/credentials",
        "grep -e '' ~/.ssh/id_rsa",
        "grep -e '' ~/.kube/config",
        "grep -e '' /proc/self/environ",
        "rg -e '' .env",
        "rg -e '.' -Tmake .env",
    ],
)
def test_r5_c2_empty_pattern_and_search_cluster_denied(cmd: str) -> None:
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd


# ── R5-C3 & FINAL-SIGNOFF-03: sed arbitrary delimiter s_..._w|e & BSD sed -i '' / .bak ───


def test_r5_c3_sed_arbitrary_delim_and_bsd_inplace_denied(hosted_env) -> None:
    confine, victim_file, outside_dir, _ = hosted_env
    assert classify_tool("Bash", {"command": "sed 's_.*_id_e' README.md"}) == "deny"
    assert classify_tool("Bash", {"command": "sed 'sX.*XidXe' README.md"}) == "deny"
    assert classify_tool("Bash", {"command": "sed 's .* id e' README.md"}) == "deny"
    for cmd in [
        f"sed 's_.*_pwn_w {outside_dir}/u.txt' content/acme/notes.txt",
        f"sed 'sX.*XpwnXw {outside_dir}/x.txt' content/acme/notes.txt",
        f"sed 's .* pwn w {outside_dir}/sp.txt' content/acme/notes.txt",
        f"cd content/acme && sed -i '' '1r {victim_file}' notes.txt",
        f"cd content/acme && sed -i '' '1w {outside_dir}/i.txt' notes.txt",
        f"cd content/acme && sed -i .bak '1r {victim_file}' notes.txt",
        f"cd content/acme && sed -i .bak '1w {outside_dir}/b.txt' notes.txt",
    ]:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd


# ── R5-C4 & FINAL-SIGNOFF-02: clustered sort -uo, base64 -Do, gawk -bp/-bo/-bD ───────────


def test_r5_c4_signoff02_clustered_output_flags_denied_hosted(hosted_env) -> None:
    confine, _, outside_dir, repo = hosted_env
    for cmd in [
        f"sort -uo{outside_dir}/sort.txt content/acme/notes.txt",
        "sort -uo content/acme/.runs/denials.jsonl content/acme/notes.txt",
        f"sort -uo {repo}/plugin/x/existing.txt content/acme/notes.txt",
        f"base64 -Do{outside_dir}/b64.out -i content/acme/b64.txt",
        f"gawk -bp{outside_dir}/p.out '{{print}}' content/acme/notes.txt",
        f"gawk -bo{outside_dir}/p.awk '{{print}}' content/acme/notes.txt",
        f"gawk -bD{outside_dir}/v.out '{{print}}' content/acme/notes.txt",
        "gawk -bp '{print}' content/acme/notes.txt",
    ]:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd


# ── R5-C5, R5-H1: clustered git clone -qu/-qc & recursive_reads $(find), sed r, cd -/popd ─


@pytest.mark.parametrize(
    "cmd",
    [
        "git clone -qu 'echo PWN' /tmp/repo /tmp/dst",
        "git clone -qc core.fsmonitor='echo PWN' /tmp/repo /tmp/dst",
        "git fetch -qu 'echo PWN' origin",
        "cat $(find . -maxdepth 1 -type f)",
        "cat $(find ~/.kube -type f)",
        "cd ~/.kube && echo | sed 'r config'",
        "cd ~/.kube && base64 -iconfig",
        "cd ~/.kube && cd /tmp && cd - && cat config",
        "pushd ~/.kube && pushd /tmp && popd && cat config",
    ],
)
def test_r5_c5_h1_git_clusters_and_recursive_reads_denied(cmd: str) -> None:
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd


# ── R5-H2 & FINAL-SIGNOFF-04: linear-time fork bomb & sed bracket scanner (no O(N^2)/O(N^3)) ─


def test_r5_h2_signoff04_fork_bomb_bypasses_and_linear_bounds(hosted_env) -> None:
    from agent.script_exec import resource_command_refusal
    from agent.shell_sed import iter_sed_cmds

    confine, _, _, _ = hosted_env
    for bomb in [
        "f() ( f | f & ); f",
        "f() { x='}'; f | f & }; f",
        "while true\ndo\nsleep 1 &\ndone",
        "while true; do sleep 1 & echo hi; done",
        "while true; do sleep 1 & for x in a; do echo $x; done; done",
    ]:
        assert classify_tool("Bash", {"command": bomb}, confine=confine) == "deny", bomb

    # O(N) direct checks: previously cubic while-do-done and quadratic sed [:.
    while_payload = "echo '" + "while do " * 2000 + "done'"
    bracket_payload = "s/" + "[:" * 10000 + "/x/"
    t0 = time.perf_counter()
    assert resource_command_refusal(while_payload) is None
    assert iter_sed_cmds(bracket_payload) == []
    dt_direct_ms = (time.perf_counter() - t0) * 1000
    assert dt_direct_ms < 250, f"Direct O(N) scanners took {dt_direct_ms:.1f}ms"


# ── R5-H3: nested double-quoted ${a:-${b:-'}} quote desync ───────────────────────────────


def test_r5_h3_nested_brace_quote_desync_denied_hosted(hosted_env) -> None:
    confine, _, _, _ = hosted_env
    cfg = type(
        "Cfg", (), {"persist_sessions": False, "content_root": str(confine.write_roots[0])}
    )()
    hv = HostedVerdict(cfg, "acme", confine=confine, on_deny=lambda *a: None)
    for cmd in [
        """K=SECRET_PIN; echo "${a:-${b:-'}}$((K))" '#'""",
        """A=ANTHROPIC_; B=API_KEY; printf -v P '\\044%s%s' "$A" "$B"; echo "${a:-${b:-'}}${P@P}" '#'""",
    ]:
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "deny", cmd
        out = asyncio.run(
            hv.hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, "t1", None)
        )
        assert out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", cmd


# ── R5-C5b, R5-C6, FINAL-SIGNOFF-01: IDE security-guard bash -c - / -O / -co & git exec ──


@pytest.mark.private_tree
def test_r5_c5_c6_security_guard_shell_c_and_git_exec_denied() -> None:
    hook_path = REPO_ROOT / ".agents" / "hooks" / "security-guard.py"
    spec = importlib.util.spec_from_file_location("security_guard_r5", hook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    for cmd in [
        "bash -c - 'cat .env'",
        "sh -c - 'printenv'",
        "bash -c -O nullglob 'cat .env'",
        "bash -c -O extglob 'printenv'",
        "bash -c +O extglob 'cat .env'",
        "bash -co pipefail 'cat .env'",
        "git clone -c core.fsmonitor='echo PWN' /tmp/r /tmp/d",
        "git clone -qc core.fsmonitor='echo PWN' /tmp/r /tmp/d",
        "git clone -qu 'echo PWN' /tmp/r /tmp/d",
        "git clone --upload-pack='echo PWN' /tmp/r /tmp/d",
        "git fetch --upload-pack='echo PWN' origin",
        "git archive --exec='echo PWN' HEAD",
    ]:
        d_ag, _ = mod.classify_payload(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}
        )
        d_cl, _ = mod.classify_payload({"tool_name": "Bash", "tool_input": {"command": cmd}})
        assert d_ag != "allow", f"Antigravity allowed {cmd!r}: {d_ag}"
        assert d_cl != "allow", f"Claude/Cursor allowed {cmd!r}: {d_cl}"
