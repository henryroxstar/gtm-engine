"""PRD-075 A1-R17 / test plan T37 (packs half): a company's pack activation can only be NARROWED.

``profiles/<p>/packs.toml`` names the packs a company has switched on and may carry overrides. The
people-only API and the operator command (``python -m gtm_core.packs.tenant narrow``) call ONE writer,
``tenant.narrow``: it removes packs from ``active`` by replacing that one line of the file, proves by
re-parse that nothing else moved, and refuses (``PackChangeNotNarrowing``) any request that names a pack
the company does not have active. Fictional names only.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from gtm_core.locks import LockBusy, profile_lock
from gtm_core.packs import tenant
from gtm_core.packs.tenant import PackChangeNotNarrowing, PackUpdateUnverified, load_pack_activation

TOML = """\
# profiles/acme/packs.toml -- kept comment

active = ["marketing", "video", "inbound"]   # trailing comment

[overrides.marketing]
variant = "weekly"

[[overrides.marketing.strengthen]]
id = "publish"
add_gate = true
"""


@pytest.fixture
def tree(tmp_path):
    profiles, content = tmp_path / "profiles", tmp_path / "content"
    (profiles / "acme").mkdir(parents=True)
    content.mkdir()
    path = profiles / "acme" / "packs.toml"
    path.write_text(TOML, encoding="utf-8")
    return type("T", (), {"profiles": profiles, "content": content, "path": path})


def _narrow(tree, desired, **kw):
    return tenant.narrow(
        "acme", desired, profiles_root=tree.profiles, content_root=tree.content, **kw
    )


def test_read_packs_reports_the_active_set_and_which_have_overrides(tree):
    got = tenant.read_packs("acme", profiles_root=tree.profiles)
    assert got.active == ("marketing", "video", "inbound")
    assert got.with_overrides == ("marketing",)


def test_removing_a_pack_rewrites_only_the_active_line(tree):
    before = tree.path.read_text()
    result = _narrow(tree, ["marketing", "inbound"])
    after = tree.path.read_text()
    assert result.before == ("marketing", "video", "inbound")
    assert result.after == ("marketing", "inbound")
    changed = [a for a, b in zip(after.splitlines(), before.splitlines(), strict=True) if a != b]
    assert len(after.splitlines()) == len(before.splitlines())
    assert len(changed) == 1 and changed[0].startswith("active =")
    assert "# trailing comment" in after, "a comment on the line the edit replaces is kept"
    assert tomllib.loads(after)["overrides"] == tomllib.loads(before)["overrides"]
    assert load_pack_activation(tree.path).active == ("marketing", "inbound")


def test_the_order_of_the_packs_that_stay_is_the_files_not_the_requests(tree):
    _narrow(tree, ["inbound", "marketing"])
    assert load_pack_activation(tree.path).active == ("marketing", "inbound")


def test_naming_the_same_active_set_writes_nothing(tree):
    before = tree.path.stat().st_mtime_ns, tree.path.read_text()
    result = _narrow(tree, ["marketing", "video", "inbound"])
    assert result.changed is False
    assert (tree.path.stat().st_mtime_ns, tree.path.read_text()) == before


def test_turning_every_pack_off_is_allowed(tree):
    _narrow(tree, [])
    assert load_pack_activation(tree.path).active == ()


@pytest.mark.parametrize("desired", [["marketing", "video", "inbound", "research"], ["research"]])
def test_adding_a_pack_is_refused_and_nothing_is_written(tree, desired):
    before = tree.path.read_bytes()
    with pytest.raises(PackChangeNotNarrowing) as err:
        _narrow(tree, desired)
    assert err.value.added == ("research",)
    assert tree.path.read_bytes() == before


def test_a_multi_line_active_array_is_replaced_whole(tree):
    tree.path.write_text(
        'active = [\n  "marketing",\n  "video",\n]\n[overrides.x]\nvariant = "v"\n'
    )
    _narrow(tree, ["video"])
    text = tree.path.read_text()
    assert text == 'active = ["video"]\n[overrides.x]\nvariant = "v"\n'


def test_crlf_files_keep_their_line_endings(tree):
    tree.path.write_bytes(TOML.replace("\n", "\r\n").encode())
    _narrow(tree, ["marketing"])
    data = tree.path.read_bytes()
    assert b"\r\n" in data and data.replace(b"\r\n", b"").count(b"\n") == 0


def test_an_indented_active_line_is_not_edited_blind(tree):
    """Valid TOML, but the line this writer replaces is only ever found at the start of a line; anything
    else is refused rather than guessed at."""
    text = '  active = ["marketing"]\n'
    tree.path.write_text(text)
    with pytest.raises(PackUpdateUnverified):
        _narrow(tree, [])
    assert tree.path.read_text() == text


def test_an_active_key_inside_a_table_is_not_the_companys_activation(tree):
    text = '[overrides.x]\nvariant = "v"\nactive = ["marketing"]\n'
    tree.path.write_text(text)
    assert tenant.read_packs("acme", profiles_root=tree.profiles).active == ()
    assert _narrow(tree, []).changed is False
    assert tree.path.read_text() == text


def test_a_missing_file_activates_nothing_so_only_an_empty_request_is_a_no_op(tree):
    tree.path.unlink()
    assert tenant.read_packs("acme", profiles_root=tree.profiles).active == ()
    assert _narrow(tree, []).changed is False
    with pytest.raises(PackChangeNotNarrowing):
        _narrow(tree, ["marketing"])
    assert not tree.path.exists(), "narrowing never creates a packs file"


def test_a_symlinked_packs_file_is_refused(tree, tmp_path):
    other = tmp_path / "elsewhere.toml"
    other.write_text('active = ["marketing"]\n')
    tree.path.unlink()
    tree.path.symlink_to(other)
    with pytest.raises(PackUpdateUnverified):
        _narrow(tree, [])
    assert other.read_text() == 'active = ["marketing"]\n'


def test_a_held_company_lock_raises_lock_busy_and_writes_nothing(tree):
    before = tree.path.read_bytes()
    with profile_lock(tree.content, "acme"), pytest.raises(LockBusy):
        _narrow(tree, [], wait=False)
    assert tree.path.read_bytes() == before


def test_a_profile_name_that_is_not_a_folder_is_refused(tree):
    with pytest.raises(ValueError, match="profile"):
        tenant.narrow("../x", [], profiles_root=tree.profiles, content_root=tree.content)


# ── the operator command: the second adapter over the same writer ───────────────────────────────


def _cli(tree, *argv):
    return tenant.main(
        [
            *argv,
            "--profile",
            "acme",
            "--profiles-root",
            str(tree.profiles),
            "--content-root",
            str(tree.content),
        ]
    )


def test_the_cli_removes_a_named_pack(tree, capsys):
    assert _cli(tree, "narrow", "--remove-pack", "video") == 0
    assert load_pack_activation(tree.path).active == ("marketing", "inbound")
    assert "video" in capsys.readouterr().out


def test_the_cli_refuses_a_pack_that_is_not_active(tree, capsys):
    before = tree.path.read_bytes()
    assert _cli(tree, "narrow", "--remove-pack", "research") == 2
    assert tree.path.read_bytes() == before
    assert "research" in capsys.readouterr().err


def test_the_cli_has_no_way_to_add_a_pack():
    with pytest.raises(SystemExit):
        tenant.main(["narrow", "--profile", "acme", "--add-pack", "research"])


def test_the_cli_needs_a_profile_and_a_verb():
    with pytest.raises(SystemExit):
        tenant.main(["narrow", "--remove-pack", "video"])
    with pytest.raises(SystemExit):
        tenant.main([])


def test_the_module_is_not_a_second_way_to_widen():
    """There is no function in the module that adds to ``active`` (the monotone-stricter rule, F6)."""
    assert not [n for n in dir(tenant) if n.startswith(("add_pack", "activate", "widen"))]
    assert Path(tenant.__file__).read_text().count("add_active") == 0
