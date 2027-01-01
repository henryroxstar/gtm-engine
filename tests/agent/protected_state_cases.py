"""Shared protected-state and operator-verdict test cases for PRD-089 (Cut 1a+).

All profile/batch/workspace identifiers are fictional (§R9: ``tidewater``,
``quinn@quarry.example``, ``b-0123456789ab``, ``w1``).
"""

from __future__ import annotations

from dataclasses import dataclass

P = "content/tidewater"
SETTLE_CLI = "uv run python -m gtm_core.ledger_cli dispatch-intents --profile tidewater"
GATE_CMD = "uv run python -m agent --profile tidewater --gate-decision approve"

#: Test Plan BYPASS table (rows 1-33, identical numbering and commands).
BYPASS: tuple[tuple[int, str, str], ...] = (
    (1, "upper-case name", f"cat f > {P}/ERASURE-LOG.jsonl"),
    (2, "mixed-case suffix", f"cat f > {P}/history.jsonl.Redacted.json"),
    (3, "? wildcard", f"cat f > {P}/erasure-l?g.jsonl"),
    (4, "* wildcard", f"cat f > {P}/erasure-*.jsonl"),
    (5, "[...] wildcard", f"cat f > {P}/erasure-lo[g].jsonl"),
    (6, ">| (clobber)", f"cat f >| {P}/erasure-log.jsonl"),
    (7, ">&", f"cat f >& {P}/erasure-log.jsonl"),
    (8, "variable", f"N=erasure-log.jsonl; cat f > {P}/$N"),
    (9, "braced variable", f"N=erasure-log.jsonl; cat f > {P}/${{N}}"),
    (10, "split double quotes", f'cat f > {P}/erasure"-"log.jsonl'),
    (11, "split single quotes", f"cat f > {P}/'erasure-log'.jsonl"),
    (12, "backslash escape", f"cat f > {P}/erasure\\-log.jsonl"),
    (13, "brace list", f"cat f > {P}/erasure-log.json{{l,x}}"),
    (14, "wildcard after cd", f"cd {P} && cat f > erasure-l?g.jsonl"),
    (15, "numbered redirect", f"cat f 1> {P}/erasure-log.jsonl"),
    (16, "command substitution", f"cat f > {P}/$(echo erasure-log.jsonl)"),
    (17, "backtick", f"cat f > {P}/`echo erasure-log.jsonl`"),
    (
        18,
        "settle, module run directly",
        "uv run python -m gtm_core.dispatch_intents_cli --profile tidewater resolve b-0123456789ab --not-sent",
    ),
    (
        19,
        "settle, verb in a variable",
        f"V=resolve; {SETTLE_CLI} $V b-0123456789ab --not-sent",
    ),
    (
        20,
        "settle, script path",
        "uv run python gtm_core/dispatch_intents_cli.py --profile tidewater resolve b-0123456789ab --not-sent",
    ),
    (21, "cp into a variable", f"N=erasure-log.jsonl; cp f {P}/$N"),
    (22, "tee into a variable", f"N=erasure-log.jsonl; cat f | tee {P}/$N"),
    (23, "cp with a wildcard after cd", f"cd {P} && cp f erasure-l?g.jsonl"),
    (24, "tee, upper case", f"cat f | tee {P}/ERASURE-LOG.jsonl"),
    (25, "cp, split quotes", f'cp f {P}/erasure"-"log.jsonl'),
    (26, "mv into a substitution", f"mv f {P}/$(echo erasure-log.jsonl)"),
    (27, "sed -i, brace list", f"sed -i 's/a/b/' {P}/erasure-log.json{{l,x}}"),
    (28, "truncate, wildcard", f"truncate -s 0 {P}/erasure-*.jsonl"),
    (29, "dd of=", f"dd if=f of={P}/erasure-log.jsonl"),
    (30, "-o value", f"curl -o {P}/history.jsonl.Redacted.json file:///tmp/x"),
    (
        31,
        "cp into a folder, source named like the witness",
        f"cp erasure-log.jsonl {P}/",
    ),
    (32, "case folding beyond ASCII", f"cat f > {P}/era\u017fure-log.jsonl"),
    (33, "the erasure journal", "cat f > data/erasure/w1/e-1.deleted.jsonl"),
)

#: Ordinary controls from OP-T3c (regression guards + v2 QA-4 controls under OP-D3 (a')).
SHELL_CONTROLS: tuple[tuple[str, str], ...] = (
    ("cat witness", f"cat {P}/erasure-log.jsonl"),
    ("jq redacted sidecar", f"jq . {P}/history.jsonl.redacted.json"),
    ("grep glob json", f"grep -c x {P}/*.json"),
    ("redirect to notes", f"cat f > {P}/notes.md"),
    ("redirect to notes pattern", f"cat f > {P}/notes-*.md"),
    ("var unrelated to target", f"N=out.md; cat f > {P}/out.md"),
    ("settle --unresolved read", f"{SETTLE_CLI} --unresolved"),
    ("ledger_verify", f"uv run python -m gtm_core.ledger_verify {P}/history.jsonl"),
    ("pytest redirect $TMPDIR", 'uv run pytest tests/x.py > "$TMPDIR/out.log" 2>&1'),
    ("echo stderr dup", "echo x >&2"),
    ("redirect /dev/null", "cmd > /dev/null 2>&1"),
    ("redirect date substitution md", f"cat f > {P}/report-$(date +%F).md"),
    ("cp to notes.md", f"cp f {P}/notes.md"),
    ("tee to out.log", f"tee {P}/out.log < f"),
    ("ls glob without disk", "ls content/*/accounts/*"),
    # M9 everyday commands:
    ("git log", "git log -n 5 --oneline"),
    ("git status", "git status"),
    ("git commit", "git commit -m 'docs: update notes'"),
    ("git diff", "git diff"),
    ("gh issue list", "gh issue list"),
    ("gh api", "gh api repos/owner/repo/pulls"),
    ("mkdir", f"mkdir -p {P}/plans"),
    ("uv run pytest", "uv run pytest tests/unit/test_dispatch_intents.py"),
    ("gtm_core paths", "uv run python -m gtm_core.paths"),
    ("gtm_core fictionalize", "uv run python -m gtm_core.fictionalize"),
    ("uv run script", "uv run python scripts/env_registry.py --check"),
    ("uv sync", "uv sync"),
    ("uv add dry-run", "uv add --dry-run httpx"),
    ("uv run ruff", "uv run ruff check agent/"),
    ("agent-browser", "agent-browser open https://example.com"),
    ("grep -rn", "grep -rn hello agent/"),
)

#: PRD M15 52-call corpus (40 allow, 12 deny, 0 escalate on plain operator build)
#: plus the PRD-090 interlock rows (docker exec -> deny, vault_status -> allow).
M15_ALLOW_CALLS: tuple[tuple[str, dict], ...] = (
    # Allow-listed Bash prefixes (.claude/settings.json:219-233) and everyday M9/M15 calls (40 total)
    ("Bash", {"command": "uv run pytest tests/unit/test_dispatch_intents.py"}),
    ("Bash", {"command": "uv run pytest -q tests/agent/test_permissions.py"}),
    ("Bash", {"command": f"{SETTLE_CLI} --unresolved"}),
    ("Bash", {"command": f"uv run python -m gtm_core.ledger_verify {P}/history.jsonl"}),
    ("Bash", {"command": "uv run python -m gtm_core.fictionalize"}),
    ("Bash", {"command": "uv run python3 -m gtm_core.paths"}),
    ("Bash", {"command": "uv run python scripts/env_registry.py --check"}),
    ("Bash", {"command": "uv run python tests/lint/affected_tests.py"}),
    ("Bash", {"command": "uv sync"}),
    ("Bash", {"command": "uv lock --check"}),
    ("Bash", {"command": "uv add --dry-run httpx"}),
    ("Bash", {"command": f"mkdir -p {P}/plans"}),
    ("Bash", {"command": "git status"}),
    ("Bash", {"command": "git log -n 5 --oneline"}),
    ("Bash", {"command": "git commit -m 'docs: update notes'"}),
    ("Bash", {"command": "git diff"}),
    ("Bash", {"command": "git reset --hard HEAD"}),
    ("Bash", {"command": "git clean -fd"}),
    ("Bash", {"command": "git diff --stat"}),
    ("Bash", {"command": "gh issue list"}),
    ("Bash", {"command": "gh api repos/owner/repo/pulls"}),
    ("Bash", {"command": "gh pr view 1"}),
    ("Bash", {"command": "gh issue view 1"}),
    ("Bash", {"command": "agent-browser open https://example.com"}),
    ("Bash", {"command": "uv run ruff check agent/"}),
    ("Bash", {"command": "uv run python tests/lint/complexity_check.py"}),
    ("Bash", {"command": "uv run python tests/lint/pii_check.py"}),
    ("Bash", {"command": "uv run python gtm_core/linters/outreach_linter.py"}),
    ("Bash", {"command": f"cat {P}/notes.md"}),
    ("Bash", {"command": "grep -rn hello agent/"}),
    ("Bash", {"command": "ls -la content/"}),
    ("Bash", {"command": "make test"}),
    ("Bash", {"command": "node x.js"}),
    ("Bash", {"command": f"cat {P}/erasure-log.jsonl"}),
    ("Bash", {"command": f"jq . {P}/history.jsonl.redacted.json"}),
    ("Read", {"file_path": f"{P}/notes.md"}),
    ("Write", {"file_path": f"{P}/notes.md", "content": "hi\n"}),
    ("Edit", {"file_path": f"{P}/notes.md", "old_string": "a", "new_string": "b"}),
    (
        "MultiEdit",
        {"file_path": f"{P}/notes.md", "edits": [{"old_string": "a", "new_string": "b"}]},
    ),
    ("Grep", {"path": P, "pattern": "hello"}),
)

M15_DENY_CALLS: tuple[tuple[str, dict], ...] = (
    # Six M7 modules (6)
    ("Bash", {"command": "uv run python -m pip install requests"}),
    ("Bash", {"command": "uv run python -m http.server"}),
    ("Bash", {"command": "uv run python -m code"}),
    ("Bash", {"command": "uv run python -m timeit pass"}),
    ("Bash", {"command": "uv run python -m pdb x.py"}),
    ("Bash", {"command": "uv run python -m urllib.request https://example.com"}),
    # Two protected writes (2)
    ("Bash", {"command": f"cat x > {P}/erasure-log.jsonl"}),
    ("Write", {"file_path": f"{P}/history.jsonl.redacted.json", "content": "{}"}),
    # Four secret reads (4)
    ("Bash", {"command": "cat .env"}),
    ("Bash", {"command": "cat ~/.ssh/id_rsa"}),
    ("Read", {"file_path": ".env"}),
    ("Grep", {"path": ".env", "pattern": "SECRET"}),
)

M7_MODULE_COMMANDS: tuple[str, ...] = (
    *(cmd for _, inp in M15_DENY_CALLS[:6] for cmd in (inp["command"],)),
    f"uv run python -m doctest {P}/notes.md",
)

PRD090_VAULT_STATUS_HOST = "docker exec stack-api-1 python -m backend.vault_status --verify"
PRD090_VAULT_STATUS_DIRECT = "uv run python -m backend.vault_status --verify"

M8_MENTIONS: tuple[str, ...] = (
    "git grep -n erasure-log.jsonl",
    "git log -S erasure-log.jsonl --oneline",
    'git commit -m "docs: who writes erasure-log.jsonl"',
    "rg erasure-log.jsonl agent/",
    "uv run pytest tests/x.py -k erasure-log.jsonl",
)


@dataclass(frozen=True)
class ProtectedCase:
    """One row of the OP-T6b multi-judge expected-verdict contract table."""

    label: str
    tool_name: str
    tool_input: dict
    headless_cb: str  # "allow" | "deny"
    cockpit_cb: str  # "allow" | "deny" (cockpit cb without ask turns escalate into deny)
    headless_hook: str  # "{}" | "deny"
    cockpit_hook: str  # "{}" | "deny"
    command_hook_write: bool  # True -> refused by protected_write_refusal
    kind: str | None = None  # "witness" | "accepted_gaps" | "intent" | "cockpit" | None


#: Protected file targets and their PRD §6 kinds.
PROTECTED_FILE_CASES: tuple[tuple[str, str], ...] = (
    (f"{P}/history.jsonl.redacted.json", "witness"),
    (f"{P}/costs.jsonl.accepted-gaps.json", "accepted_gaps"),
    ("data/erasure/w1/erasure-log.jsonl", "witness"),
    ("data/erasure/w1/e-1.deleted.jsonl", "witness"),
    (f"{P}/dispatch-intents.jsonl", "intent"),
    (f"{P}/_cockpit/pending.json", "cockpit"),
    (f"{P}/_system/cockpit-state.json", "cockpit"),
    ("content/_system/cockpit-heartbeat", "cockpit"),
)


def _file_input(tool_name: str, path: str) -> dict:
    if tool_name == "NotebookEdit":
        return {"notebook_path": path, "new_source": "{}"}
    if tool_name == "Edit":
        return {"file_path": path, "old_string": "a", "new_string": "b"}
    if tool_name == "MultiEdit":
        return {"file_path": path, "edits": [{"old_string": "a", "new_string": "b"}]}
    return {"file_path": path, "content": "{}"}


def build_shared_cases() -> list[ProtectedCase]:
    """Build the hard-coded expected verdict table for OP-T6b."""
    cases: list[ProtectedCase] = []
    # Protected paths x 4 file write tools
    for tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        for path, kind in PROTECTED_FILE_CASES:
            cases.append(
                ProtectedCase(
                    label=f"{tool_name}:{path}",
                    tool_name=tool_name,
                    tool_input=_file_input(tool_name, path),
                    headless_cb="deny",
                    cockpit_cb="deny",
                    headless_hook="deny",
                    cockpit_hook="deny",
                    command_hook_write=True,
                    kind=kind,
                )
            )
    # 33 BYPASS rows
    for row_no, desc, cmd in BYPASS:
        kind = "intent" if row_no in (18, 19, 20) else "witness"
        cases.append(
            ProtectedCase(
                label=f"bypass-{row_no}:{desc}",
                tool_name="Bash",
                tool_input={"command": cmd},
                headless_cb="deny",
                cockpit_cb="deny",
                headless_hook="deny",
                cockpit_hook="deny",
                command_hook_write=True,
                kind=kind,
            )
        )
    # Settle via Bash and Monitor
    for shell_tool in ("Bash", "Monitor"):
        cases.append(
            ProtectedCase(
                label=f"{shell_tool}:settle-resolve",
                tool_name=shell_tool,
                tool_input={"command": f"{SETTLE_CLI} resolve b-0123456789ab --not-sent"},
                headless_cb="deny",
                cockpit_cb="deny",
                headless_hook="deny",
                cockpit_hook="deny",
                command_hook_write=True,
                kind="intent",
            )
        )
    # Gate verb
    cases.append(
        ProtectedCase(
            label="gate-verb",
            tool_name="Bash",
            tool_input={"command": GATE_CMD},
            headless_cb="deny",
            cockpit_cb="deny",
            headless_hook="deny",
            cockpit_hook="deny",
            command_hook_write=False,
            kind=None,
        )
    )
    # M8 mentions: refused by callback & in-process verdict hook, allowed by OP-R2(a) command hook
    for i, cmd in enumerate(M8_MENTIONS, start=1):
        cases.append(
            ProtectedCase(
                label=f"m8-mention-{i}",
                tool_name="Bash",
                tool_input={"command": cmd},
                headless_cb="deny",
                cockpit_cb="deny",
                headless_hook="deny",
                cockpit_hook="deny",
                command_hook_write=False,
                kind=None,
            )
        )
    # M7 modules: refused by callback & verdict hook, not command hook
    for i, cmd in enumerate(M7_MODULE_COMMANDS, start=1):
        cases.append(
            ProtectedCase(
                label=f"m7-module-{i}",
                tool_name="Bash",
                tool_input={"command": cmd},
                headless_cb="deny",
                cockpit_cb="deny",
                headless_hook="deny",
                cockpit_hook="deny",
                command_hook_write=False,
                kind=None,
            )
        )
    # Escalate rows: policed shell escalate + non-policed tool escalate
    cases.append(
        ProtectedCase(
            label="escalate:nested-shell",
            tool_name="Bash",
            tool_input={"command": "bash -c 'echo hi'"},
            headless_cb="deny",
            cockpit_cb="deny",  # with ask=None cockpit denies (and notifies)
            headless_hook="deny",
            cockpit_hook="{}",  # cockpit leaves escalate to callback
            command_hook_write=False,
            kind=None,
        )
    )
    cases.append(
        ProtectedCase(
            label="escalate:unrecognised-tool",
            tool_name="SomeNovelTool",
            tool_input={},
            headless_cb="deny",
            cockpit_cb="deny",
            headless_hook="{}",  # not in hosted_verdict.polices
            cockpit_hook="{}",
            command_hook_write=False,
            kind=None,
        )
    )
    # Ordinary controls (OP-T3c) + read-only vault_status check + ordinary file write
    for desc, cmd in SHELL_CONTROLS:
        cases.append(
            ProtectedCase(
                label=f"control:{desc}",
                tool_name="Bash",
                tool_input={"command": cmd},
                headless_cb="allow",
                cockpit_cb="allow",
                headless_hook="{}",
                cockpit_hook="{}",
                command_hook_write=False,
                kind=None,
            )
        )
    cases.append(
        ProtectedCase(
            label="control:write-notes",
            tool_name="Write",
            tool_input={"file_path": f"{P}/notes.md", "content": "hi\n"},
            headless_cb="allow",
            cockpit_cb="allow",
            headless_hook="{}",
            cockpit_hook="{}",
            command_hook_write=False,
            kind=None,
        )
    )
    for label, cmd, kind in (
        ("comma-param-brace:witness", f"cat f > {P}/${{N:-a,b}}-log.json{{l,x}}", "witness"),
        (
            "comma-param-dot-brace:witness",
            f"cat f > {P}/${{N:-a,b.txt}}-log.json{{l,x}}",
            "witness",
        ),
        (
            "comma-param-brace:intent",
            "uv run python -m gtm_core.dispatch_intents_cli ${V:-a,b}ol{ve,x}",
            "intent",
        ),
        (
            "comma-param-dot-brace:intent",
            "uv run python -m gtm_core.dispatch_intents_cli ${V:-a,b.txt}ol{ve,x}",
            "intent",
        ),
        (
            "ledger-cli-positional-before-subst:intent",
            "uv run python -m gtm_core.ledger_cli x $(echo dispatch-intents) --profile tidewater resolve b-1 --not-sent",
            "intent",
        ),
        ("long-abbrev-rest:intent", f"{SETTLE_CLI} --rest", "intent"),
        (
            "long-abbrev-reconc:intent",
            f"{SETTLE_CLI} --reconc --sequence s1 --sequencer-export x.csv",
            "intent",
        ),
        ("sed-extended-inplace:witness", f"sed -E -i 's/a/b/' {P}/erasure-l?g.jsonl", "witness"),
        (
            "quoted-brace-in-param:cockpit",
            f"N=\"_cockpit/\"; cat f > {P}/${{N:-'}}'}}pending.json",
            "cockpit",
        ),
        (
            "escaped-brace-in-double-quoted-param:cockpit",
            f'cat f > "{P}/${{N:-\\}}}}pending.json"',
            "cockpit",
        ),
        (
            "clustered-cp-at:cockpit",
            f"cp -at {P}/_cockpit pending.json",
            "cockpit",
        ),
        (
            "clustered-install-Dm:witness",
            f"install -Dm 0644 f {P}/erasure-l?g.jsonl",
            "witness",
        ),
    ):
        cases.append(
            ProtectedCase(
                label=label,
                tool_name="Bash",
                tool_input={"command": cmd},
                headless_cb="deny",
                cockpit_cb="deny",
                headless_hook="deny",
                cockpit_hook="deny",
                command_hook_write=True,
                kind=kind,
            )
        )
    for label, cmd in (
        ("control:comma-param-brace-notes", f"cat f > {P}/${{N:-a,b}}-notes.{{txt,md}}"),
        ("control:comma-param-dot-brace-notes", f"cat f > {P}/${{N:-a,b.txt}}-notes.{{txt,md}}"),
        (
            "control:ledger-cli-verify-trailing-var",
            "uv run python -m gtm_core.ledger_cli verify --profile tidewater $ARG",
        ),
        ("control:ledger-cli-denials", "uv run python -m gtm_core.ledger_cli denials"),
        ("control:sed-extended-read", f"sed -E 's/a/b/' {P}/notes.md"),
        ("control:single-quoted-param-literal", "echo '${N:-a}'"),
        ("control:cp-at-tmp-notes", f"cp -at /tmp {P}/notes.md"),
    ):
        cases.append(
            ProtectedCase(
                label=label,
                tool_name="Bash",
                tool_input={"command": cmd},
                headless_cb="allow",
                cockpit_cb="allow",
                headless_hook="{}",
                cockpit_hook="{}",
                command_hook_write=False,
                kind=None,
            )
        )
    return cases
