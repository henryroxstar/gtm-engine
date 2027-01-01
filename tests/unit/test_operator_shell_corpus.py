"""PRD-112 Operator Shell Lockdown corpus & contract suite (T-A2 through T-A10, §3.B, §4.7, §6).

Pure text-only tests driven through the real ``classify_tool``, ``shell_refusal``,
``command_refusal``, ``deny_with_ladder``, ``make_cockpit_can_use_tool``, ``make_headless_can_use_tool``,
and ``operator_verdict_matchers``. All hosts, paths, and profiles are fictional (§R9).
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import shutil
import subprocess
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from agent.denial_log import ShellDenial, make_denial_sink, record_permission_event
from agent.path_confinement import Confinement
from agent.permissions import (
    STRIKE_LIMIT,
    Refusal,
    ShellRefusal,
    classify_tool,
    command_refusal,
    make_cockpit_can_use_tool,
    make_headless_can_use_tool,
    shell_refusal,
)
from agent.permissions import classify as perm_classify
from agent.permissions import secret_paths as perm_secret_paths
from agent.permissions import shell as perm_shell
from agent.permissions.gate import _cockpit_denial_message
from agent.permissions.ladder import DenialLadder, deny_with_ladder
from agent.permissions.secret_paths import (
    _SECRET_PATH_ALTERNATIVES,
    _SECRET_PATH_RE,
    SECRET_BASENAMES,
    is_secret_path,
)
from agent.shell_env_reads import DANGEROUS_EXEC_ENV
from agent.shell_programs import NETWORK_CLIENTS

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "operator_shell"
PRD_112 = REPO / "docs" / "prds" / "2026-12-08-operator-shell-egress-and-secret-read-lockdown.md"


def _load_cases(filename: str) -> list[dict[str, str]]:
    data = tomllib.loads((FIXTURES / filename).read_text(encoding="utf-8"))
    return list(data["cases"])


MUST_DENY = _load_cases("must_deny.toml")
MUST_ALLOW = _load_cases("must_allow_synthetic.toml")
ACCEPTED_FP = _load_cases("accepted_false_positives.toml")


# ── T-A2: bypass corpus (deny gate with exact reason_code) ──────────────────


@pytest.mark.parametrize(
    ("command", "expected_code"),
    [(c["command"], c["reason_code"]) for c in MUST_DENY],
    ids=[f"{c['reason_code']}:{c['command'][:48]}" for c in MUST_DENY],
)
def test_t_a2_bypass_corpus_denies_with_exact_reason_code(command: str, expected_code: str) -> None:
    assert classify_tool("Bash", {"command": command}) == "deny", command
    ref = command_refusal("Bash", {"command": command})
    assert ref is not None, f"expected Refusal({expected_code}) for {command!r}"
    assert ref.code == ShellRefusal(expected_code), (command, ref)


@pytest.mark.parametrize("env_name", sorted(DANGEROUS_EXEC_ENV))
def test_t_a2_every_dangerous_exec_env_is_refused(env_name: str) -> None:
    """T-A2 R4d: every member of DANGEROUS_EXEC_ENV is refused as exec_env_prefix."""
    for cmd in (
        f"{env_name}=x.example python3 --version",
        f"env {env_name}=x.example python3 --version",
        f"export {env_name}=x.example; python3 --version",
    ):
        assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
        ref = command_refusal("Bash", {"command": cmd})
        assert ref is not None and ref.code == ShellRefusal.EXEC_ENV_PREFIX, (cmd, ref)
        assert env_name in ref.message, (env_name, ref.message)


@pytest.mark.parametrize("prog", sorted(NETWORK_CLIENTS))
def test_t_a2_every_network_client_is_refused(prog: str) -> None:
    """T-A2 R3: every member of NETWORK_CLIENTS is refused as network_client."""
    cmd = f"{prog} x.example"
    assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
    ref = command_refusal("Bash", {"command": cmd})
    assert ref is not None and ref.code == ShellRefusal.NETWORK_CLIENT, (cmd, ref)
    assert prog in ref.message, (prog, ref.message)


# ── T-A3: still-allowed synthetic corpus (no over-reach) ────────────────────


@pytest.mark.parametrize(
    "command",
    [c["command"] for c in MUST_ALLOW],
    ids=[c["command"][:56] for c in MUST_ALLOW],
)
def test_t_a3_still_allowed_synthetic_corpus(command: str) -> None:
    assert classify_tool("Bash", {"command": command}) == "allow", command
    assert command_refusal("Bash", {"command": command}) is None, command


# ── T-A3b: accepted false positives & pre-existing deny regressions ─────────


@pytest.mark.parametrize(
    ("command", "expected_code", "reason"),
    [(c["command"], c["reason_code"], c["reason"]) for c in ACCEPTED_FP],
    ids=[c["command"][:52] for c in ACCEPTED_FP],
)
def test_t_a3b_accepted_false_positives_and_regressions(
    command: str, expected_code: str, reason: str
) -> None:
    assert reason.strip(), "every T-A3b row must state its one-line decision reason"
    assert classify_tool("Bash", {"command": command}) == "deny", command
    if expected_code:
        ref = command_refusal("Bash", {"command": command})
        assert ref is not None and ref.code == ShellRefusal(expected_code), (command, ref)


# ── T-A4: every refusal comes from a rule, never from a crash ───────────────


_ONE_PER_CODE: dict[ShellRefusal, str] = {
    ShellRefusal.SECRET_PATH: "grep '' .env",
    ShellRefusal.SECRET_GLOB: "cat .en?",
    ShellRefusal.SECRET_RECURSIVE: "grep -r KEY .",
    ShellRefusal.ENV_DUMP: "declare -p",
    ShellRefusal.NETWORK_CLIENT: "dig a.x.example",
    ShellRefusal.REMOTE_OPERAND: "git clone https://x.example/r.git",
    ShellRefusal.EXEC_ENV_PREFIX: "UV_INDEX_URL=https://x.example uv sync",
    ShellRefusal.GH_NOT_ALLOWLISTED: "gh gist create f",
}


def test_t_a4_direct_helpers_return_refusal_without_raising() -> None:
    assert set(_ONE_PER_CODE) == set(ShellRefusal)
    for code, cmd in _ONE_PER_CODE.items():
        prog = perm_shell._segment_program(cmd) or ""
        ref = shell_refusal(cmd, prog)
        assert ref is not None and ref.code == code, (code, cmd, ref)
        # Unguarded classifier must also deny without raising.
        assert perm_classify._classify_unguarded("Bash", {"command": cmd}) == "deny"


def test_t_a4_malformed_inputs_never_raise_in_helpers() -> None:
    malformed: list[str] = [
        "",
        "   ",
        "\x00",
        "cat '\x00.env",
        "'" * 50,
        '"' * 51,
        "$(" * 40,
        "`" * 33,
        "a " * 10_000,
        "grep -r " + ("-e " * 200),
        "git -c",
        "git config",
        "gh",
        "gh pr",
        "gh api -X",
        "uv run --with",
        "tar cf",
        "zip -r",
        "find . -exec",
        "env -u",
        "export",
        "declare -",
        "<<<",
        "<",
        ">",
    ]
    # Pad to >= 200 malformed strings covering nested quotes, control chars, escapes, and long tokens.
    for i in range(180):
        malformed.append(f"cmd{i} '\"{'$' * (i % 7)}({'(' * (i % 5)}{'\\' * (i % 4)} {chr(i % 32)}")
    assert len(malformed) >= 200
    for bad in malformed:
        shell_refusal(bad, "")
        command_refusal("Bash", {"command": bad})


# ── T-A5: closed, worded reason set; ladder/gate wiring; ledger compatibility ─


_EXPECTED_ALTERNATIVE_PHRASES: dict[ShellRefusal, str] = {
    ShellRefusal.SECRET_PATH: ".example",
    ShellRefusal.SECRET_GLOB: ".example",
    ShellRefusal.SECRET_RECURSIVE: "rg",
    ShellRefusal.ENV_DUMP: "by name",
    ShellRefusal.NETWORK_CLIENT: "MCP tool",
    ShellRefusal.REMOTE_OPERAND: "MCP tool",
    ShellRefusal.EXEC_ENV_PREFIX: "without it",
    ShellRefusal.GH_NOT_ALLOWLISTED: "read-only",
}


def test_t_a5_reason_codes_match_prd_section_6_and_carry_construct_and_alternative() -> None:
    if PRD_112.is_file():
        prd_text = PRD_112.read_text(encoding="utf-8")
        # Extract codes listed in §6 table rows (`| `code1`, `code2` | ... |`).
        section6 = prd_text.split("## 📱 6.", 1)[1].split("## 📝 7.", 1)[0]
        table_codes: set[str] = set()
        for line in section6.splitlines():
            if line.startswith("| `"):
                first_cell = line.split("|")[1]
                table_codes.update(re.findall(r"`([a-z_]+)`", first_cell))
        assert table_codes == {c.value for c in ShellRefusal}

    for code, cmd in _ONE_PER_CODE.items():
        ref = command_refusal("Bash", {"command": cmd})
        assert ref is not None and ref.code == code
        assert code.value in ref.message
        assert _EXPECTED_ALTERNATIVE_PHRASES[code].lower() in ref.message.lower(), (
            code,
            ref.message,
        )

    # Specific construct taken from the command appears in each message.
    assert ".env" in command_refusal("Bash", {"command": "sort .env"}).message
    assert ".en?" in command_refusal("Bash", {"command": "cat .en?"}).message
    assert "dig" in command_refusal("Bash", {"command": "dig a.x.example"}).message
    assert (
        "UV_INDEX_URL"
        in command_refusal("Bash", {"command": "UV_INDEX_URL=https://x.example uv sync"}).message
    )
    assert "gh gist create" in command_refusal("Bash", {"command": "gh gist create f"}).message


def test_t_a5_ladder_and_gate_obtain_text_from_shell_refusal_sentinel(monkeypatch) -> None:
    sentinel = "SENTINEL-PRD112-REASON-TEXT"

    def _fake_shell_refusal(segment: str, program: str, *, confined: bool = False) -> Refusal:
        return Refusal(ShellRefusal.GH_NOT_ALLOWLISTED, sentinel)

    monkeypatch.setattr("agent.permissions.refusal.shell_refusal", _fake_shell_refusal)

    # 1. ladder.py (brain denial text + hard stop text)
    ladder = DenialLadder()
    msg1 = deny_with_ladder(ladder, None, "Bash", {"command": "gh gist create f"}, "deny")
    assert sentinel in msg1
    for _ in range(STRIKE_LIMIT - 1):
        stop_msg = deny_with_ladder(ladder, None, "Bash", {"command": "gh gist create f"}, "deny")
    assert sentinel in stop_msg

    # 2. gate.py (_cockpit_denial_message + make_cockpit_can_use_tool strike-limit notice)
    cockpit_msg = _cockpit_denial_message(
        "Bash",
        {"command": "gh gist create f"},
        "deny",
        hit_global=False,
        total_denials=1,
        count=1,
        asked=False,
    )
    assert sentinel in cockpit_msg
    cockpit_stop = _cockpit_denial_message(
        "Bash",
        {"command": "gh gist create f"},
        "deny",
        hit_global=False,
        total_denials=STRIKE_LIMIT,
        count=STRIKE_LIMIT,
        asked=False,
    )
    assert sentinel in cockpit_stop

    notices: list[tuple[str, dict, bool]] = []

    async def _notify(tool_name: str, tool_input: dict, final: bool) -> None:
        notices.append((tool_name, tool_input, final))

    cb = make_cockpit_can_use_tool(_notify)
    r1 = asyncio.run(cb("Bash", {"command": "gh gist create f"}, None))
    assert sentinel in r1.message
    assert notices == []  # first one-off refusal sends NO operator notice
    asyncio.run(cb("Bash", {"command": "gh gist create f"}, None))
    r3 = asyncio.run(cb("Bash", {"command": "gh gist create f"}, None))
    assert sentinel in r3.message
    assert len(notices) == 1 and notices[0][2] is True
    assert getattr(notices[0][1], "reason_message", "") == sentinel


def test_t_a5_denials_jsonl_reason_field_and_ledger_verify(tmp_path: Path) -> None:
    from gtm_core.ledger_verify import verify_chain

    cfg = SimpleNamespace(content_root=tmp_path)
    profile = "testco"

    # 1. Old-style row without `reason` (non-shell denial).
    record_permission_event(
        cfg,
        profile,
        tool_name="mcp__saleshandy__activate_sequence",
        tool_input={"reason": "spoofed_by_brain"},
        decision="deny",
        outcome="denied",
        source="pipeline",
    )
    # 2. New-style row with ShellDenial typed reason through make_headless_can_use_tool.
    sink = make_denial_sink(cfg, profile, "pipeline")
    cb = make_headless_can_use_tool(on_deny=sink)
    asyncio.run(cb("Bash", {"command": "gh gist create f"}, None))
    # 3. Direct ShellDenial row for another reason code.
    record_permission_event(
        cfg,
        profile,
        tool_name="Bash",
        tool_input=ShellDenial({"command": "declare -p"}, reason="env_dump"),
        decision="deny",
        outcome="denied",
        source="cockpit",
    )

    denials_path = tmp_path / profile / "denials.jsonl"
    rows = [json.loads(line) for line in denials_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert "reason" not in rows[0]  # plain dict cannot spoof reason; non-shell unchanged
    assert rows[1]["reason"] == "gh_not_allowlisted"
    assert rows[2]["reason"] == "env_dump"

    report = verify_chain(denials_path)
    assert report.ok, report


# ── T-A6: surface agreement (Bash vs Read / Grep / Glob) + regex identity ───


def test_t_a6_one_compiled_regex_by_identity() -> None:
    assert perm_classify._SECRET_PATH_RE is _SECRET_PATH_RE
    assert perm_shell._SECRET_PATH_RE is _SECRET_PATH_RE
    assert perm_secret_paths._SECRET_PATH_RE is _SECRET_PATH_RE


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".ENV",
        "./.env",
        "deploy/.env",
        "deploy/.env.prod",
        ".en?",
        ".[e]nv",
        ".e*",
        "deploy/.env*",
        "~/.aws/credentials",
        "~/.aws/cred*",
        "$HOME/.aws/config",
        "~/.ssh/config",
        "~/.ssh/known_hosts",
        "~/.ssh/id_*",
        "~/.netrc",
        "~/.git-credentials",
        "~/.config/gh/hosts.yml",
        "~/.docker/config.json",
        "~/.docker/config.*",
        "~/.docker/*",
        "~/.kube/config",
        "~/.kube/conf*",
        "~/.kube/*",
        "~/.pypirc",
        "~/.npmrc",
        "/proc/self/environ",
        "/proc/self/env*",
        "/proc/1/environ",
        ".env.example",
        "deploy/.env.dev.example",
        "README.md",
        "gtm_core/paths.py",
    ],
)
def test_t_a6_read_grep_glob_agree_with_bash_cat(path: str) -> None:
    bash_dec = classify_tool("Bash", {"command": f"cat {path}"})
    assert classify_tool("Read", {"file_path": path}) == bash_dec, path
    assert classify_tool("Grep", {"path": path}) == bash_dec, path
    assert classify_tool("Glob", {"pattern": path}) == bash_dec, path


# ── T-A7: SECRET_BASENAMES cannot drift from _SECRET_PATH_RE ────────────────


@given(
    name=st.sampled_from(SECRET_BASENAMES),
    prefix=st.sampled_from(["", "./", "deploy/", "~/", "$HOME/"]),
    upper=st.booleans(),
)
def test_t_a7_every_secret_basename_is_accepted_by_is_secret_path(
    name: str, prefix: str, upper: bool
) -> None:
    candidate = name if name.startswith("/") else f"{prefix}{name}"
    if upper:
        candidate = candidate.upper()
    assert is_secret_path(candidate), candidate


def test_t_a7_every_regex_alternative_is_covered_by_secret_basenames() -> None:
    for alt in _SECRET_PATH_ALTERNATIVES:
        pat = re.compile(alt, re.IGNORECASE)
        assert any(pat.search(name) for name in SECRET_BASENAMES), (
            f"regex alternative {alt!r} has no matching entry in SECRET_BASENAMES"
        )


# ── T-A9: hosted parity & hosted-only strictness ────────────────────────────


def test_t_a9_hosted_parity_and_strictness(tmp_path: Path) -> None:
    confine = Confinement.for_workspace("ws-test-1", REPO, profile_name="testco")
    # Hosted-only strictness pinned: plain `ps` and `ps aux` stay `deny` under Confinement.
    assert classify_tool("Bash", {"command": "ps"}, confine=confine) == "deny"
    assert classify_tool("Bash", {"command": "ps aux"}, confine=confine) == "deny"
    assert classify_tool("Bash", {"command": "set -x"}, confine=confine) == "deny"
    # Every T-A2 bypass row is also `deny` under hosted Confinement (zero weakens).
    for row in MUST_DENY:
        assert classify_tool("Bash", {"command": row["command"]}, confine=confine) == "deny", row
    # Every T-A3b row is `deny` under hosted Confinement too.
    for row in ACCEPTED_FP:
        assert classify_tool("Bash", {"command": row["command"]}, confine=confine) == "deny", row
    # Selected T-A3 rows allowed under hosted stay allowed.
    for cmd in (
        'uv run python -m gtm_core.account_folder "Acme Example" --profile testco',
        "python3 --version",
        "echo $HOME",
        "export FOO=bar",
        "gh pr view 1",
    ):
        assert classify_tool("Bash", {"command": cmd}, confine=confine) == "allow", cmd


# ── T-A10: latency budget (<= 5ms p95) and pure-function proof ──────────────


def test_t_a10_latency_and_no_fs_or_subprocess_calls(monkeypatch) -> None:
    def _forbidden(*_a, **_kw):
        raise AssertionError("classifier must not touch filesystem or spawn subprocesses")

    monkeypatch.setattr(subprocess, "Popen", _forbidden)
    monkeypatch.setattr(os, "scandir", _forbidden)
    monkeypatch.setattr(os, "stat", _forbidden)
    monkeypatch.setattr(glob, "glob", _forbidden)

    corpus = [c["command"] for c in MUST_DENY] + [c["command"] for c in MUST_ALLOW]
    for cmd in corpus[:10]:
        classify_tool("Bash", {"command": cmd})
    times_ms: list[float] = []
    for cmd in corpus:
        t0 = time.perf_counter()
        classify_tool("Bash", {"command": cmd})
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    times_ms.sort()
    p95 = times_ms[int(len(times_ms) * 0.95)]
    assert p95 <= 5.0, f"p95 classification latency {p95:.3f}ms exceeded 5.0ms budget"


# ── §4 item 7: reachability via operator_verdict hook and headless callback ─


def test_reachability_operator_verdict_hook_and_headless_timer_callback(tmp_path: Path) -> None:
    from agent.operator_verdict import operator_verdict_matchers

    cfg = SimpleNamespace(persist_sessions=True, content_root=tmp_path)
    sink = make_denial_sink(cfg, "testco", "pipeline")
    cb = make_headless_can_use_tool(on_deny=sink)

    # 1. Headless timer callback directly denies with PRD-112 reason message.
    res = asyncio.run(cb("Bash", {"command": "declare -p"}, None))
    assert getattr(res, "behavior", None) == "deny"
    assert "env_dump" in getattr(res, "message", "")

    # 2. PreToolUse operator_verdict hook wired to the same callback denies with the same message.
    matchers = operator_verdict_matchers(cfg, "testco", cb, hosted_verdict=None)
    assert matchers
    hook = matchers[0].hooks[0]
    out = asyncio.run(
        hook({"tool_name": "Bash", "tool_input": {"command": "gh gist create f"}}, "tu-1", None)
    )
    hook_out = out["hookSpecificOutput"]
    assert hook_out["permissionDecision"] == "deny"
    assert "gh_not_allowlisted" in hook_out["permissionDecisionReason"]


# ── §3.B: honest residual 1 demonstration ─────────────────────────────────────


def test_residual_1_written_script_is_still_allowed_by_design(tmp_path: Path) -> None:
    """PRD-112 §4.C residual 1: writing and running a Python script is NOT stopped by PR-1."""
    script = tmp_path / "x.py"
    script.write_text("import os; print(len(os.environ))\n", encoding="utf-8")
    assert classify_tool("Bash", {"command": f"uv run python {script}"}) == "allow"


# ── §6 positive control: live `rg KEY` honours `.gitignore` ─────────────────


def test_positive_control_live_rg_respects_gitignore_for_dotenv(tmp_path: Path) -> None:
    if shutil.which("rg") is None or shutil.which("git") is None:
        pytest.skip("rg or git not installed in this environment")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(".env\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET_TOKEN=fixture_hidden_value_999\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("SECRET_TOKEN_DOC = 'public_placeholder'\n", encoding="utf-8")
    proc = subprocess.run(
        ["rg", "SECRET_TOKEN"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "fixture_hidden_value_999" not in proc.stdout
    assert "public_placeholder" in proc.stdout
