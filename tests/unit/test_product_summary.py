"""PRD-075 A1-R4 (F2, F3): ``knowledge/product.md`` is a banner-marked derived file, and new profiles
render no ``voice_style``.

F2 (reproduced on the cut's base): onboarding rendered ``product.md`` once; a product added later
through ``product_declare.add`` never reached it, so every skill that reads it described the company
without the product. F3: the voice lived in ``voice.md``, in ``voice-rules.toml`` and again as a
``voice_style`` line in ``PROFILE.md`` that nothing kept in step.

Fixtures are fictional (``acme``).
"""

from __future__ import annotations

import copy
import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.onboard import render, staging
from gtm_core import product_declare, product_summary
from gtm_core.knowledge_meta import parse_frontmatter

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "profiles" / "_template" / "knowledge"
BANNER = "<!-- gtm_core.product_summary:generated -->"


def _card_save_draft() -> dict:
    """The schema-valid draft the card-save tests use, with a second product added."""
    import importlib.util

    path = REPO / "tests" / "agent" / "test_onboard_card_save.py"
    spec = importlib.util.spec_from_file_location("_card_save_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    draft = copy.deepcopy(module.DRAFT)
    second = copy.deepcopy(draft["products"][0])
    second.update(
        name="AcmeScan",
        slug="acme-scan",
        flagship=False,
        description="Scans pipelines for drift.",
        use_cases=["Drift reports"],
    )
    draft["products"].append(second)
    return draft


DRAFT = _card_save_draft()


@pytest.fixture
def tree(tmp_path):
    ws = tmp_path / "ws"
    profiles_root, content_root = ws / "profiles", ws / "content"
    profile_dir = profiles_root / "acme"
    files = render(
        DRAFT, today=date(2026, 1, 5), template_knowledge_dir=TEMPLATE, workspace_mode=True
    )
    for rel, text in files.items():
        dest = profile_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    content_root.mkdir(parents=True)
    return SimpleNamespace(
        profiles_root=profiles_root,
        content_root=content_root,
        product_md=profile_dir / "knowledge" / "product.md",
        profile_md=profile_dir / "PROFILE.md",
        files=files,
    )


def _add(tree, slug="acme-three", name="Acme Three"):
    product_declare.add(
        "acme",
        slug,
        name,
        ("prospect",),
        profiles_root=tree.profiles_root,
        content_root=tree.content_root,
    )


def _body(path: Path) -> str:
    return parse_frontmatter(path.read_text(encoding="utf-8"))[1]


def _sections(body: str) -> dict[str, str]:
    return {
        m.group(1): m.group(0).strip()
        for m in re.finditer(r"## .*?<!-- product: (\S+) -->.*?(?=\n\n---\n\n|\Z)", body, re.S)
    }


# ── F2 ───────────────────────────────────────────────────────────────────────────────────────────


def test_a_rendered_product_md_carries_the_banner_after_its_frontmatter(tree):
    meta, body = parse_frontmatter(tree.product_md.read_text(encoding="utf-8"))
    assert meta, "the lifecycle frontmatter stays: the banner is not a freshness exemption"
    assert body.lstrip("\n").startswith(BANNER)
    assert set(_sections(body)) == {"acme-deploy", "acme-scan"}


def test_f2_a_product_added_later_reaches_product_md(tree):
    before = _sections(_body(tree.product_md))
    _add(tree)
    body = _body(tree.product_md)
    assert body.lstrip("\n").startswith(BANNER)
    after = _sections(body)
    assert set(after) == {"acme-deploy", "acme-scan", "acme-three"}
    assert "## Acme Three" in after["acme-three"]
    for slug, section in before.items():
        assert after[slug] == section, "a section already written is carried over byte for byte"
    assert (
        parse_frontmatter(tree.product_md.read_text())[0]["refreshed"] == date.today().isoformat()
    )


def test_a_rename_keeps_the_description_and_a_removal_drops_the_section(tree):
    product_declare.edit(
        "acme",
        "acme-scan",
        name="Acme Drift",
        profiles_root=tree.profiles_root,
        content_root=tree.content_root,
    )
    renamed = _sections(_body(tree.product_md))["acme-scan"]
    assert "## Acme Drift" in renamed and "Scans pipelines for drift." in renamed

    product_declare.remove(
        "acme",
        "acme-scan",
        profiles_root=tree.profiles_root,
        content_root=tree.content_root,
    )
    body = _body(tree.product_md)
    assert set(_sections(body)) == {"acme-deploy"} and "Acme Drift" not in body


def test_a_product_md_without_the_banner_is_left_alone(tree):
    """A hand-kept file (it may carry tables other readers parse) is never regenerated."""
    tree.product_md.write_text("# Product Overview\n\nHand written, with a pain->owner table.\n")
    before = tree.product_md.read_text()
    _add(tree)
    assert tree.product_md.read_text() == before
    assert product_summary.regenerate("acme", profiles_root=tree.profiles_root) == "not-generated"


def test_regenerate_is_idempotent_and_check_reports_drift(tree):
    assert product_summary.regenerate("acme", profiles_root=tree.profiles_root) == "current"
    assert product_summary.check("acme", profiles_root=tree.profiles_root) == "current"
    # a product declared without the hook (an operator editing PROFILE.md by hand) is drift
    text = tree.profile_md.read_text()
    tree.profile_md.write_text(
        text.replace(
            "products:\n",
            'products:\n  - { slug: "acme-four", name: "Acme Four", capabilities: ["prospect"], flagship: false }\n',
            1,
        )
    )
    assert product_summary.check("acme", profiles_root=tree.profiles_root) == "stale"
    assert product_summary.regenerate("acme", profiles_root=tree.profiles_root) == "regenerated"
    assert product_summary.check("acme", profiles_root=tree.profiles_root) == "current"


def test_regenerate_refuses_a_symlinked_product_md(tree, tmp_path):
    other = tmp_path / "other.md"
    other.write_text(BANNER + "\n")
    tree.product_md.unlink()
    tree.product_md.symlink_to(other)
    assert product_summary.regenerate("acme", profiles_root=tree.profiles_root) == "unreadable"
    assert other.read_text() == BANNER + "\n"


def test_the_cli_requires_a_profile_and_reports(tree, capsys):
    assert (
        product_summary.main(
            ["check", "--profile", "acme", "--profiles-root", str(tree.profiles_root)]
        )
        == 0
    )
    assert "current" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        product_summary.main(["check"])


def test_the_cli_regenerate_takes_the_company_lock_and_refuses_when_a_run_holds_it(
    tree, capsys, monkeypatch
):
    from gtm_core.locks import profile_lock

    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tree.content_root))
    tree.profile_md.write_text(
        tree.profile_md.read_text().replace(
            "products:\n",
            'products:\n  - { slug: "acme-four", name: "Acme Four", capabilities: ["prospect"], flagship: false }\n',
            1,
        )
    )
    before = tree.product_md.read_text()
    argv = ["regenerate", "--profile", "acme", "--profiles-root", str(tree.profiles_root)]
    with profile_lock(tree.content_root, "acme"):
        assert product_summary.main(argv) == 1
    assert "in use by a run" in capsys.readouterr().out
    assert tree.product_md.read_text() == before, "a held lock leaves the file untouched"
    assert product_summary.main(argv) == 0, "free again, it runs"
    assert "regenerated" in capsys.readouterr().out
    assert (tree.content_root / "acme" / ".lock").exists()


# ── F3 ───────────────────────────────────────────────────────────────────────────────────────────


def test_f3_a_new_profile_renders_no_voice_style(tree):
    assert "voice_style" not in tree.profile_md.read_text()
    assert "Voice style" not in tree.profile_md.read_text()
    assert (
        "voice_style"
        not in render(DRAFT, today=date(2026, 1, 5), workspace_mode=True)["PROFILE.md"]
    )


def test_f3_a_card_save_leaves_an_existing_voice_style_alone(tree):
    """A per-person override already in PROFILE.md (the skills' documented branch) survives any save,
    including one that edits the voice card itself."""
    text = tree.profile_md.read_text()
    tree.profile_md.write_text(
        text.rstrip("\n") + "\n\n## Voice style\n```\nvoice_style: friendly\n```\n"
    )
    profile_dir = tree.profile_md.parent
    (profile_dir / ".draft.json").write_text(json.dumps(DRAFT), encoding="utf-8")
    import hashlib

    manifest = {rel: hashlib.sha256(t.encode()).hexdigest() for rel, t in tree.files.items()}
    (profile_dir / ".rendered_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    cfg = SimpleNamespace(
        repo_root=REPO,
        content_root=tree.content_root,
        profiles_root=tree.profiles_root,
        is_workspace=True,
    )
    new_voice = copy.deepcopy(DRAFT["voice"]) | {"tone": "Warm and plain."}
    staging.update_structured_profile(
        profile_dir, {"voice": new_voice}, cfg, content_root=tree.content_root
    )
    after = tree.profile_md.read_text()
    assert "voice_style: friendly" in after
    assert "Warm and plain." in (profile_dir / "knowledge" / "voice.md").read_text()
