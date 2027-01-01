"""A product-intake run stages knowledge and can never make it live — enforced in the tool layer.

The ``learn`` skill's stage-only mode asks the brain not to promote. This file proves the ask is not
what holds: the permission callback of a run whose pack is ``product-intake`` refuses every command
that writes ``profiles/`` (``permissions.PROMOTING_COMMANDS``), while the same commands stay allowed
in an interactive session and in every other pack, and staging stays allowed everywhere. The source
a product-intake run reads is untrusted (§R5), so a refusal here is what an instruction planted in
that source runs into.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import permissions
from agent.permissions import STAGE_ONLY_PACKS, classify_tool, make_headless_can_use_tool

REPO = Path(__file__).resolve().parents[2]
INTAKE = "product-intake"

# One concrete command per member of the closed set (permissions.PROMOTING_COMMANDS plus brandkit).
PROMOTING_CLIS = {
    "knowledge_staging promote": (
        "uv run python -m gtm_core.knowledge_staging promote --profile acme --product gamma "
        "--topic claims.toml"
    ),
    "knowledge_staging restore": (
        "uv run python -m gtm_core.knowledge_staging restore --profile acme --product gamma "
        "--topic claims.toml"
    ),
    "brand_intake promote": "uv run python -m gtm_core.brand_intake promote --profile acme",
    "hooks add-candidate": (
        "uv run python -m gtm_core.hooks --profile acme add-candidate --json '{}'"
    ),
    "hooks promote": (
        "uv run python -m gtm_core.hooks promote --profile acme --hook h1 --evidence e"
    ),
    "hooks promote-hooks-toml": "uv run python -m gtm_core.hooks promote-hooks-toml --profile acme",
    "hooks migrate": "uv run python -m gtm_core.hooks migrate --profile acme",
    "messaging angle promote": (
        "uv run python -m gtm_core.messaging angle promote --profile acme --id a1 "
        "--evidence 'sent=1 replies=1'"
    ),
    "messaging matrix": "uv run python -m gtm_core.messaging matrix --profile acme --product gamma",
    "voc registry apply": (
        "uv run python -m gtm_core.voc.registry --profile acme apply --proposals p.json --accept x"
    ),
    "knowledge_meta seed": "uv run python -m gtm_core.knowledge_meta seed --profile acme",
    "product_declare add": (
        "uv run python -m gtm_core.product_declare add --profile acme --slug gamma --name Gamma"
    ),
    "elements sync-brandkit": "uv run python -m gtm_core.elements sync-brandkit --profile acme",
    "onboard promote": "uv run python -m agent.onboard_cli promote --draft-id d1",
    "brandkit --set": (
        "uv run python -m gtm_core.brandkit --profile acme --set identity.x --value y"
    ),
}


def _bash(command: str, pack: str | None) -> str:
    return classify_tool("Bash", {"command": command}, pack=pack)


def test_promote_and_restore_are_denied_in_the_product_intake_run():
    for verb in ("promote", "restore"):
        command = (
            f"uv run python -m gtm_core.knowledge_staging {verb} --profile acme "
            "--product gamma --topic claims.toml"
        )
        assert _bash(command, INTAKE) == "deny", verb
    # However the call is spelled: another interpreter name, a path prefix, an attached -m, a
    # chain, a line continuation, an env prefix, or a module name the shell would still expand.
    for spelled in (
        "python3 -m gtm_core.knowledge_staging promote --profile acme --topic claims.toml",
        "uv run python3.13 -m gtm_core.knowledge_staging promote --profile acme --topic x.toml",
        "uv run python -mgtm_core.knowledge_staging promote --profile acme --topic claims.toml",
        "echo staged && uv run python -m gtm_core.knowledge_staging restore --profile acme "
        "--topic claims.toml",
        "uv run python -m gtm_core.knowledge_staging \\\n  promote --profile acme --topic a.toml",
        "FOO=1 uv run python -m gtm_core.knowledge_staging promote --profile acme --topic a.toml",
        'uv run python -m "gtm_core.knowledge_staging" promote --profile acme --topic a.toml',
        "M=gtm_core.knowledge_staging; uv run python -m $M promote --profile acme --topic a.toml",
        "uv run python -m gtm_core.knowledge_stag* promote --profile acme --topic a.toml",
    ):
        assert _bash(spelled, INTAKE) == "deny", spelled


def test_a_promoting_cli_is_denied_in_the_product_intake_run():
    # The set under test is the module's own, so a writer added to it is covered by this loop.
    assert set(permissions.PROMOTING_COMMANDS) >= {
        "gtm_core.knowledge_staging",
        "gtm_core.brand_intake",
        "gtm_core.hooks",
        "gtm_core.messaging",
        "gtm_core.voc.registry",
        "gtm_core.knowledge_meta",
        "gtm_core.product_declare",
        "gtm_core.elements",
        "agent.onboard_cli",
    }
    for name, command in PROMOTING_CLIS.items():
        assert _bash(command, INTAKE) == "deny", name
    # The abbreviation argparse accepts for --set is the same write.
    assert _bash("uv run python -m gtm_core.brandkit --profile a --se identity.x", INTAKE) == "deny"
    assert (
        _bash("uv run python -m gtm_core.brandkit --profile a --set=identity.x", INTAKE) == "deny"
    )


def test_staging_is_allowed_in_the_product_intake_run():
    for command in (
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
        "--topic claims.toml --from content/acme/material-intake/product-intake/gamma/claims.toml",
        "uv run python -m gtm_core.knowledge_staging diff --profile acme --product gamma "
        "--topic claims.toml",
        "uv run python -m gtm_core.knowledge_staging list --profile acme --product gamma",
        "uv run python -m gtm_core.messaging check --profile acme --product gamma",
        "uv run python -m gtm_core.resolve_knowledge role-vocabulary.toml --profile acme "
        "--product alpha",
    ):
        assert _intake(command) == "allow", command
    # The stage-only rule narrows Bash only: other tools are classified exactly as before.
    assert classify_tool("Read", {"file_path": "notes/x.md"}, pack=INTAKE) == "allow"
    assert classify_tool("Skill", {"skill": "learn"}, pack=INTAKE) == "allow"


def test_promote_is_still_allowed_for_other_packs_and_interactive_sessions():
    assert INTAKE in STAGE_ONLY_PACKS
    for pack in (None, "knowledge-refresh", "prospecting", "marketing", "product-intake-extra"):
        assert pack not in STAGE_ONLY_PACKS
        for name, command in PROMOTING_CLIS.items():
            if name == "product_declare add" and pack is not None:
                continue  # no pack run adds a product: test_no_pack_run_may_add_a_product
            assert _bash(command, pack) == "allow", (pack, name)
    # An interactive session passes no pack at all and its policy is the one it always had.
    assert (
        classify_tool("Bash", {"command": PROMOTING_CLIS["knowledge_staging promote"]}) == "allow"
    )


# ── the callback a run actually uses, and the row a refusal leaves ─────────────────────────────


def _decide(cb, command: str) -> object:
    return asyncio.run(cb("Bash", {"command": command}, None))


def test_the_denial_writes_a_denials_row(tmp_path):
    pytest.importorskip("claude_agent_sdk")
    from agent.denial_log import make_denial_sink

    cfg = SimpleNamespace(content_root=tmp_path / "content")
    cb = make_headless_can_use_tool(
        on_deny=make_denial_sink(cfg, "acme", "pipeline:learn"),
        pack=INTAKE,
        product="gamma",
        profile="acme",
    )
    promote = PROMOTING_CLIS["knowledge_staging promote"]
    result = _decide(cb, promote)
    assert type(result).__name__ == "PermissionResultDeny"
    assert permissions.STAGE_ONLY_MESSAGE in result.message  # the brain is told why, once
    staged = _decide(
        cb,
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
        "--topic claims.toml --from content/acme/material-intake/product-intake/gamma/claims.toml",
    )
    assert type(staged).__name__ == "PermissionResultAllow"

    rows = [
        json.loads(line)
        for line in (tmp_path / "content/acme/denials.jsonl").read_text().splitlines()
    ]
    assert len(rows) == 1  # the allowed stage is not an event
    assert rows[0]["tool"] == "Bash" and rows[0]["decision"] == "deny"
    assert rows[0]["outcome"] == "denied" and rows[0]["source"] == "pipeline:learn"
    assert "knowledge_staging promote" in rows[0]["detail"]


def test_the_same_callback_without_the_pack_allows_the_promote(tmp_path):
    pytest.importorskip("claude_agent_sdk")
    cb = make_headless_can_use_tool()
    result = _decide(cb, PROMOTING_CLIS["knowledge_staging promote"])
    assert type(result).__name__ == "PermissionResultAllow"


# ── the key reaches the callback: the pack executor names the pack ─────────────────────────────


def _stage_callback(monkeypatch, tmp_path, pack_name: str):
    """Run a real stage through ``make_executor_from_pack`` and keep the callback it built."""
    pytest.importorskip("claude_agent_sdk")
    from claude_agent_sdk import ResultMessage

    from agent import pipeline_executor as pe
    from agent.packs import make_executor_from_pack
    from gtm_core.packs.loader import load_pack_graph

    got: dict = {}

    def fake_options(*_a, **kw):
        got.update(kw)
        return object()

    async def fake_stream(*_a, **_k):
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
        )

    monkeypatch.setattr(pe, "build_agent_options", fake_options)
    monkeypatch.setattr(pe, "stream_brain_messages", fake_stream)
    graph = load_pack_graph(REPO / "packs" / "marketing" / "graphs" / "linkedin-post.toml")
    graph = dataclasses.replace(graph, pack=pack_name)
    cfg = SimpleNamespace(repo_root=REPO, content_root=tmp_path / "content")
    asyncio.run(make_executor_from_pack(cfg, "acme", graph)(graph.nodes[0].id, {}))
    return got["can_use_tool"]


def test_the_pack_executor_keys_the_denial_on_the_packs_own_name(monkeypatch, tmp_path):
    promote = PROMOTING_CLIS["knowledge_staging promote"]
    cb = _stage_callback(monkeypatch, tmp_path, INTAKE)
    assert type(_decide(cb, promote)).__name__ == "PermissionResultDeny"
    other = _stage_callback(monkeypatch, tmp_path, "marketing")
    assert type(_decide(other, promote)).__name__ == "PermissionResultAllow"


# ── the denial is an ALLOWLIST: a spelling nobody listed is refused too ───────────────────────────
#
# The first version matched the verb as a token of the command text, before the shell expanded it, so
# `$(echo promote)`, a variable, a brace list or the `__main__` module spelling walked past it. In a
# stage-only run Bash may now be only the few read-or-stage commands the skill uses, with no shell
# syntax at all, and staging is pinned to the run's own product.

PRODUCT = "gamma"
STAGE = (
    "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
    "--topic claims.toml --from content/acme/material-intake/product-intake/gamma/claims.toml"
)


def _intake(command: str, product: str | None = PRODUCT, profile: str | None = "acme") -> str:
    return classify_tool(
        "Bash", {"command": command}, pack=INTAKE, product=product, profile=profile
    )


BYPASSES = {
    "command substitution": (
        "uv run python -m gtm_core.knowledge_staging $(echo promote) --profile acme --product gamma "
        "--topic claims.toml"
    ),
    "backtick substitution": (
        "uv run python -m gtm_core.knowledge_staging `echo promote` --profile acme --product gamma"
    ),
    "variable": "V=promote; uv run python -m gtm_core.knowledge_staging $V --profile acme",
    "variable with no semicolon": (
        "uv run python -m gtm_core.knowledge_staging $V --profile acme --product gamma"
    ),
    "brace list": "uv run python -m gtm_core.knowledge_staging {promote,x} --profile acme",
    "ansi-c quoting": "uv run python -m gtm_core.knowledge_staging $'promote' --profile acme",
    "main module, messaging": (
        "uv run python -m gtm_core.messaging.__main__ angle promote --profile acme --id a1"
    ),
    "main module, elements": (
        "uv run python -m gtm_core.elements.__main__ sync-brandkit --profile acme"
    ),
    "main module, staging": (
        "uv run python -m gtm_core.knowledge_staging.__main__ promote --profile acme --product gamma"
    ),
    "glob in the verb": "uv run python -m gtm_core.knowledge_staging prom* --profile acme",
    "chained": f"{STAGE} && uv run python -m gtm_core.knowledge_staging promote --profile acme",
    "piped": f"{STAGE} | sh",
    "python -c": "uv run python -c 'import gtm_core.knowledge_staging as k; k.promote()'",
    "plain python script": "uv run python scripts/promote_everything.py",
    "an unlisted module": "uv run python -m gtm_core.hooks list --profile acme",
    "an unlisted verb of a listed module": (
        "uv run python -m gtm_core.knowledge_staging snapshot --profile acme --product gamma"
    ),
    "shell, not python": "sh -c 'cp x profiles/acme/knowledge/claims.toml'",
    "cp into profiles": "cp /tmp/c.toml profiles/acme/products/gamma/claims.toml",
    "redirect into profiles": "echo x > profiles/acme/products/gamma/claims.toml",
}


@pytest.mark.parametrize("name", sorted(BYPASSES))
def test_a_spelling_nobody_listed_is_denied(name):
    assert _intake(BYPASSES[name]) == "deny", name


def test_the_commands_the_skill_uses_are_allowed():
    for command in (
        STAGE,
        "uv run python -m gtm_core.knowledge_staging list --profile acme --product gamma",
        "uv run python -m gtm_core.knowledge_staging path --profile acme --product gamma "
        "--topic claims.toml",
        "uv run python -m gtm_core.knowledge_staging diff --profile acme --product gamma "
        "--topic claims.toml",
        "uv run python -m gtm_core.messaging check --profile acme --product gamma",
        "uv run python -m gtm_core.resolve_knowledge claims.toml --profile acme --product gamma",
        "python -m gtm_core.knowledge_staging stage --profile acme --product=gamma "
        "--topic proof.toml --from content/acme/material-intake/product-intake/gamma/proof.toml",
    ):
        assert _intake(command) != "deny", command


def test_staging_is_pinned_to_the_runs_own_product():
    other = STAGE.replace("--product gamma", "--product delta")
    assert _intake(other) == "deny"  # another product's folder
    no_product = STAGE.replace(" --product gamma", "")
    assert _intake(no_product) == "deny"  # a bare topic would stage the company-wide file
    company = STAGE.replace("--product gamma", "--product alpha")
    assert _intake(company) == "deny"


def test_staging_without_a_known_run_product_fails_closed():
    assert _intake(STAGE, product=None) == "deny"


def test_a_file_write_into_profiles_is_denied_in_a_stage_only_run():
    for path in (
        "profiles/acme/products/gamma/claims.toml",
        "/work/repo/profiles/acme/knowledge/voice.md",
        "content/../profiles/acme/PROFILE.md",
        "./profiles/acme/x",
        "./Profiles/acme/x.md",
        "/w/PROFILES/x",
    ):
        for tool in ("Write", "Edit", "MultiEdit"):
            decision = classify_tool(tool, {"file_path": path}, pack=INTAKE, product=PRODUCT)
            assert decision == "deny", (tool, path)


def test_a_file_write_outside_the_intake_folder_is_denied_even_away_from_profiles():
    """An allowlist, not a blocklist: a write into the repo (``gtm_core/``) is code a later allowed
    ``python -m`` would import, so only ``content/<profile>/material-intake/`` is writable."""
    for path in ("/tmp/claims.candidate.toml", "gtm_core/knowledge_staging.py", "agent/x.py"):
        decision = classify_tool(
            "Write", {"file_path": path}, pack=INTAKE, product=PRODUCT, profile="acme"
        )
        assert decision == "deny", path


def test_other_packs_and_interactive_sessions_keep_every_command():
    for pack in (None, "prospecting", "knowledge-refresh"):
        for command in BYPASSES.values():
            assert classify_tool("Bash", {"command": command}, pack=pack, product=PRODUCT) == (
                classify_tool("Bash", {"command": command})
            ), (pack, command)


def test_a_stage_only_pack_cannot_also_run_under_a_capture_gate():
    """The gate path builds its own permission callback, which would not carry this denial."""
    import pytest as _pytest

    from agent import pipeline_executor

    with _pytest.raises(ValueError, match="stage-only"):
        asyncio.run(
            pipeline_executor.execute_stage(
                None, "acme", "intake", {"run_id": "r"}, capture_gate=object(), pack_name=INTAKE
            )
        )


def test_commands_the_skill_does_not_use_are_denied_even_when_harmless():
    """Bash is an allowlist: a read that looks harmless is still not on it, so a new writer or a
    clever spelling is closed by default rather than missed by a list of known-bad verbs."""
    for command in (
        "uv run python -m gtm_core.hooks list --profile acme",
        "uv run python -m gtm_core.brandkit --profile acme --key palette.primary",
        "grep -m 3 claim notes.md",
        "git log -m --oneline",
        "ls content",
    ):
        assert _intake(command) == "deny", command


# ── the second review: the REST of the line is allowlisted too, option by option ────────────────────

OK_FROM = "content/acme/material-intake/product-intake/gamma/claims.toml"
BASE = (
    "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
    f"--topic claims.toml --from {OK_FROM}"
)

OPTION_BYPASSES = {
    "a comment hides the pin from the shell but not from the checker": (
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --topic x.md "
        f"--from {OK_FROM} # --product gamma"
    ),
    "another tenant's profile": BASE.replace("--profile acme", "--profile other-tenant"),
    "no profile at all": BASE.replace("--profile acme ", ""),
    "a content root of the caller's choosing": BASE + " --content-root /srv/repo/profiles",
    "a profiles root of the caller's choosing": BASE + " --profiles-root /tmp/zz",
    "a repeated profile": BASE + " --profile other-tenant",
    "a profile abbreviation": BASE.replace("--profile acme", "--prof acme"),
    "an unlisted option": BASE + " --force",
    "a file outside the run's intake folder": BASE.replace(OK_FROM, ".env"),
    "an absolute candidate path": BASE.replace(OK_FROM, "/etc/passwd"),
    "a traversing candidate path": BASE.replace(
        OK_FROM, "content/acme/material-intake/../../../.env"
    ),
    "another tenant's intake folder": BASE.replace("content/acme/", "content/other-tenant/"),
    "a positional on a verb that takes none": BASE + " claims.toml",
    "a topic that is an option": BASE.replace("--topic claims.toml", "--topic --force"),
    "a relative python": BASE.replace("python -m", "./python -m"),
    "a path to python": BASE.replace("python -m", "x/python3.12 -m"),
    "messaging check with a csv": (
        "uv run python -m gtm_core.messaging check --profile acme --product gamma --csv /etc/passwd"
    ),
    "messaging resolve": (
        "uv run python -m gtm_core.messaging resolve --profile acme --product gamma"
    ),
    "resolve_knowledge for another profile": (
        "uv run python -m gtm_core.resolve_knowledge role-vocabulary.toml --profile other-tenant"
    ),
    "resolve_knowledge with an overlay": (
        "uv run python -m gtm_core.resolve_knowledge role-vocabulary.toml --profile acme "
        "--overlay exp1"
    ),
    "resolve_knowledge with a traversing name": (
        "uv run python -m gtm_core.resolve_knowledge ../../etc/passwd --profile acme"
    ),
}


@pytest.mark.parametrize("name", sorted(OPTION_BYPASSES))
def test_an_option_nobody_listed_is_denied(name):
    assert _intake(OPTION_BYPASSES[name]) == "deny", name


def test_the_profile_is_pinned_to_the_runs_own():
    assert _intake(BASE) == "allow"
    assert _intake(BASE, profile="other-tenant") == "deny"
    assert _intake(BASE, profile=None) == "deny"  # an unknown run profile fails closed


# ── the third review: other tools that carry a shell command, and writes into staging itself ─────────


def test_a_tool_that_runs_a_shell_command_is_held_to_the_same_allowlist():
    """`Monitor` is always allowed in a normal run and takes a `command`; the rule must not look only
    at a tool called Bash."""
    promote = PROMOTING_CLIS["knowledge_staging promote"]
    for tool in ("Monitor", "Bash", "SomeFutureShellTool"):
        decision = classify_tool(
            tool, {"command": promote}, pack=INTAKE, product=PRODUCT, profile="acme"
        )
        assert decision == "deny", tool
    allowed = classify_tool(
        "Monitor", {"command": BASE}, pack=INTAKE, product=PRODUCT, profile="acme"
    )
    assert allowed != "deny"  # the same allowlist, not a blanket ban


@pytest.mark.parametrize(
    "path",
    [
        "content/acme/knowledge-staging/products/other/claims.toml",
        "content/acme/knowledge-staging/knowledge/company.md",
        "content/acme/.snapshots/knowledge/x.md",
        "/data/workspaces/w1/content/acme/Knowledge-Staging/products/gamma/claims.toml",
        "content/acme/../acme/.SNAPSHOTS/x",
    ],
)
def test_a_direct_write_into_staging_or_snapshots_is_denied(path):
    """Staging happens through the CLI, which pins the product and refuses company-wide files; a
    direct Write would skip all of that (and a planted snapshot is a `restore` source)."""
    for tool in ("Write", "Edit", "MultiEdit"):
        decision = classify_tool(
            tool, {"file_path": path}, pack=INTAKE, product=PRODUCT, profile="acme"
        )
        assert decision == "deny", (tool, path)


def test_the_candidate_folder_stays_writable():
    path = "content/acme/material-intake/product-intake/gamma/claims.toml"
    decision = classify_tool(
        "Write", {"file_path": path}, pack=INTAKE, product=PRODUCT, profile="acme"
    )
    assert decision != "deny"


@pytest.mark.parametrize(
    "topic",
    ["hook-matrix.md", "notes.md", "a/b/notes.md", "products/delta/claims.toml", "claims.toml.bak"],
)
def test_staging_is_limited_to_the_five_source_files(topic):
    """The derived matrix and any other name are not the build run's to stage: a forged matrix would
    carry the generated banner, and an odd topic stages a file nothing reads."""
    command = STAGE.replace("--topic claims.toml", f"--topic {topic}").replace(
        "content/acme/material-intake/product-intake/gamma/claims.toml",
        "content/acme/material-intake/product-intake/gamma/notes.md",
    )
    assert _intake(command) == "deny", topic
    path_verb = (
        "uv run python -m gtm_core.knowledge_staging path --profile acme --product gamma "
        f"--topic {topic}"
    )
    assert _intake(path_verb) == "deny", topic


@pytest.mark.parametrize(
    "topic",
    ["claims.toml", "proof.toml", "angles.toml", "premise-vocab.toml", "web-sweep.toml"],
)
def test_each_of_the_five_source_files_can_be_staged(topic):
    command = (
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --product gamma "
        f"--topic {topic} --from content/acme/material-intake/product-intake/gamma/{topic}"
    )
    assert _intake(command) != "deny", topic


DECLARE = "uv run python -m gtm_core.product_declare add --profile acme --slug gamma --name Gamma"


@pytest.mark.parametrize("pack", ["prospecting", "knowledge-refresh", "marketing", INTAKE])
def test_no_pack_run_may_add_a_product(pack):
    """Adding a product is the owner's act (the API route or their own CLI). A run reads untrusted
    material (§R5); it must not be able to declare one, whatever pack it is."""
    assert _bash(DECLARE, pack) == "deny", pack


def test_an_interactive_session_may_still_add_a_product():
    assert classify_tool("Bash", {"command": DECLARE}) == "allow"
