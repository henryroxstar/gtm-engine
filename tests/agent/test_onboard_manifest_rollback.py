"""T31 rollback half (PRD-075 A1): pre-A1 code still reads the manifest an A1 card save writes.

A rollback to the code before A1 must not find a company "modified out of band" just because an A1
card save touched it, and its structured-profile route must still parse the manifest. The pre-A1
readers are pinned verbatim from ``0263c41a`` in ``tests/agent/fixtures/pre_a1_manifest_readers.py``.
Fictional fixtures (``acme``).
"""

from __future__ import annotations

import json
import re

import pytest

from tests.agent.fixtures import pre_a1_manifest_readers as pre_a1
from tests.agent.test_onboard_card_save import (
    _save,
    tree,  # noqa: F401 — the promoted-company fixture
)

_MANIFEST = ".rendered_manifest.json"

# One edit per card that writes files, including the key-scoped PROFILE.md and BRAND.toml edits.
_PATCHES = [
    {"company": {"name": "Acme Holdings"}},
    {"voice": {"tone": "Warm and plain."}},
    {"icp": {"verticals": ["Security", "Infrastructure"]}},
    {"pillars": ["DevOps", "Security"]},
    {"brand": {"palette": ["#112233", "#FFFFFF"]}},
]


def _all_entries(profile_dir) -> dict[str, str]:
    """Every manifest path as ``rendered_files``: the old check then compares every entry, a superset
    of what any old render would hand it."""
    return dict.fromkeys(json.loads((profile_dir / _MANIFEST).read_text()), "")


def test_old_out_of_band_check_accepts_a_manifest_an_a1_save_wrote(tree):  # noqa: F811
    for patch in _PATCHES:
        result = _save(tree, patch)
        assert result.written, patch  # each save really wrote files and the manifest
    pre_a1._check_manifest_out_of_band(
        tree.profile_dir,
        tree.profile_dir / _MANIFEST,
        _all_entries(tree.profile_dir),
        force_overwrite=False,
    )


def test_old_route_reader_parses_a_manifest_an_a1_save_wrote(tree):  # noqa: F811
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    manifest = pre_a1.read_route_manifest(tree.profile_dir)
    assert manifest == json.loads((tree.profile_dir / _MANIFEST).read_text())
    assert manifest and all(
        isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
        for k, v in manifest.items()
    )  # the pre-A1 response model typed it dict[str, str]


def test_the_pinned_check_is_live(tree):  # noqa: F811
    """Control: a file changed after the save makes the old check raise, so a pass above means something."""
    _save(tree, {"voice": {"tone": "Warm and plain."}})
    voice = tree.profile_dir / "knowledge" / "voice.md"
    voice.write_text(voice.read_text() + "\nhand edit\n")
    with pytest.raises(pre_a1.ProfileModifiedOutOfBandError) as err:
        pre_a1._check_manifest_out_of_band(
            tree.profile_dir,
            tree.profile_dir / _MANIFEST,
            _all_entries(tree.profile_dir),
            force_overwrite=False,
        )
    assert err.value.file == "knowledge/voice.md"
