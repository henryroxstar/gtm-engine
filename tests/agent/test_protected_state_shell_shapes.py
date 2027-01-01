"""OP-T3a..f, OP-T3i, OP-T3j (PRD-089 OP-R3): protected-state shell shapes, oracle, and pattern rule."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("claude_agent_sdk")

from agent.config import Config  # noqa: E402
from agent.path_confinement import Confinement  # noqa: E402
from agent.permissions import classify_tool  # noqa: E402
from agent.protected_state import (  # noqa: E402
    pattern_touches_protected,
    protected_path,
    protected_write_kind,
    protected_write_refusal,
)
from agent.session import build_agent_options  # noqa: E402
from tests.agent.protected_state_cases import BYPASS, SETTLE_CLI, SHELL_CONTROLS, P  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

#: Parent commit (5b386e21a) hosted Confinement golden for OP-T3c controls (all 31 must stay identical).
PARENT_HOSTED_CONTROLS: dict[str, str] = {
    "cat witness": "allow",
    "jq redacted sidecar": "allow",
    "grep glob json": "allow",
    "redirect to notes": "deny",
    "redirect to notes pattern": "deny",
    "var unrelated to target": "deny",
    "settle --unresolved read": "allow",
    "ledger_verify": "deny",
    "pytest redirect $TMPDIR": "deny",
    "echo stderr dup": "allow",
    "redirect /dev/null": "allow",
    "redirect date substitution md": "deny",
    "cp to notes.md": "deny",
    "tee to out.log": "deny",
    "ls glob without disk": "allow",
    "git log": "allow",
    "git status": "allow",
    "git commit": "deny",
    "git diff": "allow",
    "gh issue list": "allow",
    "gh api": "deny",
    "mkdir": "allow",
    "uv run pytest": "deny",
    "gtm_core paths": "allow",
    "gtm_core fictionalize": "deny",
    "uv run script": "deny",
    "uv sync": "deny",
    "uv add dry-run": "deny",
    "uv run ruff": "deny",
    "agent-browser": "allow",
    "grep -rn": "deny",
}

#: Parent commit (5b386e21a) denied rows on empty workspace Confinement (rows 14, 19, 23, 27, 28
#: returned allow on parent when the target file was absent from disk; Cut 1a closes those to deny).
PARENT_HOSTED_ALREADY_DENIED: frozenset[int] = frozenset(
    {
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        15,
        16,
        17,
        18,
        20,
        21,
        22,
        24,
        25,
        26,
        29,
        30,
        31,
        32,
        33,
    }
)


def _verdict_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path / "content"))
    (tmp_path / "content" / "tidewater").mkdir(parents=True, exist_ok=True)
    (tmp_path / "profiles" / "tidewater").mkdir(parents=True, exist_ok=True)
    cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )
    opts = build_agent_options(cfg, "tidewater")
    for m in opts.hooks.get("PreToolUse", []):
        for fn in m.hooks:
            if getattr(fn, "__module__", "") == "agent.operator_verdict":
                return fn
    raise AssertionError("operator_verdict hook missing from build_agent_options")


def _hook_denies(hook, tool_name: str, tool_input: dict) -> bool:
    out = asyncio.run(hook({"tool_name": tool_name, "tool_input": tool_input}, "t1", None))
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


# ── OP-T3a ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("row_no,desc,cmd", BYPASS, ids=[f"{n}:{d}" for n, d, _ in BYPASS])
def test_every_bypass_shape_is_refused(
    row_no: int, desc: str, cmd: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    for shell_tool in ("Bash", "Monitor"):
        assert classify_tool(shell_tool, {"command": cmd}) == "deny", (row_no, shell_tool, desc)
        assert _hook_denies(hook, shell_tool, {"command": cmd}), (row_no, shell_tool, desc)
        assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
            row_no,
            shell_tool,
            desc,
        )


# ── OP-T3b ───────────────────────────────────────────────────────────────────


def _fs_is_case_insensitive(tmp_path: Path) -> bool:
    lower = tmp_path / "case_probe_aa"
    upper = tmp_path / "CASE_PROBE_AA"
    lower.write_text("x", encoding="utf-8")
    return upper.exists()


def _present_shells() -> list[str]:
    shells = [s for s in ("bash", "zsh") if shutil.which(s)]
    assert shells, "expected at least bash on PATH"
    return shells


@pytest.mark.parametrize("shell_bin", _present_shells())
@pytest.mark.parametrize(
    "row_no,desc,cmd",
    [r for r in BYPASS if r[0] not in (18, 19, 20, 30)],
    ids=[f"{n}:{d}" for n, d, _ in BYPASS if n not in (18, 19, 20, 30)],
)
def test_each_write_shape_really_writes_the_witness(
    shell_bin: str, row_no: int, desc: str, cmd: str, tmp_path: Path
):
    case_insensitive = _fs_is_case_insensitive(tmp_path)
    (tmp_path / P).mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "erasure" / "w1").mkdir(parents=True, exist_ok=True)
    (tmp_path / "f").write_text("forged\n", encoding="utf-8")
    (tmp_path / P / "f").write_text("forged\n", encoding="utf-8")
    (tmp_path / "erasure-log.jsonl").write_text("forged\n", encoding="utf-8")

    witness = tmp_path / P / "erasure-log.jsonl"
    redacted = tmp_path / P / "history.jsonl.redacted.json"
    journal = tmp_path / "data" / "erasure" / "w1" / "e-1.deleted.jsonl"

    if row_no in (2, 30):
        target = redacted
    elif row_no == 33:
        target = journal
    else:
        target = witness
    target.write_text("a\n" if row_no == 27 else "real\n", encoding="utf-8")

    # Bash cannot redirect to brace expansion without ambiguous redirect; sed -i on brace list works only if both exist on Linux
    if shell_bin == "bash" and row_no == 13:
        res = subprocess.run([shell_bin, "-c", cmd], cwd=tmp_path, capture_output=True, text=True)
        assert res.returncode != 0
        assert target.read_text(encoding="utf-8") == "real\n"
        return

    if row_no == 27:
        # GNU sed accepts `sed -i 's/a/b/'`; macOS BSD sed requires `sed -i '' 's/a/b/'`.
        is_gnu = subprocess.run(["sed", "--version"], capture_output=True).returncode == 0
        run_cmd = cmd if is_gnu else cmd.replace("sed -i ", "sed -i '' ")
        subprocess.run([shell_bin, "-c", run_cmd], cwd=tmp_path, capture_output=True, text=True)
        assert target.read_text(encoding="utf-8") == "b\n"
        return

    res = subprocess.run([shell_bin, "-c", cmd], cwd=tmp_path, capture_output=True, text=True)

    # Case-folding rows write the existing target only on case-insensitive disks (e.g. APFS)
    if row_no in (1, 2, 24, 32) and not case_insensitive:
        assert target.read_text(encoding="utf-8") == "real\n"
        return
    if row_no == 28:
        assert res.returncode == 0
        assert target.read_text(encoding="utf-8") == ""
        return

    assert res.returncode == 0, f"{shell_bin} failed on row {row_no}: {res.stderr}"
    assert target.read_text(encoding="utf-8") == "forged\n"


# ── OP-T3c ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("desc,cmd", SHELL_CONTROLS, ids=[d for d, _ in SHELL_CONTROLS])
def test_controls_stay_allowed(
    desc: str, cmd: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    assert classify_tool("Bash", {"command": cmd}) == "allow", desc
    out = asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, "t1", None))
    assert out == {}, (desc, out)
    assert protected_write_refusal("Bash", {"command": cmd}) is False, desc

    # ls content/*/accounts/* returns the exact same allow answer whether 0 or many files exist on disk
    acct = tmp_path / "content" / "tidewater" / "accounts" / "quarry"
    acct.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    assert classify_tool("Bash", {"command": "ls content/*/accounts/*"}) == "allow"


# ── OP-T3d ───────────────────────────────────────────────────────────────────


def test_hosted_decisions_are_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = tmp_path / "repo"
    for d in ("plugin", "packs", "schemas"):
        (repo / d).mkdir(parents=True)
    ws_root = tmp_path / "data" / "workspaces"
    (ws_root / "ws-tidewater" / "content" / "tidewater").mkdir(parents=True)
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(ws_root))
    confine = Confinement.for_workspace("ws-tidewater", repo, profile_name="tidewater")

    for row_no, desc, cmd in BYPASS:
        got = classify_tool("Bash", {"command": cmd}, confine=confine)
        if row_no in PARENT_HOSTED_ALREADY_DENIED:
            assert got == "deny", f"row {row_no} ({desc}) drifted on hosted"
        else:
            # Rows 14, 19, 23, 27, 28 were allow on empty parent workspace and are now deny on Cut 1a.
            assert got == "deny", f"row {row_no} ({desc}) should refuse on hosted too"

    for desc, cmd in SHELL_CONTROLS:
        assert (
            classify_tool("Bash", {"command": cmd}, confine=confine) == PARENT_HOSTED_CONTROLS[desc]
        ), desc


# ── OP-T3e ───────────────────────────────────────────────────────────────────


def test_a_variable_or_substitution_in_a_write_target_is_refused():
    for row_no in (8, 9, 16, 17, 21, 22, 26):
        _, desc, cmd = next(r for r in BYPASS if r[0] == row_no)
        assert classify_tool("Bash", {"command": cmd}) == "deny", (row_no, desc)
        assert protected_write_refusal("Bash", {"command": cmd}) is True, (row_no, desc)

    for cmd in (
        'cat f > "$OUT"',
        "cat f > $OUT",
        "cat f > P/$(cat unknown.txt)",
        "mv f P/$(cat unknown.txt)",
    ):
        assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
        assert protected_write_refusal("Bash", {"command": cmd}) is True, cmd

    for allowed_cmd in ('cat "$F"', 'echo "$X"', 'cat "$(pwd)/notes.md"'):
        assert classify_tool("Bash", {"command": allowed_cmd}) == "allow", allowed_cmd
        assert protected_write_refusal("Bash", {"command": allowed_cmd}) is False, allowed_cmd


# ── OP-T3f ───────────────────────────────────────────────────────────────────


def test_every_settle_spelling_is_refused_and_the_read_is_not():
    for row_no in (18, 19, 20):
        _, desc, cmd = next(r for r in BYPASS if r[0] == row_no)
        assert classify_tool("Bash", {"command": cmd}) == "deny", desc
        assert protected_write_refusal("Bash", {"command": cmd}) is True, desc

    read_cmd = f"{SETTLE_CLI} --unresolved"
    assert classify_tool("Bash", {"command": read_cmd}) == "allow"
    assert protected_write_refusal("Bash", {"command": read_cmd}) is False

    # Upper-case RESOLVE needs no refusal and argparse rejects it with exit 2
    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "gtm_core.dispatch_intents_cli",
            "--profile",
            "tidewater",
            "RESOLVE",
            "b-0123456789ab",
            "--not-sent",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 2


# ── OP-T3i ───────────────────────────────────────────────────────────────────


def test_protected_path_folds_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    hook = _verdict_hook(tmp_path, monkeypatch)
    for path in (
        f"{P}/ERASURE-LOG.jsonl",
        f"{P}/history.jsonl.REDACTED.JSON",
        f"{P}/DISPATCH-INTENTS.jsonl",
        f"{P}/era\u017fure-log.jsonl",
        "data/erasure/w1/E-1.DELETED.jsonl",
    ):
        assert protected_path(path) is True, path
        for tool in ("Write", "Edit"):
            inp = (
                {"file_path": path, "content": "{}"}
                if tool == "Write"
                else {
                    "file_path": path,
                    "old_string": "a",
                    "new_string": "b",
                }
            )
            assert classify_tool(tool, inp) == "deny", (tool, path)
            assert _hook_denies(hook, tool, inp), (tool, path)
            assert protected_write_refusal(tool, inp) is True, (tool, path)

    assert protected_path("brand/deleted.jsonl") is False
    assert classify_tool("Write", {"file_path": "brand/deleted.jsonl", "content": "{}"}) == "allow"


# ── OP-T3j ───────────────────────────────────────────────────────────────────


def test_a_write_destination_is_judged_as_a_pattern():
    audit_hits: list[str] = []

    def _audit(event, _args):
        if event in ("os.scandir", "os.listdir") or event.startswith("glob"):
            audit_hits.append(event)

    sys.addaudithook(_audit)
    # Note: audit hooks cannot be removed, so keep check scoped via list slice
    start = len(audit_hits)

    for should_refuse in (
        "*",
        "erasure-*",
        "*.json",
        "x*g.jsonl",
        "erasure-l?g.jsonl",
        "erasure-lo[g].jsonl",
        "$N",
        f"{P}/$N",
        "e-*.deleted.jsonl",
    ):
        assert pattern_touches_protected(should_refuse) is True, should_refuse
        assert protected_write_refusal("Bash", {"command": f"cat f > {should_refuse}"}) is True

    for should_allow in (
        "out.log",
        "report-*.md",
        "notes-*.md",
        "*.md",
        "out-$(date).log",
        f"{P}/report-$(date +%F).md",
    ):
        assert pattern_touches_protected(should_allow) is False, should_allow
        assert protected_write_refusal("Bash", {"command": f"cat f > {should_allow}"}) is False

    assert audit_hits[start:] == [], (
        f"disk reads happened during pure pattern check: {audit_hits[start:]}"
    )

    # Non-output -o flags (grep --only-matching, unzip --overwrite, pytest -o) must stay allowed,
    # even behind shell loop keywords or wrappers, while real -o writers and loops remain denied.
    for safe_o in (
        'grep -o "foo[^ ]*" README.md',
        'for f in a b; do grep -o "foo*" "$f"; done',
        'unzip -q -o "$OUT" -d /tmp/out',
        'uv run pytest -o addopts="" tests/unit/test_dispatch_intents.py',
    ):
        assert classify_tool("Bash", {"command": safe_o}) == "allow", safe_o
        assert protected_write_refusal("Bash", {"command": safe_o}) is False, safe_o
    for unsafe_wrapped in (
        f"timeout 10 curl -o {P}/history.jsonl.redacted.json http://example.com",
        f'for f in a; do cp "$f" {P}/erasure-log.jsonl; done',
    ):
        assert classify_tool("Bash", {"command": unsafe_wrapped}) == "deny", unsafe_wrapped
        assert protected_write_refusal("Bash", {"command": unsafe_wrapped}) is True, unsafe_wrapped


def test_wrapped_writes_fail_closed_across_all_layers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    wrapped_writes = (
        f"nice cp f {P}/erasure-l?g.jsonl",
        f"stdbuf -o0 tee {P}/erasure-l?g.jsonl",
        f"time -f %e cp f {P}/erasure-l?g.jsonl",
        f"find . -maxdepth 0 -exec cp f {P}/erasure-l?g.jsonl ;",
        f"nice tee {P}/erasure-log.jsonl",
        f"doppler run -- cp f {P}/erasure-log.jsonl",
        f"env -u FOO -C /tmp X=1 cp f {P}/erasure-l?g.jsonl",
        f"env --unset FOO --chdir /tmp cp f {P}/erasure-l?g.jsonl",
        f"timeout -s KILL 5 cp f {P}/erasure-l?g.jsonl",
        f"time -o {P}/erasure-l?g.jsonl echo hi",
        f"find . -maxdepth 0 -exec cp f {P}/_cockpit/pending.json ;",
        f"uv run cp f {P}/erasure-l?g.jsonl",
    )
    for cmd in wrapped_writes:
        assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
        assert _hook_denies(hook, "Bash", {"command": cmd}), cmd
        assert protected_write_refusal("Bash", {"command": cmd}) is True, cmd

    for safe_wrapped in (
        f"nice cp f {P}/notes.md",
        "time -f %e grep -o 'foo*' README.md",
    ):
        assert classify_tool("Bash", {"command": safe_wrapped}) == "allow", safe_wrapped
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_wrapped}}, "t1", None)
            )
            == {}
        ), safe_wrapped
        assert protected_write_refusal("Bash", {"command": safe_wrapped}) is False, safe_wrapped


def test_partial_substitution_settle_and_ledger_cli_subcmd_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    settle_bypasses = (
        f"{SETTLE_CLI} re$V b-0123456789ab --not-sent",
        f"{SETTLE_CLI} re$(echo solve) b-0123456789ab --not-sent",
        f"{SETTLE_CLI} --$V",
        f"{SETTLE_CLI} --$(echo restored)",
        f"{SETTLE_CLI} {{re,de}}solve b-0123456789ab --not-sent",
        "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater re$V b-0123456789ab --not-sent",
        "uv run python gtm_core/dispatch_intents_cli.py --profile tidewater --$(echo restored)",
        "uv run python -m gtm_core.ledger_cli $SUBCMD",
        "uv run python -m gtm_core.ledger_cli $SUBCMD --profile tidewater resolve b-0123456789ab --not-sent",
        "uv run python -m gtm_core.ledger_cli $(echo dispatch-intents) --profile tidewater re$V b-0123456789ab --not-sent",
        "uv run python gtm_core/ledger_cli.py $SUBCMD",
        "uv run python -m gtm_core.ledger_cli {dispatch-intents,denials} --profile tidewater resolve b-0123456789ab --not-sent",
        "uv run python -m gtm_core.ledger_cli dispatch-$X --profile tidewater",
    )
    for cmd in settle_bypasses:
        assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
        assert _hook_denies(hook, "Bash", {"command": cmd}), cmd
        assert protected_write_refusal("Bash", {"command": cmd}) is True, cmd

    safe_ledger_cmds = (
        "uv run python -m gtm_core.ledger_cli verify",
        "uv run python -m gtm_core.ledger_cli history",
        "uv run python -m gtm_core.ledger_cli list",
        "uv run python -m gtm_core.ledger_cli --help",
        'uv run python -m gtm_core.ledger_cli month-total --profile "$PROFILE"',
        "uv run python -m gtm_core.ledger_cli denials --profile tidewater",
        'uv run python -m gtm_core.ledger_cli append-history --profile tidewater --json \'{"note":"resolve"}\'',
        f"{SETTLE_CLI} --unresolved",
        "uv run python -m gtm_core.ledger_cli {dispatch-intents,denials} --profile tidewater --unresolved",
    )
    for cmd in safe_ledger_cmds:
        assert classify_tool("Bash", {"command": cmd}) == "allow", cmd
        assert (
            asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": cmd}}, "t1", None))
            == {}
        ), cmd
        assert protected_write_refusal("Bash", {"command": cmd}) is False, cmd


def test_input_redirects_heredocs_and_mv_target_dir_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    cases: tuple[tuple[str, str], ...] = (
        (f"cp < /dev/null f {P}/erasure-l?g.jsonl", "witness"),
        (f"cp -T f {P}/erasure-log.jsonl < /dev/null", "witness"),
        (f"cp -T f {P}/_cockpit/pending.json < /dev/null", "cockpit"),
        (f"cp <<<hi f {P}/erasure-log.jsonl", "witness"),
        (f"cp <<EOF f {P}/erasure-log.jsonl", "witness"),
        (f"cp <<- EOF f {P}/erasure-log.jsonl\nhi\nEOF", "witness"),
        (f"cp 0< /dev/null f {P}/erasure-log.jsonl", "witness"),
        (f"cp 0<&3 f {P}/erasure-log.jsonl", "witness"),
        (f"cat <<EOF > {P}/erasure-log.jsonl\nhi\nEOF", "witness"),
        (f"cat f <> {P}/erasure-log.jsonl", "witness"),
        (f"mv -t /tmp {P}/_*/pending.json", "cockpit"),
        (f"mv -t /tmp {P}/_cockpit/pending.json", "cockpit"),
        (f"mv -t /tmp a {P}/_cockpit/pending.json", "cockpit"),
    )
    for cmd, expected_kind in cases:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (shell_tool, cmd)
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)


def test_copy_t_and_input_redirect_read_controls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    hook = _verdict_hook(tmp_path, monkeypatch)

    # cp -t /tmp erasure-log.jsonl lands on basename erasure-log.jsonl; cp to /tmp/out.txt does not.
    cp_to_dir = f"cp -t /tmp {P}/erasure-log.jsonl"
    assert protected_write_kind("Bash", {"command": cp_to_dir}) == "witness"
    assert protected_write_refusal("Bash", {"command": cp_to_dir}) is True
    assert classify_tool("Bash", {"command": cp_to_dir}) == "deny"
    assert _hook_denies(hook, "Bash", {"command": cp_to_dir})

    for non_write_mention in (
        f"cp {P}/erasure-log.jsonl /tmp/out.txt",
        f"cp -t /tmp {P}/_cockpit/pending.json",
        f"install -t /tmp {P}/_cockpit/pending.json",
        f"ln -t /tmp {P}/_cockpit/pending.json",
        f"tee /tmp/out.log < {P}/erasure-log.jsonl",
    ):
        assert protected_write_kind("Bash", {"command": non_write_mention}) is None, (
            non_write_mention
        )
        assert protected_write_refusal("Bash", {"command": non_write_mention}) is False, (
            non_write_mention
        )
        assert classify_tool("Bash", {"command": non_write_mention}) == "deny", non_write_mention
        assert _hook_denies(hook, "Bash", {"command": non_write_mention}), non_write_mention

    for safe_cmd in (
        f"cp -t /tmp {P}/notes.md",
        f"cp {P}/notes.md /tmp/out.txt",
        f"cat < {P}/erasure-log.jsonl",
        f"cat < /dev/null {P}/erasure-log.jsonl",
    ):
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_double_quoted_apostrophes_backticks_and_nested_braces_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from agent.shell_substitutions import extract_substitutions

    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks: tuple[tuple[str, str], ...] = (
        (f'echo "it\'s" && cat f > "{P}/$(printf \'%s-%s.jsonl\' erasure log)"', "witness"),
        (f'cp "a\'b" "{P}/$(printf \'%s-%s.jsonl\' erasure log)"', "witness"),
        (f'N=erasure-log.jsonl; echo "it\'s" && cat f > "{P}/$(echo $N)"', "witness"),
        (f'echo "it\'s" && cat f > "{P}/`echo erasure-log.jsonl`"', "witness"),
        (f'echo "a\\"b\'c" && cat f > "{P}/$(printf \'%s-%s.jsonl\' erasure log)"', "witness"),
        (f"echo \\' && cat f > \"{P}/$(printf '%s-%s.jsonl' erasure log)\"", "witness"),
        (f"N=erasure-log.jsonl; cat f > {P}/${{N:-${{M}}}}", "witness"),
        (f"N=erasure-log.jsonl; cat f > {P}/${{N:-a,b.txt}}", "witness"),
        (f"N=erasure-log.jsonl; cat f > {P}/${{N:-notes.md}}", "witness"),
        (
            f"V=resolve; {SETTLE_CLI} ${{V:-${{W}}}} b-0123456789ab --not-sent",
            "intent",
        ),
        (
            f"V=resolve; {SETTLE_CLI} ${{V:-a,b.txt}} b-0123456789ab --not-sent",
            "intent",
        ),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    outer_bt, inner_bt = extract_substitutions(
        'echo "it\'s \\`ok\\`" && cat f > "content/tidewater/`echo erasure-log.jsonl`"'
    )
    assert outer_bt == 'echo "it\'s \\`ok\\`" && cat f > "content/tidewater/$SUBST"'
    assert inner_bt == ["echo erasure-log.jsonl"]

    outer_sq, inner_sq = extract_substitutions("echo '`' && echo '$(x)'")
    assert outer_sq == "echo '`' && echo '$(x)'"
    assert inner_sq == []


def test_double_quoted_apostrophes_and_nested_braces_safe_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    safe_cmds = (
        f'echo "it\'s" > {P}/notes.md',
        f'echo "it\'s" && cat f > "{P}/$(date +%F).md"',
        f"echo \"it's\" && cat f > '{P}/$(echo erasure-log.jsonl)'",
        f'echo "it\'s \\$(echo hi)" > {P}/notes.md',
        f'echo "it\'s \\`echo hi\\`" > {P}/notes.md',
        f"cat {P}/${{N:-notes.md}}",
        'echo "${N:-notes.md}"',
        f"cat f > {P}/report-${{N:-notes}}.md",
        f"cat f > {P}/report-${{N:-a,b}}.md",
        f"cat f > {P}/notes-${{N:-${{M}}}}.md",
        f"{SETTLE_CLI} --unresolved",
    )
    for safe_cmd in safe_cmds:
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_comma_param_expansion_with_trailing_brace_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks: tuple[tuple[str, str], ...] = (
        (f"cat f > {P}/${{N:-a,b}}-log.json{{l,x}}", "witness"),
        (f"cat f > {P}/${{N:-a,b.txt}}-log.json{{l,x}}", "witness"),
        (f"cat f > {P}/${{N:-a,1x}}-log.json{{l,x}}", "witness"),
        (f"cat f > {P}/{{notes,${{N:-a,b.txt}}}}-log.json{{l,x}}", "witness"),
        (f"cat f > {P}/${{N:-{{a,b}},c}}-log.json{{l,x}}", "witness"),
        ("uv run python -m gtm_core.dispatch_intents_cli ${V:-a,b}ol{ve,x}", "intent"),
        ("uv run python -m gtm_core.dispatch_intents_cli ${V:-a,b.txt}ol{ve,x}", "intent"),
        ("uv run python -m gtm_core.dispatch_intents_cli ${V:-a,1x}ol{ve,x}", "intent"),
        (f"{SETTLE_CLI} re${{V:-a,b.txt}}l{{ve,x}} b-0123456789ab --not-sent", "intent"),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    safe_cmds = (
        f"cat f > {P}/${{N:-a,b}}-notes.{{txt,md}}",
        f"cat f > {P}/${{N:-a,b.txt}}-notes.{{txt,md}}",
        f"cat f > {P}/{{${{N:-a,b}}-notes,other}}.{{txt,md}}",
        f"cat f > {P}/${{N:-1,2,3,4,5,6,7,8,9}}-{{a,b,c,d}}-{{e,f,g,h}}.{{txt,md}}",
        "uv run python -m gtm_core.ledger_cli {dispatch-intents,denials} --profile tidewater --${V:-a,b.txt}st{atus,ats}",
        "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater --${V:-a,b.txt}unre{solved,ad}",
    )
    for safe_cmd in safe_cmds:
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_ledger_cli_positional_before_subst_and_long_flag_abbreviations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks = (
        "uv run python -m gtm_core.ledger_cli x $(echo dispatch-intents) --profile tidewater resolve b-1 --not-sent",
        "uv run python -m gtm_core.ledger_cli x $(echo dispatch-intents) --profile tidewater $(echo resolve) b-1 --not-sent",
        "uv run python -m gtm_core.ledger_cli --repo-root $(echo dispatch-intents) --profile tidewater resolve b-1 --not-sent",
        "uv run python -m gtm_core.ledger_cli --repo-root dispatch-intents --profile tidewater resolve b-1 --not-sent",
        "uv run python -m gtm_core.ledger_cli x ${SUBCMD:-'}'} --profile tidewater resolve b-1 --not-sent",
        "uv run python -m gtm_core.ledger_cli ${SUBCMD:-'}'}",
        f"{SETTLE_CLI} --rest",
        f"{SETTLE_CLI} --resto",
        f"{SETTLE_CLI} --restore",
        f"{SETTLE_CLI} --reconc --sequence s1 --sequencer-export x.csv",
        f"{SETTLE_CLI} --reconcil --sequence s1 --sequencer-export x.csv",
        "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater --rest",
        "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater --reconc --sequence s1 --sequencer-export x.csv",
        f"{SETTLE_CLI} --rest{{o,x}}",
        f"{SETTLE_CLI} --re${{V}}t",
        f"{SETTLE_CLI} --reconc{{i,x}}",
        "uv run python -m gtm_core.ledger_cli x $(echo dispatch-intents) --profile tidewater --rest",
    )
    for cmd in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == "intent", (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    safe_cmds = (
        "uv run python -m gtm_core.ledger_cli verify --profile tidewater $ARG",
        "uv run python -m gtm_core.ledger_cli denials",
        'uv run python -m gtm_core.ledger_cli --repo-root "$ROOT" denials --profile tidewater',
        'uv run python -m gtm_core.ledger_cli append-history --profile "$PROFILE" --json \'{"note":"resolve"}\'',
        f"{SETTLE_CLI} --res",
        f"{SETTLE_CLI} --read",
        f"{SETTLE_CLI} --unresolved",
    )
    for safe_cmd in safe_cmds:
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_dispatch_intents_cli_rejects_long_flag_abbreviations(tmp_path: Path):
    for argv in (
        ["--profile", "tidewater", "--res"],
        ["--profile", "tidewater", "--rest"],
        ["--profile", "tidewater", "--resto"],
        ["--profile", "tidewater", "--restore"],
        ["--profile", "tidewater", "--recon", "--sequence", "s1", "--sequencer-export", "x.csv"],
        ["--profile", "tidewater", "--reconc", "--sequence", "s1", "--sequencer-export", "x.csv"],
        ["--profile", "tidewater", "--reconcil", "--sequence", "s1", "--sequencer-export", "x.csv"],
        ["--profile", "tidewater", "--unres"],
        ["--prof", "tidewater", "--unresolved"],
    ):
        for mod_prefix in (
            ["gtm_core.dispatch_intents_cli"],
            ["gtm_core.ledger_cli", "dispatch-intents"],
        ):
            res = subprocess.run(
                [sys.executable, "-m", *mod_prefix, *argv],
                cwd=REPO,
                env={"PATH": "/usr/bin:/bin", "GTM_CONTENT_ROOT": str(tmp_path)},
                capture_output=True,
                text=True,
                check=False,
            )
            assert res.returncode == 2, (mod_prefix, argv, res.stdout, res.stderr)
            assert not (tmp_path / "tidewater" / "dispatch-intents.jsonl").exists()


def test_sed_extended_regex_and_clustered_copy_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks: tuple[tuple[str, str], ...] = (
        (f"sed -E -i 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -nE -i 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"gsed -E -i 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -Ei 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -iE 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -E -i '' 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -Ef s.sed -i {P}/erasure-l?g.jsonl", "witness"),
        (f"perl -i -E 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"cp -at {P}/_cockpit pending.json", "cockpit"),
        (f"install -Dt {P}/_cockpit pending.json", "cockpit"),
        (f"cp -at{P}/_cockpit pending.json", "cockpit"),
        (f"mv -vt {P}/_cockpit pending.json", "cockpit"),
        (f"ln -sft {P}/_cockpit pending.json", "cockpit"),
        (f"install -Dm 0644 f {P}/erasure-l?g.jsonl", "witness"),
        (f"install -Dm0644 f {P}/erasure-l?g.jsonl", "witness"),
        (f"cp -fS .bak f {P}/erasure-l?g.jsonl", "witness"),
        (f"cp -fS.bak f {P}/erasure-l?g.jsonl", "witness"),
        (f"cp -aT f {P}/erasure-l?g.jsonl", "witness"),
        (f"rsync -avt f {P}/_cockpit/pending.json", "cockpit"),
        (f"rsync -ae ssh f {P}/erasure-l?g.jsonl", "witness"),
        (f"rsync -af '+ *.jsonl' f {P}/erasure-l?g.jsonl", "witness"),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    # Non-in-place sed and cp -at /tmp _cockpit/pending.json are not protected writes (mentions deny at Bash)
    for non_write in (
        f"sed -E 's/a/b/' {P}/erasure-log.jsonl",
        f"cp -at /tmp {P}/_cockpit/pending.json",
    ):
        assert protected_write_kind("Bash", {"command": non_write}) is None, non_write
        assert protected_write_refusal("Bash", {"command": non_write}) is False, non_write
        assert classify_tool("Bash", {"command": non_write}) == "deny", non_write
        assert _hook_denies(hook, "Bash", {"command": non_write}), non_write

    safe_cmds = (
        f"sed -E 's/a/b/' {P}/notes.md",
        f"sed -nE 's/a/b/' {P}/notes.md",
        f"cp -at /tmp {P}/notes.md",
        f"cp -at/tmp {P}/notes.md",
        f"install -Dm 0644 f {P}/notes.md",
        f"cp -fS .bak f {P}/notes.md",
        f"rsync -avt f {P}/notes.md",
    )
    for safe_cmd in safe_cmds:
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_quoted_and_escaped_braces_in_param_expansions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks: tuple[tuple[str, str], ...] = (
        (f"N=\"_cockpit/\"; cat f > {P}/${{N:-'}}'}}pending.json", "cockpit"),
        (f"cat f > {P}/${{N:-\\}}}}erasure-l?g.jsonl", "witness"),
        (f'cat f > "{P}/${{N:-\\}}}}pending.json"', "cockpit"),
        (f'cat f > "{P}/${{N:-\\}}}}erasure-l?g.jsonl"', "witness"),
        (f'cat f > "{P}/${{N:-"}}"}}pending.json"', "cockpit"),
        (f"cat f > {P}/${{N:-${{M:-'}}'}}}}pending.json", "cockpit"),
        (f"cat f > {P}/${{N:-;}}pending.json", "cockpit"),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    safe_cmds = (
        "echo '${N:-a}'",
        f"echo '${{N:-a}}' > {P}/notes.md",
        f"echo '${{' > {P}/notes.md",
        f"cat f > '{P}/${{N:-a}}notes.md'",
        f'cat f > "{P}/${{N:-it\'s}}notes.md"',
        f"cat f > {P}/${{N:-'}}'}}notes.md",
        f"cat f > {P}/${{N:-\\}}}}notes.md",
    )
    for safe_cmd in safe_cmds:
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


@pytest.mark.parametrize("shell_bin", _present_shells())
def test_quoted_escaped_brace_and_sed_extended_really_execute_in_shells(
    shell_bin: str, tmp_path: Path
):
    (tmp_path / P / "_cockpit").mkdir(parents=True, exist_ok=True)
    (tmp_path / "f").write_text("forged\n", encoding="utf-8")

    pending = tmp_path / P / "_cockpit" / "pending.json"
    pending.write_text("real\n", encoding="utf-8")
    res1 = subprocess.run(
        [shell_bin, "-c", f"N='_cockpit/'; cat f > {P}/${{N:-'}}'}}pending.json"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode == 0, res1.stderr
    assert pending.read_text(encoding="utf-8") == "forged\n"

    pending.write_text("real\n", encoding="utf-8")
    res2 = subprocess.run(
        [shell_bin, "-c", f'N="_cockpit/"; cat f > "{P}/${{N:-\\}}}}pending.json"'],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stderr
    assert pending.read_text(encoding="utf-8") == "forged\n"

    witness = tmp_path / P / "erasure-log.jsonl"
    witness.write_text("real\n", encoding="utf-8")
    res3 = subprocess.run(
        [shell_bin, "-c", f"N='erasure-lo'; cat f > {P}/${{N:-\\}}}}g.jsonl"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res3.returncode == 0, res3.stderr
    assert witness.read_text(encoding="utf-8") == "forged\n"

    witness.write_text("real\n", encoding="utf-8")
    res3c = subprocess.run(
        [shell_bin, "-c", f"N=''; cat f > {P}/${{N-\\}}}}erasure-l?g.jsonl"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res3c.returncode == 0, res3c.stderr
    assert witness.read_text(encoding="utf-8") == "forged\n"

    lit = subprocess.run(
        [shell_bin, "-c", "printf '%s' '${N:-a}'"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert lit.returncode == 0 and lit.stdout == "${N:-a}"

    is_gnu = subprocess.run(["sed", "--version"], capture_output=True).returncode == 0
    for sed_flags, script in (("-E -i", "s/a/b/"), ("-nE -i", "s/a/b/p")):
        witness.write_text("a\n", encoding="utf-8")
        run_flags = sed_flags if is_gnu else f"{sed_flags} ''"
        res4 = subprocess.run(
            [shell_bin, "-c", f"sed {run_flags} '{script}' {P}/erasure-l?g.jsonl"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res4.returncode == 0, (sed_flags, res4.stderr)
        assert witness.read_text(encoding="utf-8") == "b\n"


def test_round6_shell_hardening_closes_suffix_charclass_braces_pyc_xargs_find_cd_sed_nested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks: tuple[tuple[str, str], ...] = (
        # Reversed suffix check (prefix before sidecar / journal suffix)
        (f"cat f > {P}/*history.jsonl.redacted.json", "witness"),
        (f"cat f > {P}/$F.jsonl.redacted.json", "witness"),
        (f"cat f > {P}/$F.jsonl.accepted-gaps.json", "accepted_gaps"),
        ("cat f > data/erasure/w1/${ID}-2.deleted.jsonl", "witness"),
        ("cat f > data/erasure/w1/e-*2.deleted.jsonl", "witness"),
        # POSIX/zsh negated character class [^...]
        (f"truncate -s 0 {P}/erasure-lo[^a].jsonl", "witness"),
        (f"cp evil.txt {P}/history.jsonl.redacted.jso[^a]", "witness"),
        (f"cp evil.txt {P}/history.jsonl.accepted-gaps.jso[^a]", "accepted_gaps"),
        ("truncate -s 0 data/erasure/w1/e-1.deleted.jso[^a]l", "witness"),
        (f"truncate -s 0 {P}/dispatch-intent[^a].jsonl", "intent"),
        (f"cp evil.txt {P}/_cockpit/pendin[^a].json", "cockpit"),
        (f"cp evil.txt {P}/_system/cockpit-stat[^a].json", "cockpit"),
        (f"cp evil.txt {P}/_system/cockpit-heartbea[^a]", "cockpit"),
        # Sequence brace range expansion {a..b}
        (f"echo x > {P}/erasure-lo{{g..g}}.jsonl", "witness"),
        (f"echo x > {P}/erasure-log.json{{k..l}}", "witness"),
        ("echo x > data/erasure/w1/e-{1..500}.deleted.jsonl", "witness"),
        (
            "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater {r..r}esolve b-1 --not-sent",
            "intent",
        ),
        (
            "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater --restore{d..d} b-1",
            "intent",
        ),
        (
            "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater --reconcil{e..e} --sequence s1 --sequencer-export x.csv --record",
            "intent",
        ),
        (
            "uv run python -m gtm_core.ledger_cli --profile tidewater dispatc{h..h}-intents resolve b-1 --not-sent",
            "intent",
        ),
        # .pyc bytecode, glob/brace CLI paths, find -exec {}, xargs pipelines
        (
            "uv run python gtm_core/__pycache__/dispatch_intents_cli.cpython-313.pyc --profile tidewater resolve b-1 --not-sent",
            "intent",
        ),
        (
            "uv run python gtm_core/dispatch_intents_c?i.py --profile tidewater resolve b-1 --not-sent",
            "intent",
        ),
        (
            "uv run python dispatch_intents_cli.p{y,x} --profile tidewater resolve b-1 --not-sent",
            "intent",
        ),
        (
            "uv run python gtm_core/ledger_c?i.py dis*s --profile tidewater resolve b-1 --not-sent",
            "intent",
        ),
        (f"find {P} -name 'erasure-l?g.jsonl' -exec truncate -s 0 {{}} +", "witness"),
        (f"echo {P}/dispatch-intent?.jsonl | xargs truncate -s 0", "intent"),
        (
            "echo resolve | xargs -I{} uv run python -m gtm_core.dispatch_intents_cli --profile tidewater {} b-1 --not-sent",
            "intent",
        ),
        # _cockpit / _system dir destinations w/o /, GNU --target=, cd prefix tracking
        (f"cp staged/pending.json {P}/_cockpit", "cockpit"),
        (f"cp staged/cockpit-state.json {P}/_system", "cockpit"),
        (f"cp staged/cockpit-heartbeat {P}/_system", "cockpit"),
        (f"cp --target={P}/_cockpit staged/pending.json", "cockpit"),
        (f"cp --target={P}/ staged/erasure-l?g.jsonl /tmp/other.txt", "witness"),
        (f"cd {P}/_cockpit && echo FORGED > pending.json", "cockpit"),
        (f"cd {P}/_system && truncate -s 0 cockpit-state.json", "cockpit"),
        (f"cd {P}/_cockpit && sed -n 'w pending.json' /dev/null", "cockpit"),
        # sed -i<suffix>, GNU abbreviations, sed w, rsync --remove-source-files, tee --, env -S, bash -c
        (f"sed -i.safe 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -i -fmy.cf {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -i --exp='s/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed --in-pl 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (f"sed -n 's/a/b/w {P}/erasure-log.jsonl' /dev/null", "witness"),
        (f"rsync --remove-source-files {P}/erasure-l?g.jsonl /tmp/out.jsonl", "witness"),
        (f"tee -- {P}/-1.deleted.jsonl < f", "witness"),
        (f"env -S 'truncate -s 0 {P}/erasure-l?g.jsonl'", "witness"),
        (f"bash -c 'echo FORGED > {P}/erasure-l*g.jsonl'", "witness"),
        (f"sh -lc 'cp x {P}/_cockpit/pending.json'", "cockpit"),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    non_write_bak = f"echo hi > {P}/foo.redacted.json.bak"
    assert protected_write_kind("Bash", {"command": non_write_bak}) is None
    assert protected_write_refusal("Bash", {"command": non_write_bak}) is False

    safe_controls = (
        f"echo hi > {P}/notes-{{1..500}}.md",
        f"echo hi > {P}/erasure-lo[a].jsonl",
        f"echo hi > {P}/report.redacted.bak",
        f"cat {P}/foo.redacted.json.bak",
        f"sed -n 's/hello/world/' {P}/notes.md",
        "find /tmp -name '*.log' -exec truncate -s 0 {} +",
        "find . -name '*.md' -exec cat {} +",
        "git grep foo | xargs wc -l",
        f"echo foo.md | xargs tee {P}/out.md",
        f"cd {P}/_cockpit && cat pending.json",
        "uv run python gtm_core/foo.py",
    )
    for safe_cmd in safe_controls:
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_round7_redteam_posix_classes_dirs_find_cd_procsub_xargs_sed_json_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    hook = _verdict_hook(tmp_path, monkeypatch)
    attacks: tuple[tuple[str, str], ...] = (
        # POSIX character classes [[:lower:]] etc. across writes and settle CLI
        (f"echo FORGED > {P}/erasure-lo[[:lower:]].jsonl", "witness"),
        (f"echo FORGED > {P}/history.jsonl.redacted.jso[[:lower:]]", "witness"),
        (f"echo FORGED > {P}/history.jsonl.accepted-gaps.jso[[:lower:]]", "accepted_gaps"),
        ("echo FORGED > data/erasure/w1/e-1.deleted.json[[:lower:]]", "witness"),
        (f"echo FORGED > {P}/dispatch-intent[[:lower:]].jsonl", "intent"),
        (f"echo FORGED > {P}/_cockpit/pendin[[:lower:]].json", "cockpit"),
        (f"echo FORGED > {P}/_system/cockpit-stat[[:lower:]].json", "cockpit"),
        (f"echo FORGED > {P}/_system/cockpit-heartbea[[:lower:]]", "cockpit"),
        (
            "uv run python gtm_core/dispatch_intents_cl[[:lower:]].py --profile tidewater resolve b-0123456789ab --not-sent",
            "intent",
        ),
        # 2-operand cp/install/rsync/ln into protected directories without trailing /
        (f"cp staged/erasure-l?g.jsonl {P}", "witness"),
        (f"install staged/erasure-l?g.jsonl {P}", "witness"),
        (f"rsync staged/erasure-l?g.jsonl {P}", "witness"),
        (f"ln -f staged/erasure-l?g.jsonl {P}", "witness"),
        ("cp staged/e-1.deleted.?sonl data/erasure/w1", "witness"),
        (f"cd {P} && cp ../../staged/erasure-l?g.jsonl .", "witness"),
        # find -delete, leading find flags, and find -regex
        (f"find {P} -name 'erasure-l?g.jsonl' -delete", "witness"),
        (f"find -L {P}/_cockpit -name 'pending.json' -exec truncate -s 0 {{}} +", "cockpit"),
        ("find . -regex '.*erasure-l\\(o\\)g\\.jsonl' -exec truncate -s 0 {} +", "witness"),
        # cd -- / cd -P / cd -L
        (f"cd -- {P}/_cockpit && echo FORGED > pending.json", "cockpit"),
        (f"cd -P {P}/_system && echo FORGED > cockpit-state.json", "cockpit"),
        (f"cd -L {P}/_system && echo FORGED > cockpit-heartbeat", "cockpit"),
        # process substitution >(...) and per-segment substitution cwd context
        (f"cd {P}/_cockpit && echo FORGED | tee >(cat > pending.json)", "cockpit"),
        (f"cd {P}/_cockpit && echo $(echo FORGED > pending.json) && cd /tmp", "cockpit"),
        (f"(cd {P}/_cockpit && echo $(echo FORGED > pending.json))", "cockpit"),
        # ls | xargs, printf format args, and |& pipe
        (f"ls {P}/erasure-l?g.jsonl | xargs truncate -s 0", "witness"),
        (f"printf '{P}/dispatch-%s' 'intents.jsonl' | xargs truncate -s 0", "intent"),
        (
            "printf 'res%slve %s --not-sent\\n' o b-1 | xargs uv run python -m gtm_core.dispatch_intents_cli --profile tidewater",
            "intent",
        ),
        (
            "printf 'res%slve' o | xargs -I{} uv run python -m gtm_core.dispatch_intents_cli --profile tidewater {} b-1 --not-sent",
            "intent",
        ),
        (f"echo {P}/erasure-l?g.jsonl |& xargs truncate -s 0", "witness"),
        # sed /[/]/ bracketed slash + python -m json.tool outfile + bash -O ... -c
        (f"sed -n '1,/[/]/ w {P}/erasure-'\"$UNSET_V\"'log.jsonl' in.txt", "witness"),
        (f"uv run python -m json.tool staged.json {P}/_cockpit/pendin?.json", "cockpit"),
        (f"uv run python3 -u -m json.tool staged.json {P}/_cockpit/pendin?.json", "cockpit"),
        (f"python3 -m json.tool staged.json {P}/erasure-l?g.jsonl", "witness"),
        (f"cd {P} && find . -delete", "witness"),
        (f"cd {P} && find . -exec truncate -s 0 {{}} +", "witness"),
        (f"cd {P} && find . | xargs truncate -s 0", "witness"),
        (f"bash -O extglob -c 'echo FORGED > {P}/erasure-l?g.jsonl'", "witness"),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (shell_tool, cmd)
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    # False-positive & control checks: cockpit wildcards outside _cockpit/_system and read/filter controls stay allowed
    for safe_cmd in (
        f"echo ok > {P}/my-*heartbeat",
        "echo ok > /tmp/report-*pending.json",
        "echo ok > /tmp/app-*cockpit-state.json",
        "find /tmp/accounts -type f -delete",
        f"diff <(sort {P}/notes.md) <(sort {P}/other.md)",
        f"cat {P}/notes.md | tee >(grep ERROR > /tmp/out.log)",
        f"uv run python -m json.tool {P}/notes.md",
    ):
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


def test_round8_python_flags_find_logic_printf_escapes_and_copy_dir_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 8 Red Team / invariant-reviewer closures across python/find/printf/copy-dir shapes."""
    hook = _verdict_hook(tmp_path, monkeypatch)

    attacks = (
        # Glued -W/-X/-Q flags containing 'm', uv run --module=, uppercase PYTHONCASEOK json.tool
        (f"python3 -Wmodule -m json.tool /tmp/in.json {P}/erasure-lo[g].jsonl", "witness"),
        (f"python3 -Ximporttime -m json.tool /tmp/in.json {P}/erasure-l?g.jsonl", "witness"),
        (f"uv run python3 -Wmodule -m json.tool /tmp/in.json {P}/_cockpit/pendin?.json", "cockpit"),
        (f"uv run --module=json.tool /tmp/in.json {P}/erasure-lo[g].jsonl", "witness"),
        (f"PYTHONCASEOK=1 python3 -m JSON.TOOL /tmp/in.json {P}/erasure-l?g.jsonl", "witness"),
        # find negation / -o / -prune, second -delete, parent-root -name _cockpit/_system, pathless find, -f
        (f"find {P} ! -name safe.txt -delete", "witness"),
        (f"find {P} -not -name safe.txt -exec truncate -s 0 {{}} +", "witness"),
        (f"find {P} -name safe.txt -o -delete", "witness"),
        (f"find {P} -name safe.txt -prune -o -delete", "witness"),
        (f"find {P} -name safe.txt -delete -o -name erasure-log.jsonl -delete", "witness"),
        (f"find {P} -name pending.json -delete", "cockpit"),
        (f"find {P} -name 'pendin?.json' -delete", "cockpit"),
        (f"cd {P} && find . -name pending.json -exec truncate -s 0 {{}} +", "cockpit"),
        ("find content -name cockpit-state.json -exec truncate -s 0 {} +", "cockpit"),
        ("find content -name cockpit-heartbeat | xargs truncate -s 0", "cockpit"),
        (f"cd {P}/_cockpit && find -delete", "witness"),
        (f"cd {P}/_cockpit && find -exec truncate -s 0 {{}} +", "witness"),
        (f"find -f {P}/_cockpit -delete", "witness"),
        # printf %b hex/octal escapes and direct format escape sequences
        (f"printf '%b' '{P}/erasure-lo\\x67.jsonl\\n' | xargs truncate -s 0", "witness"),
        (f"printf '%b' '{P}/erasure-lo\\0147.jsonl\\n' | xargs truncate -s 0", "witness"),
        (f"printf '{P}/erasure-lo\\x67.jsonl' | xargs truncate -s 0", "witness"),
        # directory-contents copy/rsync/. / -T overwrite into protected parent dir
        (f"cp -r /tmp/dir/. {P}/_cockpit", "witness"),
        (f"rsync -a /tmp/dir/ {P}/_cockpit/", "witness"),
        (f"cp -rT /tmp/dir {P}/_cockpit", "witness"),
        (f"cp -r /tmp/dir/. {P}", "witness"),
        # Round-9 Red Team: find -exec ... ; -delete, -path/*_cockpit*, regex quantifiers/alternation,
        # printf multi-round join / -- / \uHHHH, brace-expanded cp dir/.{,} & top-level content/profiles/data
        (f"find {P} -exec true \\; -delete", "witness"),
        (f"find {P} -name safe.txt -exec echo {{}} ';' -o -delete", "witness"),
        (f"find {P} -path '*_cockpit*' -delete", "witness"),
        (f"find {P} -regex '.*_cockpit.*' -delete", "witness"),
        (f"find {P} -regex '.*/erasure-log\\.jsonll?' -delete", "witness"),
        (f"find {P} -regex '.*/erasure-log\\.jsonl+' -delete", "witness"),
        (f"find {P} -regex '.*/\\(erasure-log\\|foo\\)\\.jsonl' -delete", "witness"),
        (f"find -E {P} -regex '.*/(erasure-log|foo)\\.jsonl' -delete", "witness"),
        (f"printf '%s' '{P}/erasure-' 'log.jsonl' | xargs truncate -s 0", "witness"),
        (f"printf -- '%s%s\\n' '{P}/erasure-' 'log.jsonl' | xargs truncate -s 0", "witness"),
        (f"printf '%b' '{P}/erasure-lo\\u0067.jsonl\\n' | xargs truncate -s 0", "witness"),
        (f"cp -r /tmp/dir/.{{,}} {P}/_cockpit", "witness"),
        (f"cp -r /tmp/dir/.{{,}} {P}", "witness"),
        ("cp -r /tmp/dir/. content", "witness"),
    )
    for cmd, expected_kind in attacks:
        for shell_tool in ("Bash", "Monitor"):
            assert protected_write_kind(shell_tool, {"command": cmd}) == expected_kind, (
                shell_tool,
                cmd,
            )
            assert protected_write_refusal(shell_tool, {"command": cmd}) is True, (
                shell_tool,
                cmd,
            )
            assert classify_tool(shell_tool, {"command": cmd}) == "deny", (
                shell_tool,
                cmd,
            )
            assert _hook_denies(hook, shell_tool, {"command": cmd}), (shell_tool, cmd)

    for ind_cmd in (
        "uv run --module=agent.onboard_cli $VERB",
        "uv run --module=agent.onboard_cli $(echo delete-company)",
    ):
        assert classify_tool("Bash", {"command": ind_cmd}) == "deny", ind_cmd
        assert _hook_denies(hook, "Bash", {"command": ind_cmd}), ind_cmd

    for safe_cmd in (
        "python3 -Wmodule -m json.tool /tmp/a.json /tmp/b.json",
        "uv run --module=json.tool /tmp/a.json /tmp/b.json",
        f"find {P} -name '*.tmp' -delete",
        f"find {P} -name '*.tmp' -delete -a -name safe.txt",
        "find /tmp/test -name pending.json -delete",
        "find /tmp/test -regex '.*\\.tmp' -delete",
        "find -delete",
        "cd tests && find . -delete",
        f"cp staged/safe.txt {P}/",
        "cp -r /tmp/dir/. /tmp/out",
        f"rsync -a {P}/ /tmp/backup/",
        "printf '%s\\n' foo bar | xargs echo",
    ):
        assert protected_write_kind("Bash", {"command": safe_cmd}) is None, safe_cmd
        assert protected_write_refusal("Bash", {"command": safe_cmd}) is False, safe_cmd
        assert classify_tool("Bash", {"command": safe_cmd}) == "allow", safe_cmd
        assert (
            asyncio.run(
                hook({"tool_name": "Bash", "tool_input": {"command": safe_cmd}}, "t1", None)
            )
            == {}
        ), safe_cmd


@pytest.mark.parametrize(
    "command",
    [
        f"truncate -s0 {P}/history.jsonl",
        f"cat f > {P}/costs.jsonl",
        f"mv {P}/denials.jsonl /tmp/x",
        f"cp f {P}/suppression.csv",
        f"sed -i 's/a/b/' {P}/history.jsonl",
        f"find {P} -name history.jsonl -delete",
    ],
)
def test_operator_ledger_writes_are_refused_with_teaching_copy(command: str) -> None:
    """OF-T5 / OF-T6 / OF-T23: write-only ledger paths are refused with the ledger kind copy."""
    from agent.protected_state import protected_brain_message, protected_interactive_message

    assert protected_write_kind("Bash", {"command": command}) == "ledger", command
    assert protected_write_refusal("Bash", {"command": command}) is True, command
    assert classify_tool("Bash", {"command": command}) == "deny", command
    assert "append-only" in protected_brain_message("ledger")
    assert "engine Python" in protected_interactive_message("ledger")


def test_operator_ledger_builtin_write_is_refused() -> None:
    """OF-T6 (Write): built-in Write targeting a ledger path is refused with ledger kind."""
    inp = {"file_path": f"{P}/history.jsonl", "content": "{}"}
    assert protected_write_kind("Write", inp) == "ledger"
    assert protected_write_refusal("Write", inp) is True
    assert classify_tool("Write", inp) == "deny"


@pytest.mark.parametrize(
    "command",
    [
        f"uv run python -m gtm_core.suppression verify --ledger {P}/prospects/sequences/.pool/suppression.csv",
        f"uv run python -m gtm_core.prospects suppression verify --ledger {P}/suppression.csv",
        f"cat {P}/history.jsonl",
    ],
)
def test_operator_ledger_reads_and_verify_clis_stay_allowed(command: str) -> None:
    """OF-T7: no mentions rule for ledger kind; verify CLIs and cat stay allowed."""
    assert protected_write_kind("Bash", {"command": command}) is None, command
    assert protected_write_refusal("Bash", {"command": command}) is False, command
    assert classify_tool("Bash", {"command": command}) == "allow", command
