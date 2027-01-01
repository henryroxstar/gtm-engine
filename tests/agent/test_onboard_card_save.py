"""PRD-075 A1 Cut 1a — the card save (``update_structured_profile``) writes only what the edit changes.

Every ``test_regression_*`` below is a reproduction of a defect on ``942edd86``, inverted: it asserts
the behaviour A1-R2 asks for and fails on that commit for the stated reason. The tree under test is
built the way a real promote builds it (``render`` with the live ``_template`` starters, every file in
the manifest), because the defects only appear when the starters are present: the tests in
``test_profiles_http`` render without them and so never saw the 51-file rewrite.

Fixtures are fictional (``acme``, ``beta``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.onboard import card_save, render, staging
from gtm_core import product_declare, run_scope
from gtm_core.brandkit import set_identity_value
from gtm_core.locks import LockBusy, profile_lock

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "profiles" / "_template" / "knowledge"
PROMOTED_ON = date(2026, 1, 5)

DRAFT = {
    "source": {"type": "text", "value": "sample", "crawled_pages": 0},
    "confidence": "medium",
    "company": {
        "name": "Acme Corp",
        "slug": "acme",
        "brand_name": "Acme",
        "description": "We make enterprise widgets.",
        "markets": ["United States"],
        "social_handle": "https://linkedin.com/company/acme",
    },
    "voice": {
        "tone": "Direct and technical.",
        "principles": ["Short sentences.", "Active voice.", "Data-first."],
        "ban_list": ["synergy"],
        "examples": [],
    },
    "icp": {
        "personas": [{"title": "VP Eng", "pain_points": ["slow builds"], "goals": ["fast CI"]}],
        "verticals": ["DevOps"],
        "company_size": "50-500",
    },
    "competitors": [{"name": "RivalCo", "differentiator": "We are faster."}],
    "pillars": ["DevOps", "Platform engineering"],
    "products": [
        {
            "name": "AcmeDeploy",
            "slug": "acme-deploy",
            "flagship": True,
            "description": "A CI/CD platform for fast-moving teams.",
            "technical_notes": "Kubernetes-native.",
            "capabilities": ["prospect"],
            "use_cases": ["Zero-downtime deploys"],
            "source_pages": [],
            "references": [{"url": "https://example.test", "title": "Acme Deploy", "summary": "x"}],
        }
    ],
    "brand": {"palette": ["#000000", "#FFFFFF"], "assets_note": "Monochrome."},
    "settings": {"title": "Founder", "email_signature": "The Acme team"},
    "gaps": [],
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot(root: Path) -> dict[str, tuple[str, int]]:
    """Every file under ``root``: relative path -> (sha256, mtime_ns)."""
    return {
        p.relative_to(root).as_posix(): (_sha(p), p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != ".lock"
    }


@pytest.fixture
def tree(tmp_path):
    """A promoted company: starters rendered in, every file in the manifest (what promote writes)."""
    ws = tmp_path / "workspaces" / "w1"
    profiles_root, content_root = ws / "profiles", ws / "content"
    profile_dir = profiles_root / "acme"
    files = render(DRAFT, today=PROMOTED_ON, template_knowledge_dir=TEMPLATE, workspace_mode=True)
    manifest = {}
    for rel, text in files.items():
        dest = profile_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        manifest[rel] = hashlib.sha256(text.encode()).hexdigest()
    (profile_dir / ".draft.json").write_text(json.dumps(DRAFT, indent=2), encoding="utf-8")
    (profile_dir / ".rendered_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    content_root.mkdir(parents=True)
    cfg = SimpleNamespace(
        repo_root=REPO, content_root=content_root, profiles_root=profiles_root, is_workspace=True
    )
    return SimpleNamespace(
        profile_dir=profile_dir,
        profiles_root=profiles_root,
        content_root=content_root,
        cfg=cfg,
        manifest=manifest,
    )


def _save(tree, patch, **kw):
    return staging.update_structured_profile(
        tree.profile_dir, patch, tree.cfg, content_root=tree.content_root, **kw
    )


def _changed(patch) -> set[str]:
    """The files whose bytes the patch should change: render(new) vs render(old), no starters."""
    new = copy.deepcopy(DRAFT)
    for k, v in patch.items():
        new[k] = {**new[k], **v} if isinstance(v, dict) else v
    old_r = render(DRAFT, today=date(2026, 11, 3), workspace_mode=True)
    new_r = render(new, today=date(2026, 11, 3), workspace_mode=True)
    return {p for p in new_r if old_r.get(p) != new_r[p]}


def _add_product(tree):
    product_declare.add(
        "acme",
        "acme-two",
        "Acme Two",
        ("prospect",),
        profiles_root=tree.profiles_root,
        content_root=tree.content_root,
    )


# ── regression rows (fail on 942edd86) ───────────────────────────────────────


def test_regression_template_starters_have_no_frontmatter_precondition(tree):
    """The 422's cause is real: a starter in the promoted tree has no frontmatter."""
    assert not (tree.profile_dir / "knowledge" / "deck-composer.md").read_text().startswith("---")
    assert "knowledge/deck-composer.md" in tree.manifest


def test_regression_card_save_is_not_a_422_from_deck_composer(tree):
    """T13. Today: ValueError 'Rendered knowledge topic knowledge/deck-composer.md missing frontmatter'."""
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    assert "Warm and plain." in (tree.profile_dir / "knowledge" / "voice.md").read_text()


def test_regression_card_save_writes_only_its_footprint(tree):
    """T3. Today a save rewrites every draft file and every starter (51 files)."""
    patch = {"voice": {"tone": "Warm and plain."}}
    before = _snapshot(tree.profile_dir)
    _save(tree, patch)
    after = _snapshot(tree.profile_dir)
    touched = {p for p in after if before.get(p) != after[p]}
    # PROFILE.md is key-scoped: the voice card owns no PROFILE.md key, so it stays byte-identical.
    expected = (_changed(patch) - {"PROFILE.md"}) | {".draft.json", ".rendered_manifest.json"}
    assert touched == expected
    assert not any(p.startswith("knowledge/deck-composer") for p in touched)


def test_regression_card_save_after_a_product_add_is_not_a_409(tree):
    """Today: 409 profile_file_modified_out_of_band on PROFILE.md after any product add."""
    _add_product(tree)
    _save(tree, {"voice": {"tone": "Warm and plain."}})


def test_regression_card_save_after_hook_bank_and_case_study_writes(tree):
    """Today: 409 on knowledge/hooks.toml or case-studies.md, which skills and people write."""
    (tree.profile_dir / "knowledge" / "hooks.toml").write_text("# hook bank grew\n")
    (tree.profile_dir / "knowledge" / "case-studies.md").write_text("# A real case study\n")
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    assert (tree.profile_dir / "knowledge" / "hooks.toml").read_text() == "# hook bank grew\n"
    assert (
        tree.profile_dir / "knowledge" / "case-studies.md"
    ).read_text() == "# A real case study\n"


def test_regression_force_overwrite_is_gone_and_nothing_replaces_a_product(tree):
    """T8 + force side effects. Today force_overwrite=True drops a declared product, resets the
    hook bank and restamps `refreshed:` on every untouched file."""
    with pytest.raises(TypeError):
        _save(tree, {"voice": {"tone": "x"}}, force_overwrite=True)
    _add_product(tree)
    before_products = run_scope._products_block((tree.profile_dir / "PROFILE.md").read_text())
    (tree.profile_dir / "knowledge" / "hooks.toml").write_text("# hook bank grew\n")
    untouched = tree.profile_dir / "knowledge" / "pillars.md"
    stamp = untouched.read_text()
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    after_products = run_scope._products_block((tree.profile_dir / "PROFILE.md").read_text())
    assert after_products == before_products
    assert (tree.profile_dir / "knowledge" / "hooks.toml").read_text() == "# hook bank grew\n"
    assert untouched.read_text() == stamp  # `refreshed: 2026-01-05` kept


@pytest.mark.parametrize("damage", ["missing", "corrupt", "not_a_mapping"])
def test_regression_unreadable_manifest_fails_closed(tree, damage):
    """Today a missing or corrupt manifest disables the guard and the save rewrites everything."""
    manifest = tree.profile_dir / ".rendered_manifest.json"
    if damage == "missing":
        manifest.unlink()
    elif damage == "corrupt":
        manifest.write_text("{not json")
    else:
        manifest.write_text("[1, 2]")
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ProfileManifestUnreadableError):
        _save(tree, {"voice": {"tone": "Warm and plain."}})
    assert _snapshot(tree.profile_dir) == before


# ── T6 / T7 / T30: changed outside the cards ─────────────────────────────────


def test_t6_a_hand_edited_file_is_skipped_by_section_label_not_409(tree):
    voice = tree.profile_dir / "knowledge" / "voice.md"
    voice.write_text("Modified externally by a person or /learn")
    result = _save(tree, {"voice": {"tone": "playful"}})
    assert voice.read_text() == "Modified externally by a person or /learn"
    assert result.skipped == [
        {"section": "voice", "label": "Brand voice", "files": ["knowledge/voice.md"]}
    ]
    assert result.draft["voice"]["tone"] == "playful"  # the card values are kept in .draft.json


def test_t7_replace_files_is_bound_to_the_sha_the_user_saw(tree):
    voice = tree.profile_dir / "knowledge" / "voice.md"
    voice.write_text("Modified externally")
    seen = _sha(voice)
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ProfileFileChangedSinceViewError):
        _save(tree, {"voice": {"tone": "playful"}}, replace_files={"knowledge/voice.md": "0" * 64})
    assert _snapshot(tree.profile_dir) == before
    result = _save(tree, {"voice": {"tone": "playful"}}, replace_files={"knowledge/voice.md": seen})
    assert result.skipped == []
    assert "playful" in voice.read_text()


@pytest.mark.parametrize(
    "key",
    [
        "/etc/passwd",
        "../outside.md",
        "knowledge/../../x",
        "knowledge/deck-composer.md",
        "PROFILE.md",
        "nope.md",
    ],
)
def test_t7_replace_files_rejects_absolute_dotdot_and_out_of_footprint_keys(tree, key):
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ReplaceFilesInvalidError):
        _save(tree, {"voice": {"tone": "playful"}}, replace_files={key: "0" * 64})
    assert _snapshot(tree.profile_dir) == before


@pytest.mark.parametrize(
    "key",
    [
        "PROFILE.md",  # key-scoped: a whole-file replace drops every product added since onboarding
        "knowledge/BRAND.toml",  # key-scoped
        "knowledge/case-studies.md",  # seed-once stub the founder fills in
        "knowledge/audience-psychology.md",  # seed-once stub
        "knowledge/deck-composer.md",  # a starter this save does not render
    ],
)
def test_t7_an_out_of_footprint_key_with_its_live_sha_is_refused(tree, key):
    """The footprint check is the ONLY refusal here: with the file's real, live sha the stale-sha check
    passes, so a test with a dummy sha cannot tell the two apart (2026-11-05 audit C1). Without the
    footprint check this save rewrites ``PROFILE.md`` whole, dropping ``email_tool:`` and the budget
    lines; for a starter it crashes with a ``KeyError``."""
    live = tree.profile_dir / key
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ReplaceFilesInvalidError):
        _save(tree, {"voice": {"tone": "playful"}}, replace_files={key: _sha(live)})
    assert _snapshot(tree.profile_dir) == before


def test_t30_a_client_app_editor_file_is_skipped_and_the_rest_of_the_card_saves(tree):
    """icp-scoring.toml is promoted through knowledge staging; an ICP card save skips it only."""
    scoring = tree.profile_dir / "knowledge" / "icp-scoring.toml"
    scoring.write_text(scoring.read_text() + "# tuned in the scoring editor\n")
    result = _save(tree, {"icp": {"verticals": ["Security", "Infrastructure"]}})
    assert result.skipped == [
        {"section": "icp", "label": "Ideal buyers", "files": ["knowledge/icp-scoring.toml"]}
    ]
    assert "Security" in (tree.profile_dir / "knowledge" / "icp-personas.md").read_text()
    assert "tuned in the scoring editor" in scoring.read_text()


# ── T9 seed-once, T10 products, T31 manifest shape ───────────────────────────


_NEW_PERSONA = {"title": "CTO", "pain_points": ["outages"], "goals": ["uptime"]}


@pytest.mark.parametrize(
    ("rel", "patch"),
    [
        ("knowledge/case-studies.md", {"company": {"brand_name": "Acme Labs"}}),
        ("knowledge/audience-psychology.md", {"icp": {"personas": [_NEW_PERSONA]}}),
    ],
)
def test_t9_seed_once_files_are_never_rewritten(tree, rel, patch):
    """The patch changes the file's rendered bytes and the manifest records the hand-written text,
    so the manifest check would let the save write it: only SEED_ONCE_FILES keeps it."""
    path = tree.profile_dir / rel
    path.write_text("# Hand-written\n")
    manifest_f = tree.profile_dir / ".rendered_manifest.json"
    manifest = json.loads(manifest_f.read_text())
    manifest[rel] = _sha(path)
    manifest_f.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    assert rel in _changed(patch), "the render must want to rewrite it, or this proves nothing"
    result = _save(tree, patch)
    assert path.read_text() == "# Hand-written\n"
    assert rel not in result.written


def test_t10_products_are_not_editable_here(tree):
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ProductsNotEditableHereError):
        _save(tree, {"products": []})
    assert _snapshot(tree.profile_dir) == before


@pytest.mark.parametrize("slug", ["other-co", "../evil", "A B", "", "acme/../x"])
def test_d5_the_card_save_cannot_change_company_slug(tree, slug):
    """D5: the slug keys every folder and row and never changes; a rename is its own route."""
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.CardKeyNotEditableError):
        _save(tree, {"company": {"slug": slug}})
    assert _snapshot(tree.profile_dir) == before
    draft = json.loads((tree.profile_dir / ".draft.json").read_text())
    assert draft["company"]["slug"] == "acme"


def test_d5_sending_the_unchanged_slug_back_is_not_a_change(tree):
    """A client that PATCHes the whole company object it read keeps working: the same slug is no edit."""
    result = _save(tree, {"company": {"slug": "acme", "name": "Acme Holdings"}})
    assert result.draft["company"]["slug"] == "acme"
    assert result.draft["company"]["name"] == "Acme Holdings"


def test_t31_manifest_keeps_its_shape_and_stores_no_owner(tree):
    voice = tree.profile_dir / "knowledge" / "voice.md"
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    manifest = json.loads((tree.profile_dir / ".rendered_manifest.json").read_text())
    assert all(isinstance(k, str) and len(v) == 64 for k, v in manifest.items())
    assert manifest["knowledge/voice.md"] == _sha(voice)
    # an entry the save did not write keeps the value promote recorded
    assert manifest["knowledge/pillars.md"] == tree.manifest["knowledge/pillars.md"]
    assert set(manifest) == set(tree.manifest)  # starters stay listed; nothing added or dropped


# ── T4 / T5 / T32: key-scoped PROFILE.md and BRAND.toml ──────────────────────


def test_t4_profile_md_is_written_key_scoped(tree):
    _add_product(tree)
    path = tree.profile_dir / "PROFILE.md"
    path.write_text(
        path.read_text().rstrip("\n") + "\n\n## Email\n```\nemail_tool: saleshandy\n```\n"
    )
    before = path.read_text()
    products_before = run_scope._products_block(before)["products"]
    _save(tree, {"company": {"name": "Acme Holdings"}})
    after = path.read_text()
    assert run_scope._products_block(after)["products"] == products_before
    assert "email_tool: saleshandy" in after
    assert len(after.splitlines()) == len(before.splitlines())
    changed = [a for a, b in zip(after.splitlines(), before.splitlines(), strict=True) if a != b]
    assert {line.split(":")[0].strip() for line in changed} == {"name", "company"}
    assert "Acme Holdings" in after


@pytest.mark.parametrize(
    "patch", [{"email_tool": "saleshandy"}, {"settings": {"monthly_tool_budget_usd": 999}}]
)
def test_t4_keys_the_cards_do_not_own_are_refused(tree, patch):
    before = _snapshot(tree.profile_dir)
    with pytest.raises(ValueError):
        _save(tree, patch)
    assert _snapshot(tree.profile_dir) == before


def test_t5_an_unverifiable_profile_edit_writes_nothing(tree):
    path = tree.profile_dir / "PROFILE.md"
    path.write_text(path.read_text().replace("name:            Acme Corp\n", ""))
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ProfileUpdateUnverifiedError):
        _save(tree, {"company": {"name": "Acme Holdings"}})
    assert _snapshot(tree.profile_dir) == before  # not even the files that could have been written


def test_t32_brand_toml_is_written_key_scoped(tree):
    brand = tree.profile_dir / "knowledge" / "BRAND.toml"
    set_identity_value(brand, "identity.soul_id", "soul-123")
    before = brand.read_text()
    _save(tree, {"brand": {"palette": ["#112233", "#FFFFFF", "#445566"]}})
    after = brand.read_text()
    assert "soul-123" in after
    assert "#112233" in after and "#445566" in after
    assert len(after.splitlines()) == len(before.splitlines())
    changed = [a for a, b in zip(after.splitlines(), before.splitlines(), strict=True) if a != b]
    assert changed and all(
        any(k in line for k in ("canvas", "accent", "live_ok", "highlight_colour"))
        for line in changed
    ), changed


# ── T12 atomic ───────────────────────────────────────────────────────────────


def _bytes(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != ".lock"
    }


@pytest.mark.parametrize("fail_on", ["second-file", "manifest"])
def test_t12_a_failed_write_leaves_whole_files_and_an_unchanged_manifest(
    tree, monkeypatch, fail_on
):
    """A failure after a card file (or after .draft.json) was written puts every byte back."""
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if (fail_on == "second-file" and calls["n"] == 2) or (
            fail_on == "manifest" and Path(dst).name == ".rendered_manifest.json"
        ):
            raise OSError("disk full")
        return real_replace(src, dst, *a, **k)

    before = _bytes(tree.profile_dir)
    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError):
        _save(tree, {"icp": {"verticals": ["Security"]}})
    monkeypatch.undo()
    assert calls["n"] >= 2, "the save must have written something before it failed"
    after = _bytes(tree.profile_dir)
    assert after.keys() == before.keys()  # no .tmp left, nothing added or removed
    changed = sorted(rel for rel in before if after[rel] != before[rel])
    assert changed == [], changed  # every file, .draft.json and the manifest byte-identical


# ── T2b lock ─────────────────────────────────────────────────────────────────


def test_t2b_a_held_company_lock_refuses_with_nothing_written(tree):
    before = _snapshot(tree.profile_dir)
    with profile_lock(tree.content_root, "acme"), pytest.raises(LockBusy):
        _save(tree, {"voice": {"tone": "Warm and plain."}})
    assert _snapshot(tree.profile_dir) == before


def test_t2b_the_manifest_is_read_inside_the_lock(tree, monkeypatch):
    """TOCTOU: a save that read the manifest first and locked afterwards would be caught here."""
    seen = {}
    real = card_save._read_manifest

    def spy(profile_dir):
        try:
            with profile_lock(tree.content_root, "acme", blocking=False):
                seen["locked"] = False
        except LockBusy:
            seen["locked"] = True
        return real(profile_dir)

    monkeypatch.setattr(card_save, "_read_manifest", spy)
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    assert seen == {"locked": True}


# ── F1: per-product copies only when the body differs ────────────────────────


def test_f1_product_copies_are_written_only_when_the_body_differs():
    draft = copy.deepcopy(DRAFT)
    files = render(draft, today=PROMOTED_ON)
    # one product: its ICP, market-scan and gift-artifact bodies equal the company's -> no copies
    assert "products/acme-deploy/icp-personas.md" not in files
    assert "products/acme-deploy/market-scan-config.md" not in files
    assert "products/acme-deploy/PRODUCT.md" in files
    # two products: market-scan differs (each lists only its own references); ICP still equal
    draft["products"].append(
        {
            **draft["products"][0],
            "name": "AcmeTwo",
            "slug": "acme-two",
            "flagship": False,
            "references": [{"url": "https://two.example.test", "title": "Two", "summary": "y"}],
        }
    )
    files2 = render(draft, today=PROMOTED_ON)
    assert "products/acme-two/market-scan-config.md" in files2
    assert "products/acme-two/icp-personas.md" not in files2


def test_f1_a_company_icp_edit_reaches_product_runs(tree):
    """The company file is the only ICP copy, so a product run resolves the edited one."""
    _save(tree, {"icp": {"verticals": ["Security"]}})
    assert "Security" in (tree.profile_dir / "knowledge" / "icp-personas.md").read_text()
    assert not (tree.profile_dir / "products" / "acme-deploy" / "icp-personas.md").exists()


# ── invariant-review findings ────────────────────────────────────────────────


@pytest.mark.parametrize("sep", ["\x0b", "\x0c", "\x85", " ", " ", "\x1e"])
def test_a_line_separator_in_a_card_value_cannot_forge_another_profile_line(tree, sep):
    """A value a line reader splits on could plant a second `email_tool:` line (it picks which
    sequencer receives staged prospects); every such character is refused before anything is written."""
    before = _snapshot(tree.profile_dir)
    with pytest.raises(staging.ProfileUpdateUnverifiedError):
        _save(tree, {"company": {"name": f"Acme{sep}email_tool: instantly"}})
    assert _snapshot(tree.profile_dir) == before


def test_a_manifest_key_that_leaves_the_company_folder_is_never_read(tree):
    outside = tree.profile_dir.parent / "secret.md"
    outside.write_text("not for the response")
    manifest_path = tree.profile_dir / ".rendered_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["products/../../secret.md"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest))
    link = tree.profile_dir / "knowledge" / "pillars.md"
    link.unlink()
    link.symlink_to(outside)
    view = staging.describe_structured_profile(tree.profile_dir)
    assert "not for the response" not in json.dumps(view)
