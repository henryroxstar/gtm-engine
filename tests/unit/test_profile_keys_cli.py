"""PRD-075 A1-R21 (T66): ``python -m gtm_core.profile_keys set`` edits one card-owned key.

The operator's adapter over the same key-scoped writer the card save uses. It runs under the
company lock, refuses a key the cards do not own, and a held lock exits 3 and writes nothing.

Fixtures are fictional (``acme``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.onboard.render_profile import _render_profile_md
from gtm_core import profile_keys
from gtm_core.locks import profile_lock

PRODUCT = {
    "slug": "acme-deploy",
    "name": "AcmeDeploy",
    "capabilities": ["prospect"],
    "flagship": True,
}
COMPANY = {
    "slug": "acme",
    "name": "Acme Corp",
    "brand_name": "Acme",
    "markets": ["United States"],
    "social_handle": "https://example.test/acme",
}


def _tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    profiles, content = tmp_path / "profiles", tmp_path / "content"
    (profiles / "acme").mkdir(parents=True)
    content.mkdir()
    path = profiles / "acme" / "PROFILE.md"
    path.write_text(_render_profile_md(COMPANY, {}, {}, [], [PRODUCT], {}), encoding="utf-8")
    return profiles, content, path


def _run(profiles: Path, content: Path, *key: str) -> int:
    argv = ["set", "--profile", "acme", "--profiles-root", str(profiles)]
    argv += ["--content-root", str(content)]
    for k in key:
        argv += ["--key", k]
    return profile_keys._cli(argv)


def test_set_changes_exactly_that_key_under_the_lock(tmp_path, monkeypatch):
    profiles, content, path = _tree(tmp_path)
    before = path.read_text(encoding="utf-8").split("\n")
    held: list[tuple[Path, str, bool]] = []
    real = profile_keys.profile_lock

    def spy(root, profile, *, blocking=True):
        held.append((root, profile, blocking))
        return real(root, profile, blocking=blocking)

    monkeypatch.setattr(profile_keys, "profile_lock", spy)

    assert _run(profiles, content, "company=Acme Holdings") == 0

    after = path.read_text(encoding="utf-8").split("\n")
    moved = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    assert len(before) == len(after)
    assert [b for _, b in moved] == ["company:         Acme Holdings"]
    assert held == [(content, "acme", False)]


@pytest.mark.parametrize(
    "key", ["products=[]", "default_product=other", "email_tool=x", "monthly_tool_budget_usd=9"]
)
def test_a_key_the_cards_do_not_own_is_refused(tmp_path, key, capsys):
    profiles, content, path = _tree(tmp_path)
    before = path.read_bytes()
    assert _run(profiles, content, key) == 2
    assert path.read_bytes() == before
    assert "key-not-owned" in capsys.readouterr().err


def test_a_held_lock_exits_3_and_writes_nothing(tmp_path, capsys):
    profiles, content, path = _tree(tmp_path)
    before = path.read_bytes()
    with profile_lock(content, "acme"):
        assert _run(profiles, content, "company=Acme Holdings") == 3
    assert path.read_bytes() == before
    assert "profile_busy" in capsys.readouterr().err


def test_a_value_on_more_than_one_line_is_refused(tmp_path):
    profiles, content, path = _tree(tmp_path)
    before = path.read_bytes()
    assert _run(profiles, content, "company=Acme\nproducts: []") == 2
    assert path.read_bytes() == before


def test_brand_leaf_is_set_and_nothing_else(tmp_path):
    profiles, content, _ = _tree(tmp_path)
    brand = profiles / "acme" / "knowledge" / "BRAND.toml"
    brand.parent.mkdir()
    brand.write_text(
        '[meta]\nbrand_name = "Acme"\n\n[palette]\nprimary = "#000000"\naccent = "#111111"\n'
        '\n[disclosure]\nline = "AI-made"\n',
        encoding="utf-8",
    )
    assert _run(profiles, content, "palette.primary=#222222") == 0
    assert brand.read_text(encoding="utf-8") == (
        '[meta]\nbrand_name = "Acme"\n\n[palette]\nprimary = "#222222"\naccent = "#111111"\n'
        '\n[disclosure]\nline = "AI-made"\n'
    )
    assert _run(profiles, content, "identity.soul_id=x") == 2  # brandkit's, never the cards'


def test_the_disclosure_line_is_a_card_owned_key_and_nothing_else_moves(tmp_path):
    """PRD-106 ``PC-R7``: a hosted customer has no CLI, so the tenant's own EU AI Act Art. 50 line
    is set through the same key-scoped writer the card save calls. Before this it was refused
    ``key-not-owned``, which left ``[disclosure].line`` empty on a hosted workspace forever — and
    an empty line fails the disclosure gate closed, so no synthetic-media post could ever stage."""
    profiles, content, _ = _tree(tmp_path)
    brand = profiles / "acme" / "knowledge" / "BRAND.toml"
    brand.parent.mkdir()
    brand.write_text(
        '[meta]\nbrand_name = "Acme"\n\n[palette]\nprimary = "#000000"\n'
        '\n[identity]\nsoul_id = "soul-1"\n\n[disclosure]\nline = ""\nburn_into_frame = ""\n',
        encoding="utf-8",
    )
    assert _run(profiles, content, "disclosure.line=AI-assisted presenter") == 0
    assert brand.read_text(encoding="utf-8") == (
        '[meta]\nbrand_name = "Acme"\n\n[palette]\nprimary = "#000000"\n'
        '\n[identity]\nsoul_id = "soul-1"\n\n[disclosure]\nline = "AI-assisted presenter"\n'
        'burn_into_frame = ""\n'
    )
