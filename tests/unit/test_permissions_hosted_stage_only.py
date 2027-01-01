"""T46 — a hosted tenant run stages judgment content and never makes it live (PRD-075 A1-R21, D23).

``test_permissions_product_intake.py`` proves the pack-keyed rule (``STAGE_ONLY_PACKS``). This file
proves the other half: under a workspace confinement the judgment-promote verbs are refused whatever
the pack — a ``knowledge-refresh`` run, any other pack, and a prompt run with no pack — while the
operator's single-tenant run (no confinement) and the in-run writers keep working.
Names are fictional (``acme``).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import permissions
from agent.path_confinement import Confinement
from agent.permissions import classify_tool, make_headless_can_use_tool

REPO = Path(__file__).resolve().parents[2]

KNOWLEDGE = "Saved for your review. Approve it in the app under Knowledge."
ONBOARD = "Your company setup is ready. Approve it in the app."
PRODUCT = "Add it on the Products page."
SETTINGS = "Change your email tool in the app, under Settings."

#: command -> the denial copy the brain relays to the founder (PRD A1-R21, exact strings).
JUDGMENT = {
    "uv run python -m gtm_core.knowledge_staging promote --profile acme --topic voice": KNOWLEDGE,
    "uv run python -m gtm_core.knowledge_staging restore --profile acme --topic voice": KNOWLEDGE,
    "python -m gtm_core.brand_intake promote --profile acme": KNOWLEDGE,
    "python -m agent.onboard_cli promote --slug acme": ONBOARD,
    "uv run python -m agent.onboard_cli set-email-tool --profile acme --provider instantly": SETTINGS,
    "uv run python -m gtm_core.product_declare add --profile acme --slug gamma --name Gamma": PRODUCT,
}
#: BRAND.toml is card-owned (A1-R3): these are judgment edits too. The PRD gives them no copy of
#: their own, so only the deny is pinned for them, plus that the copy points at the app.
BRAND_EDITS = [
    "uv run python -m gtm_core.brandkit --profile acme --set identity.x --value y",
    "uv run python -m gtm_core.brandkit --profile acme --se identity.x --value y",
    "uv run python -m gtm_core.brandkit --profile acme --set=identity.x",
    "uv run python -m gtm_core.elements sync-brandkit --profile acme",
    "uv run python -m gtm_core.elements.cli sync-brandkit --profile acme",
]
#: The run-time writers: allowed inside a hosted run (they hold the run's profile lock).
IN_RUN = [
    "uv run python -m gtm_core.hooks --profile acme add-candidate --json '{}'",
    "uv run python -m gtm_core.hooks promote --profile acme --hook h1 --evidence e",
    "uv run python -m gtm_core.hooks migrate --profile acme",
    "uv run python -m gtm_core.messaging angle promote --profile acme --id a1 --evidence 'sent=1'",
    "uv run python -m gtm_core.messaging matrix --profile acme --product gamma",
    "uv run python -m gtm_core.voc.registry --profile acme apply --proposals p.json --accept x",
    "uv run python -m gtm_core.funnel record-actuals --profile acme",
]
#: Classified as an in-run writer by the stage-only table, but no skill calls it (docs/RULES.md: an
#: operator-invoked Definition-of-Done fix), so the hosted module allowlist (agent/script_exec.py,
#: TI-R12 A13) refuses it by name. That check runs in the same classify pass, after the stage-only
#: and hosted-promote rules (path_confinement.refusal -> script_exec_refusal); a deny from any layer is final.
KNOWLEDGE_META_SEED = "uv run python -m gtm_core.knowledge_meta seed --profile acme"
PACKS = ["knowledge-refresh", "prospecting", None]  # None = a hosted prompt run


def _confine(name: str = "ws-fictional-1") -> Confinement:
    return Confinement.for_workspace(name, REPO, profile_name="acme")


def _bash(command: str, pack: str | None, confine) -> str:
    return classify_tool("Bash", {"command": command}, pack=pack, confine=confine)


def _decide(command: str, pack: str | None, confine, tool: str = "Bash"):
    pytest.importorskip("claude_agent_sdk")
    cb = make_headless_can_use_tool(
        allowed_skills=frozenset({"knowledge-refresh", "learn", "setup"}),
        confine=confine,
        pack=pack,
        profile="acme",
    )
    return asyncio.run(cb(tool, {"command": command}, None))


@pytest.mark.parametrize("pack", PACKS)
@pytest.mark.parametrize("command", list(JUDGMENT))
def test_hosted_run_cannot_make_judgment_content_live(pack, command):
    assert _bash(command, pack, _confine()) == "deny"


@pytest.mark.parametrize("pack", PACKS)
@pytest.mark.parametrize("command", BRAND_EDITS)
def test_hosted_run_cannot_edit_the_brand_card(pack, command):
    assert _bash(command, pack, _confine()) == "deny"


@pytest.mark.parametrize("pack", PACKS)
@pytest.mark.parametrize("command", list(JUDGMENT))
def test_the_denial_carries_the_per_verb_copy_exactly(pack, command):
    result = _decide(command, pack, _confine())
    assert type(result).__name__ == "PermissionResultDeny"
    assert result.message == JUDGMENT[command]


@pytest.mark.parametrize("command", BRAND_EDITS)
def test_a_brand_edit_denial_says_where_a_person_does_it(command):
    result = _decide(command, None, _confine())
    assert type(result).__name__ == "PermissionResultDeny"
    assert result.message.strip() and "app" in result.message


@pytest.mark.parametrize(
    "spelled",
    [
        "python3 -m gtm_core.knowledge_staging promote --profile acme --topic voice",
        "uv run python -mgtm_core.knowledge_staging promote --profile acme --topic voice",
        'uv run python -m "gtm_core.knowledge_staging" promote --profile acme --topic voice',
        "echo staged && uv run python -m gtm_core.brand_intake promote --profile acme",
        "uv run python -m gtm_core.knowledge_staging \\\n  restore --profile acme --topic voice",
        "FOO=1 uv run python -m agent.onboard_cli promote --slug acme",
        "M=gtm_core.knowledge_staging; uv run python -m $M promote --profile acme --topic voice",
        # a verb the shell expands, or hides, is as good as the literal one
        "V=promote; uv run python -m gtm_core.knowledge_staging $V --profile acme --topic voice",
        "uv run python -m gtm_core.knowledge_staging $'promote' --profile acme --topic voice",
        'uv run python -m gtm_core.knowledge_staging "$(echo promote)" --profile acme --topic voice',
        "uv run python -m gtm_core.knowledge_staging `echo restore` --profile acme --topic voice",
        # shlex drops what follows a mid-word `#` as a comment; the shell does not
        "X=a#b uv run python -m gtm_core.knowledge_staging promote --profile acme --topic voice",
        # uv's own module flag, and a script run by path
        "M=gtm_core.knowledge_staging; uv run -m $M promote --profile acme --topic voice",
        "uv run --module=gtm_core.knowledge_staging promote --profile acme --topic voice",
        "uv run python agent/onboard_cli.py promote --slug acme",
        "uv run python $S promote --slug acme",
    ],
)
def test_a_respelled_promote_is_still_denied(spelled):
    assert _bash(spelled, None, _confine()) == "deny"


def test_a_tool_that_carries_a_shell_command_is_judged_like_bash():
    # `Monitor` runs a command too; the rule keys on the command, not the tool's name.
    result = _decide(next(iter(JUDGMENT)), None, _confine(), tool="Monitor")
    assert type(result).__name__ == "PermissionResultDeny"


@pytest.mark.parametrize("pack", PACKS)
def test_the_operators_single_tenant_run_may_still_promote(pack):
    # No workspace confinement = the VPS / laptop; the operator approved in the conversation.
    for command in (*JUDGMENT, *BRAND_EDITS):
        if ("product_declare" in command or "set-email-tool" in command) and pack is not None:
            continue  # no pack run adds a product or switches the sequencer on any layout (existing rules)
        assert _bash(command, pack, None) == "allow", (pack, command)


@pytest.mark.parametrize("pack", PACKS)
def test_in_run_writers_and_staging_stay_allowed_in_a_hosted_run(pack):
    for command in (
        *IN_RUN,
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --topic voice "
        "--from content/acme/material-intake/voice.md",
        "uv run python -m gtm_core.knowledge_staging diff --profile acme --topic voice",
        "uv run python -m gtm_core.knowledge_staging list --profile acme",
        "uv run python -m gtm_core.brand_intake stage --profile acme --spec spec.md",
        "uv run python -m gtm_core.brandkit --profile acme --check",
    ):
        assert _bash(command, pack, _confine()) == "allow", (pack, command)


@pytest.mark.parametrize("pack", PACKS)
def test_knowledge_meta_seed_is_the_operators_not_a_hosted_runs(pack):
    assert _bash(KNOWLEDGE_META_SEED, pack, _confine()) == "deny", pack
    assert _bash(KNOWLEDGE_META_SEED, pack, None) == "allow", pack


def test_the_stage_only_pack_message_still_wins_for_product_intake():
    result = _decide(next(iter(JUDGMENT)), "product-intake", _confine())
    assert type(result).__name__ == "PermissionResultDeny"
    assert permissions.STAGE_ONLY_MESSAGE in result.message


def test_every_promoting_command_is_classified_exactly_once():
    judgment = {m: set(v) for m, v in permissions.JUDGMENT_PROMOTES.items()}
    in_run = {m: set(v) for m, v in permissions.IN_RUN_WRITERS.items()}
    assert not set(judgment) & set(in_run)
    union = {**judgment, **in_run}
    assert union == {m: set(v) for m, v in permissions.PROMOTING_COMMANDS.items()}
    # the PRD-named verbs are judgment promotes, never in-run writers
    assert {"promote", "restore"} <= judgment["gtm_core.knowledge_staging"]
    assert judgment["gtm_core.brand_intake"] == {"promote"}
    assert judgment["agent.onboard_cli"] == {"promote", "set-email-tool"}
    assert judgment["gtm_core.product_declare"] == {"add"}


def test_the_denial_writes_a_denials_row(tmp_path):
    pytest.importorskip("claude_agent_sdk")
    from agent.denial_log import make_denial_sink

    cfg = SimpleNamespace(content_root=tmp_path / "content")
    cb = make_headless_can_use_tool(
        on_deny=make_denial_sink(cfg, "acme", "backend"), confine=_confine(), profile="acme"
    )
    command = "uv run python -m gtm_core.knowledge_staging promote --profile acme --topic voice"
    result = asyncio.run(cb("Bash", {"command": command}, None))
    assert type(result).__name__ == "PermissionResultDeny"
    rows = [
        json.loads(line)
        for line in (tmp_path / "content/acme/denials.jsonl").read_text().splitlines()
    ]
    assert len(rows) == 1 and rows[0]["decision"] == "deny"


# ── the PreToolUse hook: an allow rule in the project settings skips can_use_tool (issue #412) ────


def _hook_decision(hook, command: str) -> dict:
    return asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": command}}, "tu1", None))


@pytest.mark.parametrize("command", [*JUDGMENT, *BRAND_EDITS])
def test_the_hook_denies_what_the_callback_denies(command):
    from agent.stage_only_hook import make_hosted_promote_hook

    out = _hook_decision(make_hosted_promote_hook(), command)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"]


@pytest.mark.parametrize("command", IN_RUN)
def test_the_hook_leaves_in_run_writers_alone(command):
    from agent.stage_only_hook import make_hosted_promote_hook

    assert _hook_decision(make_hosted_promote_hook(), command) == {}


def test_a_failing_sink_never_turns_the_hook_denial_into_an_allow():
    from agent.stage_only_hook import make_hosted_promote_hook

    def boom(*_a):
        raise RuntimeError("ledger down")

    out = _hook_decision(make_hosted_promote_hook(boom), next(iter(JUDGMENT)))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_the_hook_is_installed_only_for_a_workspace_run(tmp_path):
    pytest.importorskip("claude_agent_sdk")
    from agent.stage_only_hook import hosted_promote_matchers

    cfg = SimpleNamespace(content_root=tmp_path / "content")
    assert hosted_promote_matchers(cfg, "acme", False) == []
    assert len(hosted_promote_matchers(cfg, "acme", True)) == 1
