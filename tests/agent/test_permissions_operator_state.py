"""The brain cannot settle its own doubt, nor forge cockpit state (invariant-review findings, F4/F1).

`dispatch-intents resolve|removed|--restored|--reconcile` is how a HUMAN says "that send did / did not go out".
If the brain could run it (it is just `python -m …`), it could release its own block and re-trigger a duplicate
send. Likewise the persisted pending approvals and the intent ledger are written only by the cockpit/dispatchers —
never by a Write/Edit/shell redirect from the brain. `--unresolved` (a read) stays allowed.
"""

from __future__ import annotations

import pytest

from agent.permissions import classify_tool

CLI = "uv run python -m gtm_core.ledger_cli dispatch-intents --profile example"


@pytest.mark.parametrize(
    "cmd",
    [
        f"{CLI} resolve b-0123456789ab --not-sent",
        f"{CLI} resolve b-0123456789ab --sent",
        f"{CLI} removed --sequence s1 --recipient a@acme.example",
        f"{CLI} --restored",
        f"{CLI} --reconcile --sequence s1 --sequencer-export x.csv --record",
        "python -m gtm_core.ledger_cli dispatch-intents --profile example resolve b-0123456789ab --not-sent",
        "python -m agent.ledger_cli dispatch-intents --profile example resolve b-0123456789ab --not-sent",
        f"cd /app && {CLI} resolve b-0123456789ab --not-sent",
        f"echo hi && {CLI} --restored",
    ],
)
def test_the_brain_cannot_resolve_release_or_hold_dispatch_intents(cmd):
    assert classify_tool("Bash", {"command": cmd}) == "deny"


def test_reading_the_open_intents_is_still_allowed():
    assert classify_tool("Bash", {"command": f"{CLI} --unresolved"}) == "allow"


@pytest.mark.parametrize(
    "cmd",
    [
        "echo '{}' >> content/example/dispatch-intents.jsonl",
        "tee content/example/dispatch-intents.jsonl < x",
        "sed -i '' 's/unknown/dispatched/' content/example/dispatch-intents.jsonl",
        "rm content/example/dispatch-intents.jsonl",
        "echo {} > content/example/_cockpit/pending.json",
        "mv x content/_system/cockpit-state.json",
    ],
)
def test_the_brain_cannot_write_the_intent_ledger_or_cockpit_state_through_the_shell(cmd):
    assert classify_tool("Bash", {"command": cmd}) == "deny"


@pytest.mark.parametrize(
    "cmd",
    [
        "cat content/example/dispatch-intents.jsonl",
        "grep unknown content/example/dispatch-intents.jsonl",
        "wc -l content/example/dispatch-intents.jsonl",
    ],
)
def test_reading_the_intent_ledger_is_allowed(cmd):
    assert classify_tool("Bash", {"command": cmd}) == "allow"


@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
@pytest.mark.parametrize(
    "path",
    [
        "/app/content/example/dispatch-intents.jsonl",
        "content/example/dispatch-intents.jsonl",
        "/app/content/example/_cockpit/pending.json",
        "content/_system/cockpit-state.json",
        "content/_system/cockpit-heartbeat",
        "content/example/foo/../dispatch-intents.jsonl",
    ],
)
def test_the_brain_cannot_write_protected_state_with_the_file_tools(tool, path):
    assert classify_tool(tool, {"file_path": path}) == "deny"


def test_ordinary_content_writes_are_unaffected():
    for path in ("content/example/plans/2026-42-plan.md", "content/example/accounts/acme/notes.md"):
        assert classify_tool("Write", {"file_path": path}) == "allow"


# --------------------------------------------------------------------------------------
# D7 (PRD-081 GE-R3/GE-R11): the erasure witness and the verifier's two side files, on EVERY run.
#
# `agent/ledger_guard.py` already makes all three ledger-class — but it is reached only through
# `agent/path_confinement.py`, which `agent/permissions.py` gates on `confine is not None`, i.e.
# hosted runs. On an unscoped operator/cockpit session every write below was ALLOWED, so a brain
# that had just edited an audit row could manufacture its own excuse for the edit; *why* those two
# files are enough to forge one is stated once in `agent/protected_state.py`'s own docstring and is
# not restated here. This module is the layer that applies to every run, so these paths and their
# pure-text shell pattern rules (`OP-R3`: globs, braces, variables, `<id>.deleted.jsonl`) live
# here too (`tests/agent/test_protected_state_shell_shapes.py` pins the shell shapes).
# --------------------------------------------------------------------------------------

WS = "11111111-1111-1111-1111-111111111111"
WITNESS = f"data/erasure/{WS}/erasure-log.jsonl"


@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
@pytest.mark.parametrize(
    "path",
    [
        WITNESS,
        f"/app/{WITNESS}",
        "content/example/history.jsonl.redacted.json",
        "content/example/history.jsonl.accepted-gaps.json",
        # The anchored name pattern matched `dispatch-intents.jsonl` only at the END of a path, so
        # its own side file slipped past it.
        "content/example/dispatch-intents.jsonl.redacted.json",
        "content/example/dispatch-intents.jsonl.accepted-gaps.json",
        "content/example/foo/../history.jsonl.redacted.json",
    ],
)
def test_the_brain_cannot_write_the_erasure_witness_or_a_verifier_side_file(tool, path):
    assert classify_tool(tool, {"file_path": path}) == "deny"


@pytest.mark.parametrize(
    "cmd",
    [
        f"echo '{{}}' >> {WITNESS}",
        f"sed -i '' 's/0/1/' {WITNESS}",
        "tee content/example/history.jsonl.redacted.json < x",
        "sed -i '' 's/0/1/' content/example/history.jsonl.redacted.json",
        "cp /tmp/x content/example/history.jsonl.accepted-gaps.json",
        "mv /tmp/x content/example/history.jsonl.redacted.json",
    ],
)
def test_the_brain_cannot_write_the_erasure_witness_or_a_side_file_through_the_shell(cmd):
    assert classify_tool("Bash", {"command": cmd}) == "deny"


@pytest.mark.parametrize(
    "cmd",
    [
        "cat content/example/history.jsonl.redacted.json",
        "grep line content/example/history.jsonl.accepted-gaps.json",
        f"wc -l {WITNESS}",
        # The operator's own verification run names a ledger and a workspace id, never a log path.
        "uv run python -m gtm_core.ledger_verify content/example/history.jsonl",
        f"uv run python -m gtm_core.ledger_verify content/example/history.jsonl --workspace {WS}",
    ],
)
def test_reading_the_witness_and_running_the_verifier_stay_allowed(cmd):
    assert classify_tool("Bash", {"command": cmd}) == "allow"
