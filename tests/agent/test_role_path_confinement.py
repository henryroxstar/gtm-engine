"""Unit tests for role-based path confinement (PRD §2.3, R2.5).

Verifies that:
1. sales_prospecting can write only to accounts/, prospects/, leads/, dossiers/ (and .runs/).
2. solution_design can write only to solutions/, architecture/, plans/, poc/ (and .runs/).
3. marketing_content can write only to campaigns/, social/, editorial/, carousels/ (and .runs/).
4. Writes outside an agent's assigned subtree are blocked with ROLE_PATH_DENIED and logged.
"""

from __future__ import annotations

from pathlib import Path

from agent.path_confinement import (
    ROLE_PATH_DENIED,
    Confinement,
    check_write,
    denial_record,
    refusal,
)


def test_role_bundles_confined_to_assigned_content_subtrees(tmp_path: Path):
    ws_id = "00000000-0000-0000-0000-000000000001"
    content_root = tmp_path / "content"
    profile_name = "acme-corp"
    profile_root = content_root / profile_name
    profile_root.mkdir(parents=True, exist_ok=True)

    cwd = tmp_path / "workspace"
    cwd.mkdir(parents=True, exist_ok=True)

    # 1. Test sales_prospecting
    sdr_confine = Confinement(
        read_roots=(content_root,),
        write_roots=(content_root,),
        cwd=cwd,
        workspace_id=ws_id,
        role_bundle="sales_prospecting",
        profile_name=profile_name,
    )

    # Allowed paths for SDR
    for sub in (
        "accounts/target.md",
        "prospects/lead.json",
        "leads/list.csv",
        "dossiers/brief.md",
        ".runs/r1/art.txt",
    ):
        token = str(profile_root / sub)
        assert check_write(token, sdr_confine, cwd) is None, f"Expected allowed write for {sub}"

    # Denied paths for SDR
    for sub in (
        "solutions/spec.md",
        "architecture/plan.md",
        "campaigns/post.md",
        "social/tweet.md",
    ):
        token = str(profile_root / sub)
        res = check_write(token, sdr_confine, cwd)
        assert res is not None, f"Expected denied write for {sub}"
        assert res[0] == ROLE_PATH_DENIED

    # 2. Test solution_design
    se_confine = Confinement(
        read_roots=(content_root,),
        write_roots=(content_root,),
        cwd=cwd,
        workspace_id=ws_id,
        role_bundle="solution_design",
        profile_name=profile_name,
    )

    # Allowed paths for SE
    for sub in (
        "solutions/spec.md",
        "architecture/blueprint.md",
        "plans/plan.md",
        "poc/guide.md",
        "launches/launch-v2.md",
        "offers/offer-pilot.md",
    ):
        token = str(profile_root / sub)
        assert check_write(token, se_confine, cwd) is None, f"Expected allowed write for {sub}"

    # Denied paths for SE
    for sub in ("accounts/target.md", "campaigns/post.md", "leads/list.csv"):
        token = str(profile_root / sub)
        res = check_write(token, se_confine, cwd)
        assert res is not None, f"Expected denied write for {sub}"
        assert res[0] == ROLE_PATH_DENIED

    # 3. Test marketing_content
    mkt_confine = Confinement(
        read_roots=(content_root,),
        write_roots=(content_root,),
        cwd=cwd,
        workspace_id=ws_id,
        role_bundle="marketing_content",
        profile_name=profile_name,
    )

    # Allowed paths for Marketer
    for sub in (
        "campaigns/post.md",
        "social/thread.md",
        "editorial/blog.md",
        "carousels/deck.pdf",
        "seo/audit.md",
        "web-copy/homepage.md",
        "cro/audit.md",
        "comparisons/vs-comp.md",
        "teardowns/target.md",
        "partnerships/plan.md",
    ):
        token = str(profile_root / sub)
        assert check_write(token, mkt_confine, cwd) is None, f"Expected allowed write for {sub}"

    # Denied paths for Marketer
    for sub in (
        "accounts/target.md",
        "solutions/spec.md",
        "prospects/list.json",
        "unlisted/file.md",
    ):
        token = str(profile_root / sub)
        res = check_write(token, mkt_confine, cwd)
        assert res is not None, f"Expected denied write for {sub}"
        assert res[0] == ROLE_PATH_DENIED

    # 4. Verify tool refusal and denial_record
    forbidden_target = str(profile_root / "campaigns" / "forbidden.md")
    ref = refusal("Write", {"path": forbidden_target}, sdr_confine)
    assert ref is not None
    assert ref[0] == ROLE_PATH_DENIED

    denial = denial_record("Write", {"path": forbidden_target}, sdr_confine)
    assert denial is not None
    assert denial["reason"] == ROLE_PATH_DENIED
    assert denial["workspace_id"] == ws_id
