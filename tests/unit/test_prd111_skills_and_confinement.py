"""Contract & security tests for PRD-111 (PD-T15, PD-T16, PD-T18, PD-T21).

Verifies skill contracts/budgets, setup 3-choice handoff, operator vocabulary discrimination,
hosted role-subtree & shell operand confinement, and zero live writes.
"""

from __future__ import annotations

from pathlib import Path

from agent.path_confinement import (
    ROLE_PATH_DENIED,
    ROLE_WRITE_SUBTREES,
    Confinement,
    check_write,
    refusal,
)
from agent.script_exec import HOSTED_PY_MODULES
from gtm_core.skills import codegen, gtm_planning, profile_deepen
from tests.lint import operator_vocabulary as op_vocab

try:
    from scripts.resolve_skill_bundle import resolve_skills
except ImportError:  # OSS carve excludes scripts.resolve_skill_bundle package
    resolve_skills = None

REPO = Path(__file__).resolve().parents[2]


def test_pdt15_profile_deepen_and_gtm_planning_contracts():
    """PD-T15: Manifest budgets, body line budgets, and required skill directives."""
    assert len(profile_deepen.SKILL.description) <= 190
    assert len(gtm_planning.SKILL.description) <= 195
    assert codegen.say_phrases(profile_deepen.SKILL.description)
    assert codegen.say_phrases(gtm_planning.SKILL.description)

    deepen_body = (REPO / "plugin/skills/profile-deepen/body_template.md").read_text(
        encoding="utf-8"
    )
    plan_body = (REPO / "plugin/skills/gtm-planning/body_template.md").read_text(encoding="utf-8")
    assert len(deepen_body.splitlines()) <= 220
    assert len(plan_body.splitlines()) <= 240

    # profile-deepen directives
    for needle in (
        "--wave 1",
        "ledger_cli month-total",
        "--cap",
        "firecrawl_scrape",
        "content/<active>/.runs/profile-deepen/",
        "```bash interactive-only",
        "knowledge_staging promote --profile <active> --all",
    ):
        assert needle in deepen_body, needle

    # gtm-planning Mode A/B directives
    for needle in (
        "Mode A",
        "Mode B",
        "plans/.work/",
        "funnel-yields.toml",
        "outcomes.jsonl",
        "gtm_core.gtm_capacity",
        "gtm_core.refusal_copy",
        "annual_planning_brief",
    ):
        assert needle in plan_body, needle


def test_pdt16_setup_handoff_bundle_resolution_and_operator_vocab():
    """PD-T16: setup keeps $0 Day-0 + 3 prompts; core bundle includes profile-deepen; op-vocab discriminates."""
    setup_md = (REPO / "plugin/skills/setup/SKILL.md").read_text(encoding="utf-8")
    assert "Your profile is live. Nothing has been spent." in setup_md
    assert "offer exactly three next things to say" in setup_md
    assert "Deepen my profile" in setup_md

    if resolve_skills is not None:
        core_skills = resolve_skills(repo_root=REPO, bundles=["core"], profile=None)
        assert "profile-deepen" in core_skills

    # Operator vocabulary passes on profile-deepen AND fails on a negative control inside <!-- operator -->
    deepen_skill = REPO / "plugin/skills/profile-deepen/SKILL.md"
    assert op_vocab.findings(text=deepen_skill.read_text(encoding="utf-8")) == []
    bad_sample = "<!-- operator -->\nThe lane verdict is written to costs.jsonl via gtm_core.\n<!-- /operator -->\n"
    assert op_vocab.findings(text=bad_sample)


def test_pdt18_hosted_confinement_role_subtrees_and_script_exec_guards(tmp_path):
    """PD-T18: knowledge-staging allowed in all 3 role bundles; --ou/--out ledger, --spec escape,
    and --profiles-root / --prof refused on hosted runs; script_exec.py <= 503L."""
    for mod in ("gtm_core.profile_readiness", "gtm_core.icp_gates", "gtm_core.gtm_capacity"):
        assert mod in HOSTED_PY_MODULES

    script_exec_lines = len(
        (REPO / "agent/script_exec.py").read_text(encoding="utf-8").splitlines()
    )
    assert script_exec_lines <= 503

    content = tmp_path / "content"
    profiles = tmp_path / "profiles"
    (content / "harborline" / "knowledge-staging").mkdir(parents=True)
    (content / "harborline" / ".runs" / "profile-deepen").mkdir(parents=True)
    (content / "harborline" / "plans" / ".work").mkdir(parents=True)
    profiles.mkdir(parents=True)

    for role in ("sales_prospecting", "solution_design", "marketing_content"):
        assert "knowledge-staging" in ROLE_WRITE_SUBTREES[role]
        c = Confinement(
            read_roots=(content, profiles),
            write_roots=(content,),
            cwd=tmp_path,
            workspace_id="ws-harborline",
            role_bundle=role,
            profile_name="harborline",
        )
        assert (
            check_write("content/harborline/knowledge-staging/icp-scoring.toml", c, tmp_path)
            is None
        )
        assert (
            check_write("content/harborline/.runs/profile-deepen/icp-scoring.toml", c, tmp_path)
            is None
        )
        denied = check_write("content/harborline/unlisted-dir/evil.txt", c, tmp_path)
        assert denied is not None and denied[0] == ROLE_PATH_DENIED

    c_plan = Confinement(
        read_roots=(content, profiles),
        write_roots=(content,),
        cwd=tmp_path,
        workspace_id="ws-harborline",
        role_bundle="solution_design",
        profile_name="harborline",
    )
    # Allowed confined capacity run
    ok_cmd = (
        "uv run python -m gtm_core.gtm_capacity "
        "--spec content/harborline/plans/.work/q-spec.json "
        "--out content/harborline/plans/.work/q-cap.json --markdown"
    )
    assert refusal("Bash", {"command": ok_cmd}, c_plan) is None

    # Adversarial refusals: abbreviated --ou ledger overwrite, --out ledger overwrite, --spec outside, --profiles-root / --prof
    for bad_cmd in (
        "uv run python -m gtm_core.gtm_capacity --spec content/harborline/plans/.work/s.json --ou=content/harborline/costs.jsonl",
        "uv run python -m gtm_core.gtm_capacity --spec content/harborline/plans/.work/s.json --out content/harborline/history.jsonl",
        "uv run python -m gtm_core.gtm_capacity --spec=/etc/passwd --markdown",
        "uv run python -m gtm_core.profile_readiness --profile harborline --profiles-root /etc",
        "uv run python -m gtm_core.profile_readiness --profile harborline --prof=/etc",
    ):
        assert refusal("Bash", {"command": bad_cmd}, c_plan) is not None, f"must refuse: {bad_cmd}"


def test_rt01_rt07_m1_hosted_uv_variants_and_knowledge_staging_profile_scoping(tmp_path):
    """Red-team regressions: uv -q / uv run -m bypasses, --pro abbreviation, and cross-profile staging."""
    content = tmp_path / "content"
    profiles = tmp_path / "profiles"
    (content / "harborline" / "knowledge-staging").mkdir(parents=True)
    (content / "harborline" / ".runs" / "profile-deepen").mkdir(parents=True)
    profiles.mkdir(parents=True)
    c = Confinement(
        read_roots=(content, profiles),
        write_roots=(content,),
        cwd=tmp_path,
        workspace_id="ws-harborline",
        role_bundle="sales_prospecting",
        profile_name="harborline",
    )
    # Allowed: matching --profile and --product
    assert (
        refusal(
            "Bash",
            {
                "command": (
                    "uv run python -m gtm_core.knowledge_staging stage "
                    "--profile harborline --product core --topic icp-scoring.toml "
                    "--from content/harborline/.runs/profile-deepen/icp-scoring.toml"
                )
            },
            c,
        )
        is None
    )
    # Refused: uv -q run, uv run -m/--module, UV_VALUE_FLAGS, --pro=..., and attached -m/-Im cross-profile staging
    for bad_cmd in (
        "uv -q run python -m gtm_core.knowledge_staging stage --profile harborline --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml --content-root=profiles",
        "uv run -m gtm_core.knowledge_staging -- stage --profile harborline --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml --content-root=profiles",
        "uv run --module gtm_core.knowledge_staging -- stage --profile harborline --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml --content-root=profiles",
        "uv run --module=gtm_core.knowledge_staging -- stage --profile harborline --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml --content-root=profiles",
        "uv --python-preference managed run python -m gtm_core.knowledge_staging stage --profile harborline --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml --content-root=profiles",
        "uv run --link-mode copy python -m gtm_core.knowledge_staging stage --profile harborline --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml --content-root=profiles",
        "uv -q run python -m gtm_core.profile_readiness --profile harborline --profiles-root /etc",
        "uv run --module gtm_core.profile_readiness -- --profile harborline --profiles-root=/etc",
        "uv run python -m gtm_core.profile_readiness --profile harborline --pro=/etc",
        "uv run python -m gtm_core.knowledge_staging stage --profile _system --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml",
        "uv run python -mgtm_core.knowledge_staging stage --profile _system --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml",
        "uv run python -Imgtm_core.knowledge_staging stage --profile _system --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml",
        "uv run python -W ignore -mgtm_core.knowledge_staging stage --profile _system --topic icp-scoring.toml --from content/harborline/.runs/profile-deepen/x.toml",
    ):
        assert refusal("Bash", {"command": bad_cmd}, c) is not None, f"must refuse: {bad_cmd}"
