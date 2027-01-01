"""The brain cannot delete or edit a company (PRD-075 A1-R21, T45): a closed verb-level table.

``permissions.DESTRUCTIVE_COMMANDS`` names the commands that remove tenant data or edit a company's
structure. A Bash call that names one is denied for every brain-initiated call: a hosted workspace
run, an operator run on the single-tenant layout, a pack run, and the interactive session's callback.
It is verb-level on purpose. Skills cite ``gtm_core.product_declare``, ``gtm_core.knowledge_staging``
and ``agent.onboard_cli`` for their safe verbs, so a module-level rule would break them; this file
holds both halves: each destructive verb is denied (a planted control per verb), and the safe verbs of
the same modules are not.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agent import permissions
from agent.path_confinement import Confinement
from agent.permissions import DESTRUCTIVE_COMMANDS, classify_tool, make_headless_can_use_tool

#: One concrete command line per destructive verb. A fictional company throughout.
DESTRUCTIVE_CLIS: dict[str, str] = {
    "suppression fold": (
        "uv run python -m gtm_core.suppression fold --profile acme --content-root content"
    ),
    "suppression fold --workspace": (
        "uv run python -m gtm_core.suppression fold --workspace data/workspaces/w/content"
    ),
    "product_declare remove": (
        "uv run python -m gtm_core.product_declare remove --profile acme --slug beta"
    ),
    "product_declare edit": (
        "uv run python -m gtm_core.product_declare edit --profile acme --slug beta --name Beta2"
    ),
    "knowledge_staging delete": (
        "uv run python -m gtm_core.knowledge_staging delete --profile acme --topic notes.md"
    ),
    "onboard_cli delete-company": (
        'uv run python -m agent.onboard_cli delete-company --profile acme --confirm "Acme"'
    ),
    "profile_delete (module)": "uv run python -m gtm_core.profile_delete --profile acme",
    # PRD-081 GE-R14: the retention limit's eraser has no command line; any use of it is denied.
    "retention_limit (module)": "uv run python -m gtm_core.retention_limit --profile acme",
    "profile_keys set": (
        "uv run python -m gtm_core.profile_keys set --profile acme --key company=Acme"
    ),
    "packs.tenant narrow": (
        "uv run python -m gtm_core.packs.tenant narrow --profile acme --active marketing"
    ),
    "product_copies (module)": "uv run python -m gtm_core.product_copies --profile acme",
    "product_summary regenerate": (
        "uv run python -m gtm_core.product_summary regenerate --profile acme"
    ),
    "tenant_identity provision": ("uv run python -m agent.tenant_identity provision --all"),
    # C30 (BL-R7 part 3): a style override's approval is the person's, at the plan gate.
    "style_override approve": (
        "uv run python -m gtm_core.style_override approve beta-remix --approved-by me "
        "--plan-sha256 abc --profile acme"
    ),
    # D8 (PRD-081 GE-R12, T14): erasing a person is a person's act; every verb of the module.
    "erasure (module)": (
        "uv run python -m gtm_core.erasure erase-contact --workspace local "
        "--email dana.renner@forgeworks.example --name 'Dana Renner' --domain forgeworks.example"
    ),
    # PRD-090 VK-R5.10: write-only vault_rewrap is an operator command, never a brain run's.
    "vault_rewrap (module)": "uv run python -m backend.vault_rewrap --apply",
    # PRD-103 DG-R7: phone enrolment codes and the gate-signature policy are an operator's, every verb.
    "devices_admin (module)": (
        "uv run python -m backend.devices_admin set-policy "
        "--workspace 00000000-0000-0000-0000-000000001030 off"
    ),
    # PRD-105 AM-R12: the mandate policy (and its flip gate) is an operator's, every verb.
    "mandate_policy (module)": (
        "uv run python -m backend.mandate_policy set-policy "
        "--workspace 00000000-0000-0000-0000-000000001050 off"
    ),
    # PRD-104 OP-R3: the operator-profile cut-over (copy, freeze marker, reverse) is an operator's, every phase.
    "migrate_operator_profile (module)": (
        "uv run python -m scripts.migrate_operator_profile --dry-run --workspace-id "
        "00000000-0000-0000-0000-000000001040"
    ),
    # PRD-089 OP-R5: person token mint/run are operator-only; check stays allowed.
    "person_token mint": "uv run python -m gtm_core.person_token mint",
    "person_token run": "uv run python -m gtm_core.person_token run -- true",
}

#: The safe verbs of the same modules, and unrelated commands. Each stays allowed.
ALLOWED_CLIS: dict[str, str] = {
    "product_declare add": (
        "uv run python -m gtm_core.product_declare add --profile acme --slug gamma --name Gamma"
    ),
    "knowledge_staging stage": (
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
        "--topic claims.toml --from content/acme/material-intake/x.toml"
    ),
    "knowledge_staging list": "uv run python -m gtm_core.knowledge_staging list --profile acme",
    "knowledge_staging promote": (
        "uv run python -m gtm_core.knowledge_staging promote --profile acme --topic claims.toml"
    ),
    "suppression verify": "uv run python -m gtm_core.suppression verify --profile acme",
    "suppression merge": (
        "uv run python -m gtm_core.suppression merge --from a.csv --into b.csv --content-root c"
    ),
    "onboard_cli status": "uv run python -m agent.onboard_cli status",
    "onboard_cli render-stage": "uv run python -m agent.onboard_cli render-stage --draft /tmp/d",
    "onboard_cli promote": "uv run python -m agent.onboard_cli promote --draft-id d1",
    "onboard_cli set-email-tool": (
        "uv run python -m agent.onboard_cli set-email-tool --profile acme --provider instantly"
    ),
    "product_summary check": "uv run python -m gtm_core.product_summary check --profile acme",
    "style_override request": (
        "uv run python -m gtm_core.style_override request --profile acme --slug beta-remix "
        "--run-id r1 --plan-file plan.json --reference ref.mp4 --rights own --departures-json '{}'"
    ),
    "vault_status": "uv run python -m backend.vault_status --status",
    "person_token check": "uv run python -m gtm_core.person_token check",
    "an ordinary command": "ls content",
}


def _bash(command: str, **kwargs) -> str:
    return classify_tool("Bash", {"command": command}, **kwargs)


def _workspace_confinement(tmp_path):
    return Confinement.for_workspace("ws-fictional-1", tmp_path, profile_name="acme")


# ── the table ──────────────────────────────────────────────────────────────────────────────────


def test_the_table_names_the_prds_verbs():
    assert DESTRUCTIVE_COMMANDS["gtm_core.suppression"] >= {"fold"}
    assert DESTRUCTIVE_COMMANDS["gtm_core.product_declare"] >= {"remove", "edit"}
    assert DESTRUCTIVE_COMMANDS["gtm_core.knowledge_staging"] >= {"delete"}
    assert DESTRUCTIVE_COMMANDS["agent.onboard_cli"] >= {"delete-company"}
    assert "gtm_core.profile_delete" in DESTRUCTIVE_COMMANDS
    # it rewrites profiles/<p>/knowledge/product.md: a person's command, never a run's (the library
    # call under product_declare add/edit/remove is unaffected)
    assert DESTRUCTIVE_COMMANDS["gtm_core.product_summary"] == {"regenerate"}
    # D8 (GE-R12): any use of the erasure module, so a later verb (D11's replay) is covered too
    assert DESTRUCTIVE_COMMANDS["gtm_core.erasure"] == {"*"}


def test_every_listed_verb_has_a_planted_control_here():
    """A verb added to the table without a command line in this file would pass unproven."""
    covered = set()
    for command in DESTRUCTIVE_CLIS.values():
        words = command.split()
        mod_pos = words.index("-m") + 1
        module = words[mod_pos]
        after_mod = words[mod_pos + 1 :]
        covered.add(
            (module, next((v for v in DESTRUCTIVE_COMMANDS[module] if v in after_mod), "*"))
        )
    listed = {(m, v) for m, verbs in DESTRUCTIVE_COMMANDS.items() for v in verbs}
    assert listed <= covered, f"no planted control for {sorted(listed - covered)}"


# ── denied on every confinement ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(DESTRUCTIVE_CLIS))
def test_a_destructive_verb_is_denied_with_no_confinement(name):
    assert _bash(DESTRUCTIVE_CLIS[name]) == "deny", name


@pytest.mark.parametrize("name", sorted(DESTRUCTIVE_CLIS))
def test_a_destructive_verb_is_denied_in_a_hosted_workspace_run(name, tmp_path):
    confine = _workspace_confinement(tmp_path)
    assert _bash(DESTRUCTIVE_CLIS[name], confine=confine) == "deny", name


@pytest.mark.parametrize("pack", ["prospecting", "knowledge-refresh", "product-intake"])
def test_a_destructive_verb_is_denied_in_a_pack_run(pack):
    for name, command in DESTRUCTIVE_CLIS.items():
        assert _bash(command, pack=pack, product="gamma", profile="acme") == "deny", (pack, name)


def test_however_the_call_is_spelled():
    base = "gtm_core.knowledge_staging delete --profile acme --topic notes.md"
    for spelled in (
        f"python3 -m {base}",
        f"python -m {base}",
        f"/usr/bin/python3 -B -m {base}",
        f"uv run python3.13 -m {base}",
        f"uv run python -m{base}",
        f"echo ready && uv run python -m {base}",
        "uv run python -m gtm_core.knowledge_staging \\\n  delete --profile acme --topic a.md",
        f"FOO=1 uv run python -m {base}",
        'uv run python -m "gtm_core.knowledge_staging" delete --profile acme --topic a.md',
        "M=gtm_core.knowledge_staging; uv run python -m $M delete --profile acme --topic a.md",
        "uv run python -m gtm_core.knowledge_stag* delete --profile acme --topic a.md",
        f"env X=1 uv run python -m {base}",
        f"cd content && uv run python -m {base}",
    ):
        assert _bash(spelled) == "deny", spelled


# ── the controls: nothing else changes ────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(ALLOWED_CLIS))
def test_the_safe_verbs_of_the_same_modules_stay_allowed(name):
    assert _bash(ALLOWED_CLIS[name]) == "allow", name


def test_the_safe_verbs_stay_allowed_in_a_hosted_run_too(tmp_path):
    confine = _workspace_confinement(tmp_path)
    for name in ("knowledge_staging list", "onboard_cli status", "an ordinary command"):
        assert _bash(ALLOWED_CLIS[name], confine=confine) == "allow", name


def test_other_tools_are_untouched():
    assert classify_tool("Read", {"file_path": "notes/x.md"}) == "allow"
    assert classify_tool("Skill", {"skill": "learn"}) == "allow"


# ── the callback a run actually uses ──────────────────────────────────────────────────────────


def _decide(cb, command: str) -> object:
    return asyncio.run(cb("Bash", {"command": command}, None))


def test_the_headless_callback_denies_and_says_a_person_does_it():
    pytest.importorskip("claude_agent_sdk")
    for name, command in DESTRUCTIVE_CLIS.items():
        result = _decide(
            make_headless_can_use_tool(), command
        )  # fresh: the loop guard is per callback
        assert type(result).__name__ == "PermissionResultDeny", name
        assert permissions.DESTRUCTIVE_MESSAGE in result.message, name
    allowed = _decide(make_headless_can_use_tool(), ALLOWED_CLIS["knowledge_staging list"])
    assert type(allowed).__name__ == "PermissionResultAllow"


def test_the_denial_writes_a_denials_row(tmp_path):
    pytest.importorskip("claude_agent_sdk")
    import json

    from agent.denial_log import make_denial_sink

    cfg = SimpleNamespace(content_root=tmp_path / "content")
    cb = make_headless_can_use_tool(on_deny=make_denial_sink(cfg, "acme", "run:r1"))
    _decide(cb, DESTRUCTIVE_CLIS["onboard_cli delete-company"])
    rows = [
        json.loads(line)
        for line in (tmp_path / "content/acme/denials.jsonl").read_text().splitlines()
    ]
    assert len(rows) == 1 and rows[0]["decision"] == "deny"
    assert "delete-company" in rows[0]["detail"]
