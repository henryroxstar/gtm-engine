"""E-3 verification: tenant pack activation, monotone-stricter override merge (adversarial
gate-removal rejection), pack-skill reachability, and the generated knowledge index.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from gtm_core.knowledge_index import build_knowledge_index, find_in_index
from gtm_core.packs.loader import PackGraph, PackNode, PackValidationError, load_pack_graph
from gtm_core.packs.reachability import active_skills_for_profile
from gtm_core.packs.tenant import (
    PackOverride,
    StrengthenEntry,
    load_pack_activation,
    merge_pack_override,
)

REPO = Path(__file__).resolve().parents[2]
WS_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"  # fictional; these tests are not about the workspace
LINKEDIN_POST = REPO / "packs" / "marketing" / "graphs" / "linkedin-post.toml"


@pytest.fixture()
def base_graph():
    return load_pack_graph(LINKEDIN_POST)


# ── monotone-stricter override merge ───────────────────────────────────────────


def test_override_can_add_a_new_node_and_extend_a_dependency(base_graph):
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        add_nodes=(
            PackNode(
                id="compliance-review",
                depends_on=("studio",),
                model_role="brain_plan",
                skill="content-plan",
                gate=True,
                external_effect="publish",  # a review gate, not itself the publish call
                prompt="Run a compliance review before publish.",
            ),
        ),
        strengthen=(StrengthenEntry(id="publish", add_depends_on=("compliance-review",)),),
    )
    merged = merge_pack_override(base_graph, override)

    assert "compliance-review" in merged.ids
    assert "compliance-review" in merged.node("publish").depends_on
    assert "studio" in merged.node("publish").depends_on  # original prerequisite kept


def test_override_can_turn_on_a_gate_that_was_off(base_graph):
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        strengthen=(StrengthenEntry(id="research", add_gate=True),),
    )
    merged = merge_pack_override(base_graph, override)
    assert merged.node("research").gate is True
    assert base_graph.node("research").gate is False  # base is untouched


def test_override_rejects_replacing_a_gated_node_via_add_nodes(base_graph):
    """Adversarial (D-01 style): a tenant cannot smuggle in a de-gated replacement of
    'publish' by re-declaring the same node id through add_nodes — the one way this
    override format could otherwise express "remove a gate"."""
    bad_override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        add_nodes=(PackNode(id="publish", depends_on=("studio",), gate=False),),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, bad_override)
    assert exc.value.rule == "override_removal"


def test_override_rejects_strengthen_targeting_unknown_node(base_graph):
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        strengthen=(StrengthenEntry(id="does-not-exist", add_gate=True),),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, override)
    assert exc.value.rule == "override_unknown_target"


def test_override_rejects_mismatched_pack_or_variant(base_graph):
    override = PackOverride(pack="wrong-pack", variant="linkedin-post")
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, override)
    assert exc.value.rule == "override_mismatch"


def test_override_add_nodes_still_goes_through_full_graph_validation(base_graph):
    """An override that introduces a cycle is rejected exactly like a base graph would be."""
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        add_nodes=(PackNode(id="loopy", depends_on=("loopy",)),),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, override)
    assert exc.value.rule == "cycle"


def test_override_rejects_added_node_with_unknown_skill(base_graph):
    """The merge re-runs the per-node loader rules — an override cannot introduce a node
    the base loader would have rejected (this was a documented-but-unenforced promise)."""
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        add_nodes=(PackNode(id="rogue", depends_on=("studio",), skill="not-a-skill"),),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, override)
    assert exc.value.rule == "unknown_skill"


def test_override_rejects_added_node_with_effect_but_no_gate(base_graph):
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        add_nodes=(PackNode(id="rogue", depends_on=("studio",), external_effect="publish"),),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, override)
    assert exc.value.rule == "unsafe_external_effect"


def test_override_rejects_added_node_declaring_a_revision_back_edge(base_graph):
    """A tenant override cannot smuggle in a revision back-edge the engine cannot run.

    This path matters specifically because ``merge_pack_override`` constructs ``PackNode``
    directly and never calls ``_build_node`` — so a refusal placed in the raw-dict builder
    would have missed it entirely. The rule lives in ``validate_node_semantics``, which the
    merge re-runs over the whole merged graph, which is why this is covered.
    """
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        add_nodes=(
            PackNode(
                id="rogue",
                depends_on=("studio",),
                skill="content-plan",
                revisable_from=("studio",),
                max_visits=3,
            ),
        ),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base_graph, override)
    assert exc.value.rule == "unsupported_revision"


def test_strengthen_keeps_a_node_s_declared_outputs_and_may_add_more():
    """Outputs are a contract (client issue #415): strengthening a node for any reason must not
    drop the files it is required to write, and an override may only ADD to them."""
    base = PackGraph(
        pack="p",
        variant="v",
        nodes=(PackNode(id="a"), PackNode(id="b", outputs=("prospects/latest.json",))),
    )
    merged = merge_pack_override(
        base,
        PackOverride(
            pack="p",
            variant="v",
            strengthen=(
                StrengthenEntry(
                    id="b", add_depends_on=("a",), add_outputs=("prospects/run_summary.json",)
                ),
            ),
        ),
    )
    assert merged.node("b").outputs == ("prospects/latest.json", "prospects/run_summary.json")
    assert merged.node("b").depends_on == ("a",)


def test_override_cannot_add_an_output_outside_the_content_tree():
    base = PackGraph(pack="p", variant="v", nodes=(PackNode(id="a"),))
    override = PackOverride(
        pack="p", variant="v", strengthen=(StrengthenEntry(id="a", add_outputs=("../x",)),)
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base, override)
    assert exc.value.rule == "invalid_outputs"


def test_load_pack_activation_reads_add_outputs(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text(
        'active = ["marketing"]\n\n[overrides.marketing]\nvariant = "linkedin-post"\n'
        '[[overrides.marketing.strengthen]]\nid = "studio"\nadd_outputs = ["plans/x.json"]\n'
    )
    ov = load_pack_activation(path).overrides["marketing"]
    assert ov.strengthen[0].add_outputs == ("plans/x.json",)


def test_load_pack_activation_rejects_add_outputs_that_is_not_a_list(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text(
        'active = ["marketing"]\n\n[overrides.marketing]\nvariant = "linkedin-post"\n'
        '[[overrides.marketing.strengthen]]\nid = "studio"\nadd_outputs = "plans/x.json"\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_activation(path)
    assert exc.value.rule == "invalid_outputs"


def test_merge_preserves_api_annotations(base_graph):
    """title/description/min_entitlement survive the merge unchanged."""
    import dataclasses

    annotated = dataclasses.replace(base_graph, title="T", min_entitlement="pro")
    override = PackOverride(
        pack="marketing",
        variant="linkedin-post",
        strengthen=(StrengthenEntry(id="research", add_gate=True),),
    )
    merged = merge_pack_override(annotated, override)
    assert (merged.title, merged.min_entitlement) == ("T", "pro")


# ── tenant activation loading ──────────────────────────────────────────────────


def test_load_pack_activation_reads_active_list(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text('active = ["marketing", "prospecting"]\n')
    activation = load_pack_activation(path)
    assert activation.active == ("marketing", "prospecting")
    assert activation.overrides == {}


def test_load_pack_activation_reads_an_override(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text(
        'active = ["marketing"]\n\n'
        "[overrides.marketing]\n"
        'variant = "linkedin-post"\n\n'
        "[[overrides.marketing.add_nodes]]\n"
        'id = "compliance-review"\n'
        'depends_on = ["studio"]\n'
        "gate = true\n\n"
        "[[overrides.marketing.strengthen]]\n"
        'id = "publish"\n'
        'add_depends_on = ["compliance-review"]\n'
    )
    activation = load_pack_activation(path)
    assert activation.active == ("marketing",)
    ov = activation.overrides["marketing"]
    assert ov.variant == "linkedin-post"
    assert ov.strengthen[0].id == "publish"
    assert ov.strengthen[0].add_depends_on == ("compliance-review",)
    assert ov.add_nodes[0].id == "compliance-review"


def test_load_pack_activation_rejects_override_missing_variant(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text('active = ["marketing"]\n\n[overrides.marketing]\nadd_nodes = []\n')
    with pytest.raises(PackValidationError) as exc:
        load_pack_activation(path)
    assert exc.value.rule == "missing_override_variant"


# ── F6: overrides are additions-only — an unrecognised key must be REJECTED, never
# silently ignored (Phase E) ─────────────────────────────────────────────────────────────


def test_load_pack_activation_rejects_an_unknown_override_key(tmp_path):
    """Reproduces the exact live footgun: before this check, remove_nodes parsed with no
    error and did nothing — safe only by accident."""
    path = tmp_path / "packs.toml"
    path.write_text(
        'active = ["marketing"]\n\n[overrides.marketing]\nvariant = "linkedin-post"\n'
        'remove_nodes = ["finish"]\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_activation(path)
    assert exc.value.rule == "unknown_override_key"
    assert "remove_nodes" in str(exc.value)


def test_load_pack_activation_rejects_an_unknown_strengthen_key(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text(
        'active = ["marketing"]\n\n[overrides.marketing]\nvariant = "linkedin-post"\n'
        '[[overrides.marketing.strengthen]]\nid = "publish"\nremove_gate = true\n'
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_activation(path)
    assert exc.value.rule == "unknown_strengthen_key"


def test_load_pack_activation_rejects_a_strengthen_entry_with_no_id(tmp_path):
    path = tmp_path / "packs.toml"
    path.write_text(
        'active = ["marketing"]\n\n[overrides.marketing]\nvariant = "linkedin-post"\n'
        "[[overrides.marketing.strengthen]]\nadd_gate = true\n"
    )
    with pytest.raises(PackValidationError) as exc:
        load_pack_activation(path)
    assert exc.value.rule == "missing_strengthen_id"


# ── reachability: disabled pack's skills are unreachable ──────────────────────


def test_reachability_returns_empty_with_no_packs_toml(tmp_path):
    (tmp_path / "acme").mkdir()
    result = active_skills_for_profile(tmp_path, "acme", REPO / "packs")
    assert result == frozenset()


def test_reachability_returns_active_packs_skills_only(tmp_path):
    (tmp_path / "acme").mkdir()
    (tmp_path / "acme" / "packs.toml").write_text('active = ["marketing"]\n')
    result = active_skills_for_profile(tmp_path, "acme", REPO / "packs")
    # Union across EVERY variant in the pack, not just one graph: linkedin-post +
    # long-form-blog contribute the content-* chain, case-study contributes itself.
    assert result == {
        "content-radar",
        "content-plan",
        "content-research",
        "content-studio",
        "content-publish",
        "case-study",
        "seo-audit",
        "ai-search-visibility",
        "web-copywriting",
        "page-cro",
        "comparison-pages",
        "creator-partnerships",
    }


def test_reachability_against_a_real_profile():
    """Grounding: a real profiles/<tenant>/packs.toml that activates the marketing pack
    makes its skills reachable. Discovers the profile rather than hardcoding a tenant,
    so it grounds on whatever bundles the checkout has (skips in a _template-only cut)."""
    from agent.profiles import list_profiles

    for name in sorted(list_profiles(REPO / "profiles")):
        result = active_skills_for_profile(REPO / "profiles", name, REPO / "packs")
        if "content-radar" in result:  # a marketing-activating profile grounds the contract
            return
    pytest.skip("no profile activates the marketing pack in this checkout")


# ── knowledge index ────────────────────────────────────────────────────────────


def test_index_includes_canonical_and_non_canonical_topics(tmp_path):
    kdir = tmp_path / "knowledge"
    kdir.mkdir()
    (kdir / "company.md").write_text("canonical")
    (kdir / "hook-matrix.md").write_text("messy tail")
    (kdir / "REFRESH.md").write_text("excluded, not a topic")

    index = build_knowledge_index(kdir)
    topics = {e.topic for e in index}
    assert topics == {"company", "hook-matrix"}

    company = find_in_index(index, "company")
    assert company is not None
    assert company.canonical is True
    hook_matrix = find_in_index(index, "hook-matrix")
    assert hook_matrix is not None
    assert hook_matrix.canonical is False  # non-canonical file still resolves


def test_index_resolves_a_subfolder_file(tmp_path):
    kdir = tmp_path / "knowledge"
    (kdir / "brand").mkdir(parents=True)
    (kdir / "brand" / "guidance.md").write_text("nested")

    index = build_knowledge_index(kdir)
    entry = find_in_index(index, "guidance")
    assert entry is not None
    assert entry.relpath == os.path.join("brand", "guidance.md")


def test_index_returns_empty_tuple_for_missing_directory(tmp_path):
    assert build_knowledge_index(tmp_path / "does-not-exist") == ()


def test_index_computes_freshness_age(tmp_path):
    kdir = tmp_path / "knowledge"
    kdir.mkdir()
    path = kdir / "company.md"
    path.write_text("x")
    stale_mtime = time.time() - (10 * 86400)
    os.utime(path, (stale_mtime, stale_mtime))

    index = build_knowledge_index(kdir)
    entry = find_in_index(index, "company")
    assert entry is not None
    assert 9.9 < entry.age_days < 10.1


def test_strengthen_mcp_servers_narrowing():
    base = PackGraph(
        pack="prospect",
        variant="default",
        nodes=(PackNode(id="step1", mcp_servers=("rocketreach", "apollo", "firecrawl")),),
    )
    override = PackOverride(
        pack="prospect",
        variant="default",
        strengthen=(StrengthenEntry(id="step1", mcp_servers=("rocketreach", "apollo")),),
    )
    merged = merge_pack_override(base, override)
    assert merged.node("step1").mcp_servers == ("rocketreach", "apollo")


def test_strengthen_mcp_servers_widening_rejected():
    base = PackGraph(
        pack="prospect",
        variant="default",
        nodes=(PackNode(id="step1", mcp_servers=("rocketreach", "apollo")),),
    )
    override = PackOverride(
        pack="prospect",
        variant="default",
        strengthen=(
            StrengthenEntry(id="step1", mcp_servers=("rocketreach", "apollo", "firecrawl")),
        ),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base, override)
    assert exc.value.rule == "mcp_servers_widened"


def test_tenant_strengthen_validates_mcp_servers_against_closed_set():
    base = PackGraph(
        pack="prospect",
        variant="default",
        nodes=(PackNode(id="step1", mcp_servers=None),),
    )
    override = PackOverride(
        pack="prospect",
        variant="default",
        strengthen=(StrengthenEntry(id="step1", mcp_servers=("nonexistent_server",)),),
    )
    with pytest.raises(PackValidationError) as exc:
        merge_pack_override(base, override)
    assert exc.value.rule == "unknown_mcp_server"


def test_a_tenant_may_not_narrow_a_step_below_the_connectors_its_skill_needs(tmp_path):
    """Preflight calls a capability the step does not load "later", not missing, so an override that drops the
    contact providers from the prospect step would pass preflight and spend. The merge refuses it (#415)."""
    from gtm_core.packs.loader import PackValidationError, load_pack_graph
    from gtm_core.packs.tenant import PackOverride, StrengthenEntry, merge_pack_override

    base = load_pack_graph(
        Path(__file__).resolve().parents[2] / "packs/prospecting/graphs/prospect-outreach.toml"
    )
    override = PackOverride(
        pack="prospecting",
        variant="prospect-outreach",
        strengthen=(StrengthenEntry(id="prospect", mcp_servers=("firecrawl",)),),
    )
    with pytest.raises(PackValidationError) as err:
        merge_pack_override(base, override)
    assert err.value.rule == "override_drops_required_connector"
    assert "intent" in str(err.value)


def test_a_tenant_may_narrow_a_step_while_keeping_a_provider_for_each_need():
    from gtm_core.packs.loader import load_pack_graph
    from gtm_core.packs.tenant import PackOverride, StrengthenEntry, merge_pack_override

    base = load_pack_graph(
        Path(__file__).resolve().parents[2] / "packs/prospecting/graphs/prospect-outreach.toml"
    )
    override = PackOverride(
        pack="prospecting",
        variant="prospect-outreach",
        strengthen=(StrengthenEntry(id="prospect", mcp_servers=("rocketreach", "firecrawl")),),
    )
    merged = merge_pack_override(base, override)
    assert merged.node("prospect").mcp_servers == ("rocketreach", "firecrawl")


# ── a tenant merge cannot hand a declared context slot to a worker-model node ──────────────────


def _tenant_with_extra_node(root: Path, model_role: str) -> None:
    (root / "acme").mkdir()
    (root / "acme" / "packs.toml").write_text(
        'active = ["marketing"]\n\n[overrides.marketing]\nvariant = "case-study"\n\n'
        "[[overrides.marketing.add_nodes]]\n"
        'id = "extra_node"\nskill = "market-scan"\n'
        f'model_role = "{model_role}"\ndepends_on = ["case-study"]\n',
        encoding="utf-8",
    )
