"""E-2 verification: the pack graph/inputs loader (gtm_core.packs.loader) is fail-closed
— one test per named rejection rule — plus a golden-equivalence test proving the first
real pack graph
(packs/marketing/graphs/linkedin-post.toml) drives the engine identically to the
hardcoded news pipeline it replaces, and readiness-check tests for the two-class
inputs system (§5).
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest

from agent.packs import load_engine_graph, make_executor_from_pack
from agent.pipeline import DEFAULT_GRAPH, STAGES, PipelineRunner, StageOutcome
from agent.pipeline_executor import _STAGE_ROLES, STAGE_PROMPTS
from agent.readiness import GREEN, RED, YELLOW, check_readiness
from gtm_core.packs.loader import (
    PackInputKnowledge,
    PackInputs,
    PackInputSetting,
    PackValidationError,
    load_pack_graph,
    load_pack_inputs,
    validate_context_variants,
)

REPO = Path(__file__).resolve().parents[2]
PROFILE = "example"

_GRAPH_HEADER = 'pack = "p"\nvariant = "v"\n'


@pytest.fixture()
def cfg(tmp_path):
    """Local twin of tests/agent/conftest.py's ``cfg`` fixture — that conftest's scope
    doesn't reach tests/contracts/. Same shape: real profiles/ tree, throwaway content_root."""
    import dataclasses

    from agent.config import Config

    base = Config.from_env(repo_root=REPO)
    return dataclasses.replace(base, content_root=tmp_path / "content")


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content)
    return path


# ── load_pack_graph: one test per rejection rule ──────────────────────────────


def test_rejects_missing_header(tmp_path):
    path = _write(tmp_path, "g.toml", '[[nodes]]\nid = "a"\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "missing_header"


def test_rejects_empty_graph(tmp_path):
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER)
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "empty_graph"


def test_rejects_node_missing_id(tmp_path):
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nmodel_role = "brain_plan"\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "missing_id"


def test_rejects_duplicate_node_ids(tmp_path):
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER + '[[nodes]]\nid = "a"\n\n[[nodes]]\nid = "a"\n',
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "duplicate_node"


def test_rejects_dangling_dependency(tmp_path):
    path = _write(
        tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\ndepends_on = ["ghost"]\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "dangling_dependency"


def test_rejects_cycle(tmp_path):
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER
        + '[[nodes]]\nid = "a"\ndepends_on = ["b"]\n\n[[nodes]]\nid = "b"\ndepends_on = ["a"]\n',
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "cycle"


def test_rejects_unknown_model_role(tmp_path):
    path = _write(
        tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\nmodel_role = "not_a_real_role"\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unknown_model_role"


def test_rejects_unknown_skill(tmp_path):
    path = _write(
        tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\nskill = "not-a-skill"\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unknown_skill"


@pytest.mark.parametrize(
    "field_toml",
    [
        'revisable_from = ["a"]\nmax_visits = 3\n',  # bounded — still refused
        'revisable_from = ["a"]\n',  # unbounded
        "max_visits = 3\n",  # the bound alone, with nothing to bound
    ],
    ids=["bounded", "unbounded", "max_visits_alone"],
)
def test_rejects_any_revision_declaration(tmp_path, field_toml):
    """The engine has no revision-loop semantics, so NO declaration is accepted.

    Previously the loader accepted a *bounded* back-edge and rejected only an unbounded one
    (rule ``unbounded_revision``). But ``agent/packs.py:pack_graph_to_engine_graph`` drops
    both fields and ``agent/graph.py:Node`` has nowhere to put them, so an accepted
    declaration validated and then silently did nothing — the inert-component failure mode.
    Bounded is refused alongside unbounded precisely because bounded was the shape that
    used to pass.
    """
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\n' + field_toml)
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unsupported_revision"


def test_node_without_revision_fields_is_allowed(tmp_path):
    """Positive control for the rule above — a plain node still loads."""
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\n')
    assert load_pack_graph(path).ids == ("a",)


def test_rejects_unsafe_gate(tmp_path):
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER + '[[nodes]]\nid = "a"\ngate = true\nexternal_effect = "send_email"\n',
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unsafe_gate"


def test_gate_with_publish_effect_is_allowed(tmp_path):
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER + '[[nodes]]\nid = "a"\ngate = true\nexternal_effect = "publish"\n',
    )
    graph = load_pack_graph(path)
    assert graph.node("a").gate is True


def test_rejects_external_effect_on_non_gated_node(tmp_path):
    """gate=false ⇒ side-effect-free must be enforced, not aspirational (A1 loader rule)."""
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER + '[[nodes]]\nid = "a"\nexternal_effect = "publish"\n',
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unsafe_external_effect"


def test_effect_free_non_gated_node_is_allowed(tmp_path):
    """Positive control for unsafe_external_effect — the ordinary node still loads."""
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\n')
    graph = load_pack_graph(path)
    assert graph.node("a").external_effect is None


# ── outputs: the files a node must leave behind (client issue #415) ─────────


def test_a_node_may_declare_the_files_it_must_write(tmp_path):
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER
        + '[[nodes]]\nid = "a"\noutputs = ["prospects/latest.json", "prospects/run_summary.json"]\n',
    )
    graph = load_pack_graph(path)
    assert graph.node("a").outputs == ("prospects/latest.json", "prospects/run_summary.json")


def test_a_node_without_outputs_declares_none(tmp_path):
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\n')
    assert load_pack_graph(path).node("a").outputs == ()


@pytest.mark.parametrize(
    "bad",
    [
        'outputs = "x"',
        'outputs = ["../x"]',
        'outputs = ["prospects/../../x"]',
        'outputs = ["/etc/x"]',
        'outputs = ["~/x"]',
        'outputs = [""]',
        "outputs = [1]",
    ],
)
def test_an_output_must_be_a_relative_path_inside_the_content_tree(tmp_path, bad):
    path = _write(tmp_path, "g.toml", _GRAPH_HEADER + f'[[nodes]]\nid = "a"\n{bad}\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "invalid_outputs"


def test_the_prospect_step_must_save_its_ledger_and_its_run_summary():
    """The prospecting pack's contract (client issue #415): the prospect node fails unless it
    leaves `latest.json` and `run_summary.json`, and its prompt tells it how to write the latter."""
    graph = load_pack_graph(REPO / "packs" / "prospecting" / "graphs" / "prospect-outreach.toml")
    prospect = graph.node("prospect")
    assert prospect.outputs == ("prospects/latest.json", "prospects/run_summary.json")
    assert "python -m gtm_core.run_summary --profile <active> [--product <slug>]" in prospect.prompt
    assert "--run-id" in prospect.prompt and "--save" in prospect.prompt
    # Every flag the prompt tells the brain to pass must exist on the command it names: a flag the
    # CLI rejects exits 2 after the spend and the node then fails `outputs_missing`.
    import re
    import subprocess
    import sys

    help_text = subprocess.run(
        [sys.executable, "-m", "gtm_core.run_summary", "--help"],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO,
    ).stdout
    invoked = prospect.prompt.split("gtm_core.run_summary", 1)[1]
    for flag in set(re.findall(r"--[a-z][a-z-]+", invoked)):
        assert flag in help_text, (
            f"the prompt passes {flag}, which gtm_core.run_summary does not accept"
        )
    assert graph.node("quality").outputs == ("prospects/evals/lanes-state.jsonl",)


# ── API-layer header annotations (title / description / min_entitlement) ──────


def test_header_annotations_load_and_default_to_none(tmp_path):
    annotated = _write(
        tmp_path,
        "annotated.toml",
        'pack = "p"\nvariant = "v"\ntitle = "Display Title"\n'
        'description = "One paragraph."\nmin_entitlement = "pro"\n[[nodes]]\nid = "a"\n',
    )
    graph = load_pack_graph(annotated)
    assert (graph.title, graph.description, graph.min_entitlement) == (
        "Display Title",
        "One paragraph.",
        "pro",
    )
    bare = _write(tmp_path, "bare.toml", _GRAPH_HEADER + '[[nodes]]\nid = "a"\n')
    plain = load_pack_graph(bare)
    assert (plain.title, plain.description, plain.min_entitlement) == (None, None, None)


def test_rejects_unknown_min_entitlement(tmp_path):
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER + 'min_entitlement = "platinum"\n[[nodes]]\nid = "a"\n',
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unknown_entitlement"


def test_rejects_none_as_min_entitlement(tmp_path):
    """'none' is the resolver's un-synced sentinel, never an authorable tier."""
    path = _write(
        tmp_path,
        "g.toml",
        _GRAPH_HEADER + 'min_entitlement = "none"\n[[nodes]]\nid = "a"\n',
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(path)
    assert exc.value.rule == "unknown_entitlement"


# ── load_pack_inputs: one test per rejection rule ─────────────────────────────


def test_inputs_missing_file_is_no_inputs(tmp_path):
    """No inputs.toml = a declared-no-inputs pack (prospecting, solution-architecture)."""
    inputs = load_pack_inputs(tmp_path / "does-not-exist" / "inputs.toml")
    assert inputs.settings == () and inputs.knowledge == ()


def test_inputs_rejects_missing_key(tmp_path):
    path = _write(tmp_path, "i.toml", '[[settings]]\nsource = "ask"\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_inputs(path)
    assert exc.value.rule == "missing_key"


def test_inputs_rejects_unknown_source(tmp_path):
    path = _write(tmp_path, "i.toml", '[[settings]]\nkey = "brand"\nsource = "telepathy"\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_inputs(path)
    assert exc.value.rule == "unknown_source"


def test_inputs_rejects_missing_topic(tmp_path):
    path = _write(tmp_path, "i.toml", "[[knowledge]]\nrequired = true\n")
    with pytest.raises(PackValidationError) as exc:
        load_pack_inputs(path)
    assert exc.value.rule == "missing_topic"


def test_inputs_rejects_unknown_freshness(tmp_path):
    path = _write(tmp_path, "i.toml", '[[knowledge]]\ntopic = "voice"\nfreshness = "stale-ish"\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_inputs(path)
    assert exc.value.rule == "unknown_freshness"


# ── [[context]] variants: a slot is declared per variant, and only on all-brain_plan variants ──
#
# Context text is appended to EVERY node's prompt of the variant it is declared on, so a declaration
# promises each receiving node may see customer data. A brain_radar node may run on a worker model.


def _context_pack(tmp_path: Path, graphs: dict[str, str], inputs: str) -> tuple[Path, PackInputs]:
    """A throwaway ``packs/p/`` with the given ``graphs/<stem>.toml`` files and ``inputs.toml``."""
    pack_dir = tmp_path / "packs" / "p"
    (pack_dir / "graphs").mkdir(parents=True)
    for stem, body in graphs.items():
        (pack_dir / "graphs" / f"{stem}.toml").write_text(body)
    (pack_dir / "inputs.toml").write_text(inputs)
    return pack_dir, load_pack_inputs(pack_dir / "inputs.toml")


def _graph(variant: str, *roles: str) -> str:
    nodes = "".join(
        f'[[nodes]]\nid = "n{i}"\nmodel_role = "{role}"\n' for i, role in enumerate(roles)
    )
    return f'pack = "p"\nvariant = "{variant}"\n{nodes}'


def _context_toml(*variants: str) -> str:
    listed = ", ".join(f'"{v}"' for v in variants)
    return f'[[context]]\nname = "notes"\nmax_bytes = 100\nvariants = [{listed}]\n'


def test_context_without_variants_refuses(tmp_path):
    for body in (
        '[[context]]\nname = "notes"\n',  # absent
        '[[context]]\nname = "notes"\nvariants = []\n',  # empty
        '[[context]]\nname = "notes"\nvariants = "v"\n',  # not a list
    ):
        path = _write(tmp_path, "i.toml", body)
        with pytest.raises(PackValidationError) as exc:
            load_pack_inputs(path)
        assert exc.value.rule == "missing_context_variants", body


@pytest.mark.parametrize("bad", ["[1]", '["../x"]', '["a/b"]', '[""]'])
def test_context_with_an_unsafe_variant_entry_refuses(tmp_path, bad):
    path = _write(tmp_path, "i.toml", f'[[context]]\nname = "notes"\nvariants = {bad}\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_inputs(path)
    assert exc.value.rule == "invalid_context_variant"


def test_context_naming_unknown_variant_refuses(tmp_path):
    pack_dir, inputs = _context_pack(
        tmp_path, {"v": _graph("v", "brain_plan")}, _context_toml("no-such-variant")
    )
    with pytest.raises(PackValidationError) as exc:
        validate_context_variants(pack_dir, inputs)
    assert exc.value.rule == "unknown_context_variant"
    assert "no-such-variant" in str(exc.value)


def test_context_on_variant_with_brain_radar_node_refuses(tmp_path):
    pack_dir, inputs = _context_pack(
        tmp_path, {"v": _graph("v", "brain_plan", "brain_radar")}, _context_toml("v")
    )
    with pytest.raises(PackValidationError) as exc:
        validate_context_variants(pack_dir, inputs)
    assert exc.value.rule == "context_on_non_brain_plan_variant"
    assert "n1" in str(exc.value) and "brain_radar" in str(exc.value)


def test_context_on_all_brain_plan_variant_loads(tmp_path):
    """The radar variant exists beside it and is simply not named: the declaration is per variant."""
    pack_dir, inputs = _context_pack(
        tmp_path,
        {"v": _graph("v", "brain_plan", "brain_plan"), "w": _graph("w", "brain_radar")},
        _context_toml("v"),
    )
    validate_context_variants(pack_dir, inputs)
    assert [c.name for c in inputs.context_for("v")] == ["notes"]
    assert inputs.context_for("w") == ()


def _shipped_packs_with_inputs() -> list[Path]:
    return sorted(p.parent for p in (REPO / "packs").glob("*/inputs.toml"))


@pytest.mark.parametrize("pack_dir", _shipped_packs_with_inputs(), ids=lambda p: p.name)
def test_every_shipped_context_variant_is_all_brain_plan(pack_dir):
    inputs = load_pack_inputs(pack_dir / "inputs.toml")
    validate_context_variants(pack_dir, inputs)
    for decl in inputs.context:
        for variant in decl.variants:
            if decl.name == "signal_brief":
                continue  # PRD 2026-10-31 §2.1: non-PII market signals permitted on content variants
            graph = load_pack_graph(pack_dir / "graphs" / f"{variant}.toml")
            assert {n.model_role for n in graph.nodes} == {"brain_plan"}, (pack_dir.name, variant)


# ── golden equivalence: linkedin-post.toml vs. the hardcoded DEFAULT_GRAPH ────


LINKEDIN_POST = REPO / "packs" / "marketing" / "graphs" / "linkedin-post.toml"


def test_pack_prompts_and_roles_exactly_match_hardcoded_pipeline():
    """If pipeline_executor.execute_stage were driven by this pack's node metadata
    instead of the hardcoded STAGE_PROMPTS/_STAGE_ROLES, every SDK call parameter
    (prompt text, model role) would be byte-identical — proving the TOML is a
    faithful data-ization of today's pipeline, not just structurally similar."""
    pack, _ = load_engine_graph(LINKEDIN_POST)
    prompts = {n.id: n.prompt for n in pack.nodes}
    roles = {n.id: n.model_role for n in pack.nodes}

    assert prompts == STAGE_PROMPTS
    assert roles == _STAGE_ROLES


def test_pack_graph_shape_matches_default_graph():
    pack, engine_graph = load_engine_graph(LINKEDIN_POST)
    assert engine_graph.ids == DEFAULT_GRAPH.ids == STAGES
    for name in STAGES:
        assert engine_graph.node(name).depends_on == DEFAULT_GRAPH.node(name).depends_on


def test_pack_driven_runner_matches_default_graph_runner_trajectory(cfg):
    """End-to-end: run the SAME fake executor through (a) DEFAULT_GRAPH and (b) the
    pack-loaded engine graph, and assert an identical stage sequence + manifest."""
    _, pack_engine_graph = load_engine_graph(LINKEDIN_POST)

    ran_default: list[str] = []
    ran_pack: list[str] = []

    def _fake_executor(recorder):
        async def _run(stage, manifest):
            recorder.append(stage)
            return StageOutcome(status="ok")

        return _run

    runner_default = PipelineRunner(cfg, PROFILE, graph=DEFAULT_GRAPH)
    runner_pack = PipelineRunner(cfg, "example-pack-twin", graph=pack_engine_graph)

    m1 = asyncio.run(runner_default.run("r-default", "cron", _fake_executor(ran_default)))
    m2 = asyncio.run(runner_pack.run("r-pack", "cron", _fake_executor(ran_pack)))

    assert ran_default == ran_pack == list(STAGES)
    assert [s["status"] for s in m1["stages"]] == [s["status"] for s in m2["stages"]]


def test_make_executor_from_pack_builds_a_working_executor(cfg, monkeypatch):
    """make_executor_from_pack must actually route through execute_stage with the
    pack's prompts/roles — not just structurally resemble a StageExecutor."""
    pack, engine_graph = load_engine_graph(LINKEDIN_POST)

    seen_prompts = {}
    seen_roles = {}

    async def _fake_execute_stage(
        cfg_arg,
        profile,
        stage_name,
        manifest,
        prompts: dict[str, str] | None = None,
        stage_roles: dict[str, str] | None = None,
        **_kw,
    ):
        assert prompts is not None and stage_roles is not None
        seen_prompts[stage_name] = prompts.get(stage_name)
        seen_roles[stage_name] = stage_roles.get(stage_name)
        return StageOutcome(status="ok")

    monkeypatch.setattr("agent.packs.execute_stage", _fake_execute_stage)
    executor = make_executor_from_pack(cfg, PROFILE, pack)

    runner = PipelineRunner(cfg, "example-pack-exec-twin", graph=engine_graph)
    asyncio.run(runner.run("r-exec", "cron", executor))

    assert seen_prompts == STAGE_PROMPTS
    assert seen_roles == _STAGE_ROLES


# ── readiness check ────────────────────────────────────────────────────────────


def _write_profile(root: Path, name: str, profile_md: str, knowledge: dict[str, str]) -> None:
    pdir = root / name
    (pdir / "knowledge").mkdir(parents=True)
    (pdir / "PROFILE.md").write_text(profile_md)
    for topic, content in knowledge.items():
        (pdir / "knowledge" / f"{topic}.md").write_text(content)


def test_readiness_blocks_on_missing_required_setting(tmp_path):
    _write_profile(tmp_path, "acme", "company: Acme\n", {})
    inputs = PackInputs(settings=(PackInputSetting(key="brand_name", source="ask", required=True),))
    report = check_readiness(tmp_path, "acme", inputs)
    assert report.blocked
    assert report.items[0].status == RED


def test_readiness_blocks_on_missing_required_knowledge(tmp_path):
    _write_profile(tmp_path, "acme", "brand_name: Acme\n", {})
    inputs = PackInputs(
        knowledge=(PackInputKnowledge(topic="voice", required=True, freshness="evergreen"),)
    )
    report = check_readiness(tmp_path, "acme", inputs)
    assert report.blocked


def test_readiness_degrades_but_does_not_block_on_missing_optional_knowledge(tmp_path):
    _write_profile(tmp_path, "acme", "brand_name: Acme\n", {})
    inputs = PackInputs(
        knowledge=(PackInputKnowledge(topic="case-studies", required=False, freshness="evergreen"),)
    )
    report = check_readiness(tmp_path, "acme", inputs)
    assert not report.blocked
    assert report.degraded


def test_readiness_green_when_everything_present_and_fresh(tmp_path):
    _write_profile(tmp_path, "acme", "brand_name: Acme\n", {"voice": "we sound like this"})
    inputs = PackInputs(
        settings=(PackInputSetting(key="brand_name", source="ask", required=True),),
        knowledge=(PackInputKnowledge(topic="voice", required=True, freshness="evergreen"),),
    )
    report = check_readiness(tmp_path, "acme", inputs)
    assert not report.blocked and not report.degraded
    assert all(i.status == GREEN for i in report.items)


def test_readiness_yellow_on_stale_90d_topic(tmp_path):
    _write_profile(tmp_path, "acme", "brand_name: Acme\n", {"company": "old facts"})
    company_path = tmp_path / "acme" / "knowledge" / "company.md"
    stale_mtime = time.time() - (200 * 86400)  # 200 days old
    os.utime(company_path, (stale_mtime, stale_mtime))

    inputs = PackInputs(
        knowledge=(PackInputKnowledge(topic="company", required=True, freshness="90d"),)
    )
    report = check_readiness(tmp_path, "acme", inputs)
    assert not report.blocked  # present, just stale — degrade, don't block
    assert report.degraded
    assert report.items[0].status == YELLOW


SHORT_FORM_VIDEO = REPO / "packs" / "video" / "graphs" / "short-form-video.toml"


def test_short_form_video_graph_loads_with_storyboard_gate():
    pack, engine_graph = load_engine_graph(SHORT_FORM_VIDEO)
    assert pack.variant == "short-form-video"
    assert pack.node("storyboard").skill == "video-storyboard"
    assert pack.node("storyboard").gate is True
    assert engine_graph.node("render-vertical").depends_on == ("storyboard",)
    assert engine_graph.node("render-feed").depends_on == ("storyboard",)


def test_node_mcp_servers_validation(tmp_path):
    # Valid mcp_servers
    valid_toml = tmp_path / "valid.toml"
    valid_toml.write_text(
        'pack = "p"\nvariant = "v"\n[[nodes]]\nid = "stage1"\nprompt = "hi"\nmcp_servers = ["rocketreach", "apollo"]\n'
    )
    g = load_pack_graph(valid_toml)
    assert g.node("stage1").mcp_servers == ("rocketreach", "apollo")

    # Unknown server
    invalid_toml = tmp_path / "invalid.toml"
    invalid_toml.write_text(
        'pack = "p"\nvariant = "v"\n[[nodes]]\nid = "stage1"\nprompt = "hi"\nmcp_servers = ["nonexistent_server"]\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_graph(invalid_toml)
    assert exc.value.rule == "unknown_mcp_server"

    # Invalid type
    invalid_type = tmp_path / "invalid_type.toml"
    invalid_type.write_text(
        'pack = "p"\nvariant = "v"\n[[nodes]]\nid = "stage1"\nprompt = "hi"\nmcp_servers = "not_a_list"\n'
    )
    with pytest.raises(PackValidationError) as exc2:
        load_pack_graph(invalid_type)
    assert exc2.value.rule == "invalid_mcp_servers"


def test_valid_mcp_servers_matches_all_mcp_server_names():
    from agent.mcp_config import ALL_MCP_SERVER_NAMES
    from gtm_core.packs.loader import _VALID_MCP_SERVERS

    assert _VALID_MCP_SERVERS == ALL_MCP_SERVER_NAMES
    assert len(_VALID_MCP_SERVERS) == 16  # + sequencer (2026-10-29) + web_extract (PRD-073)


def test_all_production_pack_graphs_declare_explicit_mcp_servers():
    """Every non-external_effect node in every pack graph under packs/*/graphs/*.toml
    must declare an explicit mcp_servers allowlist (a tuple of server names, or empty tuple)
    so brain stages never accidentally mount all 14 MCP servers."""
    graphs_dir = REPO / "packs"
    graph_files = list(graphs_dir.glob("*/graphs/*.toml"))
    assert len(graph_files) >= 20, "Discovered fewer pack graphs than expected"
    missing = []
    for path in sorted(graph_files):
        graph = load_pack_graph(path)
        for node in graph.nodes:
            if node.external_effect is not None:
                continue
            if node.mcp_servers is None:
                missing.append(f"{path.relative_to(REPO)}: node '{node.id}' has mcp_servers = None")
    assert not missing, "Pack graph nodes missing explicit mcp_servers:\n" + "\n".join(missing)


def test_readiness_against_a_populated_profile_is_green():
    """Grounding: the real marketing pack's inputs against a real, fully-populated
    profile. Discovers the profile rather than hardcoding a tenant name, so it grounds
    on whatever bundles the checkout has (skips in a _template-only public cut)."""
    from agent.profiles import list_profiles

    inputs = load_pack_inputs(REPO / "packs" / "marketing" / "inputs.toml")
    for name in sorted(list_profiles(REPO / "profiles")):
        report = check_readiness(REPO / "profiles", name, inputs)
        if not report.blocked and not report.degraded:
            return  # a fully-ready profile grounds the pack readiness contract
    pytest.skip("no fully-populated profile present to ground marketing readiness")
