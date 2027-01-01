"""Contract test — content-publish actually documents the Article 50 disclosure
check and the ⟦IDENTITY⟧ marker shape (Phase 12, §6.2).

The gap this closes: the disclosure check has two independent enforcement points —
the skill's own Step 1b (refuses to stage) and the cockpit's re-verification at
staging (cockpit/gates.py, tested in tests/cockpit/test_disclosure_gate.py). This is
the drift guard for the skill-side half plus the marker shape both sides agree on.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO / "plugin" / "skills" / "content-publish"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_body_template_has_a_disclosure_step():
    body = _text(SKILL_DIR / "body_template.md")
    assert "Step 1b" in body
    assert "identity_used" in body
    assert "Art. 50" in body or "Article 50" in body


def test_body_template_refuses_to_proceed_without_disclosure():
    body = _text(SKILL_DIR / "body_template.md")
    assert "do not proceed to Step 2" in body
    assert "disclosure.line" in body


def test_body_template_documents_the_identity_marker_shape():
    body = _text(SKILL_DIR / "body_template.md")
    assert "⟦IDENTITY⟧soul,voice⟦/IDENTITY⟧" in body
    assert "optional" in body.lower()


def test_body_template_omits_the_marker_when_nothing_synthetic():
    body = _text(SKILL_DIR / "body_template.md")
    assert "omit `⟦IDENTITY⟧" in body or "omit ⟦IDENTITY⟧" in body


def test_skill_md_in_sync_with_the_disclosure_step():
    skill_md = _text(SKILL_DIR / "SKILL.md")
    assert "identity_used" in skill_md
    assert "Article 50" in skill_md


def test_manifest_bumped_past_0_1_0_for_disclosure():
    from gtm_core.skills.content_publish import SKILL

    assert SKILL.version != "0.1.0"


def test_agent_publish_exposes_the_disclosure_validator():
    from agent.publish import parse_publish_block, validate_disclosure

    assert callable(validate_disclosure)
    draft = parse_publish_block("⟦GATE:publish⟧\n⟦POST⟧\nhi\n⟦/POST⟧\n⟦IDENTITY⟧soul⟦/IDENTITY⟧")
    assert draft is not None
    assert draft.identity_used == ("soul",)


# --- 2026-10-22: a fully generated asset (no soul/element/voice) must not reach Gate 2 bare -----


def _render_manifest_with(tmp_path, identity_used):
    import json

    out = tmp_path / "video" / "reel"
    out.mkdir(parents=True)
    (out / "render-9x16.json").write_text(
        json.dumps({"assets": [{"path": "a.mp4"}], "identity_used": identity_used}),
        encoding="utf-8",
    )
    return out


@pytest.mark.private_tree
def test_a_render_that_recorded_generated_is_refused_at_gate_2_without_the_line(tmp_path):
    """End to end over the real readers: render manifest -> finish's identity resolver ->
    the ⟦IDENTITY⟧ marker -> validate_disclosure. Before the video-render body told the renderer
    to record `generated`, this same asset recorded `[]` and cleared the gate."""
    from agent.publish import parse_publish_block, validate_disclosure

    try:
        from gtm_core.video_finish.execute import _identity_used_from_render
    except ImportError:
        pytest.skip("gtm_core.video_finish is withheld from the OSS carve")

    line = "Made with AI. Posted by a human."
    out = _render_manifest_with(tmp_path, ["generated"])
    identity = _identity_used_from_render(out, "9x16")
    assert identity == ("generated",)

    bare = "⟦GATE:publish⟧\n⟦POST⟧\nNew feature.\n⟦/POST⟧\n⟦IDENTITY⟧generated⟦/IDENTITY⟧"
    draft = parse_publish_block(bare)
    assert draft is not None and draft.identity_used == ("generated",)
    assert validate_disclosure(draft.post, draft.identity_used, [line]) is not None
    assert validate_disclosure(draft.post, draft.identity_used, []) is not None

    disclosed = f"{draft.post}\n{line}"
    assert validate_disclosure(disclosed, draft.identity_used, [line]) is None


@pytest.mark.private_tree
def test_the_empty_identity_that_the_old_prose_produced_is_what_clears_the_gate(tmp_path):
    """Pins WHY the render body must say `generated`: an empty list is the one value the
    validator waves through, so the prose is the only control point."""
    from agent.publish import validate_disclosure

    try:
        from gtm_core.video_finish.execute import _identity_used_from_render
    except ImportError:
        pytest.skip("gtm_core.video_finish is withheld from the OSS carve")

    out = _render_manifest_with(tmp_path, [])
    identity = _identity_used_from_render(out, "9x16")
    assert identity == ()
    assert validate_disclosure("no line here", identity, ["Made with AI."]) is None


@pytest.mark.private_tree
def test_every_lane_that_synthesises_records_generated_not_empty():
    """video-render and video-restyle write synthetic assets, so neither may tell the writer to
    record an empty list. video-clip / demo-capture handle the operator's real footage and
    legitimately stay `[]`."""
    skills = REPO / "plugin" / "skills"
    render = _text(skills / "video-render" / "body_template.md")
    restyle = _text(skills / "video-restyle" / "body_template.md")
    assert '["generated"]' in render
    assert '`identity_used: ["generated"]`' in restyle
    assert "`identity_used: []`" not in restyle
    assert "`identity_used: []`" in _text(skills / "video-clip" / "body_template.md")
